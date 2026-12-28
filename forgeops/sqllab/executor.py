"""Read-only execution of catalog and ad-hoc SQL, EXPLAIN ANALYZE, and run logging.

Execution always uses the read-only database role. Results are capped at
FORGEOPS_SQL_MAX_ROWS; every execution (including rejected SQL) is logged in
``sql_query_runs`` and the audit trail.
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit, record_audit_now
from forgeops.common.errors import NotFoundError, PermissionDeniedError, QueryRejectedError, ValidationFailedError
from forgeops.common.masking import mask_data
from forgeops.common.numbering import next_run_number
from forgeops.common.timeutils import utcnow
from forgeops.config import get_settings
from forgeops.db.enums import AuditOutcome, ExecutionSource, QueryRunStatus
from forgeops.db.models import SeedMetadata, SqlQueryRun, SupportTicket
from forgeops.security.rbac import Permission, Principal
from forgeops.sqllab.catalog import CATALOG_BY_ID, CatalogQuery, Param
from forgeops.sqllab.guard import validate_adhoc_sql

_TEXT_PARAM = re.compile(r"^[A-Za-z0-9_\-:. ]{0,64}$")
PREVIEW_ROWS = 20


@dataclass
class QueryResult:
    query_id: str | None
    title: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    duration_ms: int
    run_uid: str | None
    sql: str
    parameters: dict[str, Any]
    plan: Any = None
    plan_summary: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, row, strict=True)) for row in self.rows]


def json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, timedelta):
        return f"{value.total_seconds() / 3600:.2f} h"
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in value]
    if isinstance(value, bytes | memoryview):
        return "<binary>"
    return value


def reference_date(session: Session) -> date:
    """'Today' for parameter defaults: the day before the seeded anchor, else yesterday (UTC)."""
    anchor = session.scalar(select(SeedMetadata.anchor_date).order_by(SeedMetadata.id.desc()).limit(1))
    if anchor is not None:
        return anchor - timedelta(days=1)
    return utcnow().date() - timedelta(days=1)


def default_for(session: Session, param: Param, ref: date) -> Any:
    for sql in param.default_sql:
        try:
            value = session.execute(text(sql)).scalar()
        except DBAPIError:
            session.rollback()
            value = None
        if value is not None:
            return value
    d = param.default
    if isinstance(d, str) and d.startswith("ref"):
        offset = int(d[3:] or 0)
        return ref + timedelta(days=offset)
    return d


def coerce(param: Param, value: Any) -> Any:
    if value is None or value == "":
        raise ValidationFailedError(f"Parameter '{param.name}' is required")
    try:
        if param.type == "date":
            v = (
                value
                if isinstance(value, date) and not isinstance(value, datetime)
                else date.fromisoformat(str(value)[:10])
            )
        elif param.type == "int":
            v = int(value)
        elif param.type == "float":
            v = float(value)
        else:
            v = str(value).strip()
            if not _TEXT_PARAM.match(v):
                raise ValueError("unsupported characters")
    except (TypeError, ValueError) as exc:
        raise ValidationFailedError(f"Invalid value for '{param.name}' ({param.type}): {value!r}") from exc
    if param.type in ("int", "float"):
        if param.min is not None and v < param.min or param.max is not None and v > param.max:
            raise ValidationFailedError(f"'{param.name}' must be between {param.min} and {param.max}")
    return v


def resolve_parameters(session: Session, query: CatalogQuery, provided: dict[str, Any] | None) -> dict[str, Any]:
    provided = provided or {}
    unknown = set(provided) - {p.name for p in query.params}
    if unknown:
        raise ValidationFailedError(f"Unknown parameter(s) for {query.id}: {sorted(unknown)}")
    ref = reference_date(session)
    resolved = {}
    for p in query.params:
        value = provided.get(p.name)
        if value in (None, ""):
            value = default_for(session, p, ref)
        resolved[p.name] = coerce(p, value)
    if "start_date" in resolved and "end_date" in resolved:
        if resolved["end_date"] < resolved["start_date"]:
            raise ValidationFailedError("end_date must not be before start_date")
        if (resolved["end_date"] - resolved["start_date"]).days > 120:
            raise ValidationFailedError("Date range is limited to 120 days in the SQL Lab")
    return resolved


def parameter_form(session: Session, query: CatalogQuery) -> list[dict[str, Any]]:
    ref = reference_date(session)
    out = []
    for p in query.params:
        choices = None
        if p.choices_sql:
            choices = [r[0] for r in session.execute(text(p.choices_sql))]
        default = default_for(session, p, ref)
        out.append(
            {
                "name": p.name,
                "type": p.type,
                "label": p.label,
                "default": json_safe(default),
                "choices": choices,
                "min": p.min,
                "max": p.max,
                "help": p.help,
            }
        )
    return out


# ----------------------------------------------------------------------------- execution
def _timeout(session: Session) -> None:
    ms = int(get_settings().sql_statement_timeout_ms)
    session.execute(text(f"SET LOCAL statement_timeout = {ms}"))


def _fetch(
    session: Session, sql: str, params: dict[str, Any] | None, max_rows: int, *, raw: bool
) -> tuple[list[str], list[list[Any]], bool, int]:
    _timeout(session)
    started = time.perf_counter()
    # Ad-hoc SQL runs through the driver directly so that literal colons are not parsed as bind parameters.
    result = session.connection().exec_driver_sql(sql) if raw else session.execute(text(sql), params or {})
    columns = list(result.keys()) if result.returns_rows else []
    rows = [list(r) for r in result.fetchmany(max_rows + 1)] if result.returns_rows else []
    duration = int((time.perf_counter() - started) * 1000)
    truncated = len(rows) > max_rows
    return columns, [json_safe(r) for r in rows[:max_rows]], truncated, duration


def summarize_plan(plan_json: Any) -> dict[str, Any]:
    root = plan_json[0] if isinstance(plan_json, list) else plan_json
    nodes: list[dict[str, Any]] = []

    def walk(node: dict[str, Any], depth: int) -> None:
        nodes.append(
            {
                "depth": depth,
                "node_type": node.get("Node Type"),
                "relation": node.get("Relation Name"),
                "index": node.get("Index Name"),
                "actual_rows": node.get("Actual Rows"),
                "actual_loops": node.get("Actual Loops"),
                "rows_removed_by_filter": node.get("Rows Removed by Filter"),
                "total_time_ms": node.get("Actual Total Time"),
                "shared_hit_blocks": node.get("Shared Hit Blocks"),
                "shared_read_blocks": node.get("Shared Read Blocks"),
            }
        )
        for child in node.get("Plans", []) or []:
            walk(child, depth + 1)

    walk(root["Plan"], 0)
    return {
        "planning_time_ms": root.get("Planning Time"),
        "execution_time_ms": root.get("Execution Time"),
        "indexes_used": sorted({n["index"] for n in nodes if n["index"]}),
        "sequential_scans": sorted({n["relation"] for n in nodes if n["node_type"] == "Seq Scan" and n["relation"]}),
        "rows_removed_by_filter": sum(n["rows_removed_by_filter"] or 0 for n in nodes),
        "shared_blocks": sum((n["shared_hit_blocks"] or 0) + (n["shared_read_blocks"] or 0) for n in nodes),
        "nodes": nodes,
    }


def _log(
    log_session: Session | None,
    principal: Principal,
    *,
    query_id: str | None,
    sql: str,
    params: dict[str, Any],
    status: QueryRunStatus,
    row_count: int,
    duration_ms: int,
    source: ExecutionSource,
    is_adhoc: bool,
    is_explain: bool,
    error: str | None,
    ticket_number: str | None,
    preview: dict[str, Any],
) -> str | None:
    if log_session is None:
        return None
    ticket_id = None
    if ticket_number:
        ticket_id = log_session.scalar(select(SupportTicket.id).where(SupportTicket.ticket_number == ticket_number))
    run = SqlQueryRun(
        run_uid=next_run_number(log_session, "SQLR"),
        query_id=query_id,
        is_adhoc=is_adhoc,
        is_explain=is_explain,
        sql_text=sql,
        parameters=json_safe_dict(params),
        row_count=row_count,
        duration_ms=duration_ms,
        status=status,
        error_message=error,
        executed_by=principal.username,
        source=source,
        executed_at=utcnow(),
        ticket_id=ticket_id,
        result_preview=preview,
    )
    log_session.add(run)
    log_session.flush()
    record_audit(
        log_session,
        actor=principal,
        action="sqllab.execute",
        entity_type="sql_query_run",
        entity_id=run.run_uid,
        details={
            "query_id": query_id,
            "adhoc": is_adhoc,
            "explain": is_explain,
            "status": status.value,
            "rows": row_count,
            "source": source.value,
        },
    )
    return run.run_uid


def json_safe_dict(d: dict[str, Any]) -> dict[str, Any]:
    return {k: json_safe(v) for k, v in d.items()}


def run_catalog_query(
    ro_session: Session,
    log_session: Session | None,
    principal: Principal,
    query_id: str,
    provided: dict[str, Any] | None = None,
    *,
    source: ExecutionSource = ExecutionSource.API,
    explain: bool = False,
    ticket_number: str | None = None,
    max_rows: int | None = None,
) -> QueryResult:
    query = CATALOG_BY_ID.get(query_id.upper())
    if query is None:
        raise NotFoundError(f"Unknown SQL investigation '{query_id}'")
    if source in (ExecutionSource.RESOLVEIQ, ExecutionSource.MCP):
        principal.require(Permission.RESOLVEIQ_USE)
        if not query.ai_approved:
            raise PermissionDeniedError(f"{query.id} is not approved for automated diagnostics")
    else:
        principal.require(Permission.SQLLAB_CATALOG)
    params = resolve_parameters(ro_session, query, provided)
    max_rows = min(max_rows or get_settings().sql_max_rows, get_settings().sql_max_rows)
    sql = query.sql
    try:
        if explain:
            columns, rows, truncated, duration = _fetch(
                ro_session, "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params, 1, raw=False
            )
            plan = rows[0][0] if rows else None
            result = QueryResult(
                query.id,
                query.title,
                ["QUERY PLAN"],
                [],
                0,
                False,
                duration,
                None,
                sql,
                json_safe_dict(params),
                plan=plan,
                plan_summary=summarize_plan(plan) if plan else None,
            )
        else:
            columns, rows, truncated, duration = _fetch(ro_session, sql, params, max_rows, raw=False)
            result = QueryResult(
                query.id, query.title, columns, rows, len(rows), truncated, duration, None, sql, json_safe_dict(params)
            )
    except DBAPIError as exc:
        ro_session.rollback()
        message = str(exc.orig).splitlines()[0][:300] if exc.orig else str(exc)[:300]
        _log(
            log_session,
            principal,
            query_id=query.id,
            sql=sql,
            params=params,
            status=QueryRunStatus.ERROR,
            row_count=0,
            duration_ms=0,
            source=source,
            is_adhoc=False,
            is_explain=explain,
            error=message,
            ticket_number=ticket_number,
            preview={},
        )
        raise ValidationFailedError(f"Query failed: {message}") from exc
    finally:
        ro_session.rollback()  # end the read-only transaction
    preview = {
        "columns": result.columns,
        "rows": mask_data(result.rows[:PREVIEW_ROWS]),
        "plan_summary": {k: v for k, v in (result.plan_summary or {}).items() if k != "nodes"},
    }
    result.run_uid = _log(
        log_session,
        principal,
        query_id=query.id,
        sql=sql,
        params=params,
        status=QueryRunStatus.SUCCESS,
        row_count=result.row_count,
        duration_ms=result.duration_ms,
        source=source,
        is_adhoc=False,
        is_explain=explain,
        error=None,
        ticket_number=ticket_number,
        preview=preview,
    )
    if result.truncated:
        result.notes.append(f"Result truncated to {max_rows} rows")
    return result


def run_adhoc_query(
    ro_session: Session,
    log_session: Session | None,
    principal: Principal,
    sql: str,
    *,
    source: ExecutionSource = ExecutionSource.UI,
    ticket_number: str | None = None,
) -> QueryResult:
    principal.require(Permission.SQLLAB_ADHOC)
    try:
        cleaned, is_explain = validate_adhoc_sql(sql)
    except QueryRejectedError as exc:
        if log_session is not None:
            _log(
                log_session,
                principal,
                query_id=None,
                sql=sql[:20000],
                params={},
                status=QueryRunStatus.REJECTED,
                row_count=0,
                duration_ms=0,
                source=source,
                is_adhoc=True,
                is_explain=False,
                error=exc.message,
                ticket_number=ticket_number,
                preview={},
            )
            log_session.commit()
        record_audit_now(
            actor=principal,
            action="sqllab.adhoc.rejected",
            outcome=AuditOutcome.DENIED,
            entity_type="sql",
            details={"reason": exc.message},
        )
        raise
    max_rows = get_settings().sql_max_rows
    try:
        columns, rows, truncated, duration = _fetch(ro_session, cleaned, None, max_rows, raw=True)
    except DBAPIError as exc:
        ro_session.rollback()
        message = str(exc.orig).splitlines()[0][:300] if exc.orig else str(exc)[:300]
        _log(
            log_session,
            principal,
            query_id=None,
            sql=cleaned,
            params={},
            status=QueryRunStatus.ERROR,
            row_count=0,
            duration_ms=0,
            source=source,
            is_adhoc=True,
            is_explain=is_explain,
            error=message,
            ticket_number=ticket_number,
            preview={},
        )
        raise ValidationFailedError(f"Query failed: {message}") from exc
    finally:
        ro_session.rollback()
    result = QueryResult(None, "Ad-hoc query", columns, rows, len(rows), truncated, duration, None, cleaned, {})
    result.run_uid = _log(
        log_session,
        principal,
        query_id=None,
        sql=cleaned,
        params={},
        status=QueryRunStatus.SUCCESS,
        row_count=len(rows),
        duration_ms=duration,
        source=source,
        is_adhoc=True,
        is_explain=is_explain,
        error=None,
        ticket_number=ticket_number,
        preview={"columns": columns, "rows": mask_data(rows[:PREVIEW_ROWS])},
    )
    if truncated:
        result.notes.append(f"Result truncated to {max_rows} rows")
    return result
