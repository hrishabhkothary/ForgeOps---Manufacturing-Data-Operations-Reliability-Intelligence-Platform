"""ResolveIQ tool registry - real, read-only functions over the platform (no mock responses).

Each tool has a name, a description, a Pydantic input model (-> JSON schema), a required
permission and an implementation. Data access goes through the read-only database role;
the only writes are execution logs (SQL runs) and the audit trail. Shared by the
investigation agent (offline engine and live LLM) and the MCP server.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit, record_audit_now
from forgeops.common.errors import ForgeOpsError, PermissionDeniedError, ValidationFailedError
from forgeops.common.timeutils import utcnow
from forgeops.core import incidents, manufacturing
from forgeops.db.enums import AuditOutcome, ExecutionSource, ReconType
from forgeops.db.models import DataQualityFinding, DataQualityRule, SqlQueryRun, SupportTicket
from forgeops.knowledge.service import search_articles
from forgeops.partnersync import monitoring, reconciliation
from forgeops.quality.engine import evaluate_rules
from forgeops.resolveiq.safety import scan_data
from forgeops.security.rbac import Permission, Principal
from forgeops.sqllab.catalog import CATALOG, CATALOG_BY_ID
from forgeops.sqllab.executor import json_safe, parameter_form, reference_date, run_catalog_query

TICKET_PATTERN = r"^FOPS-[A-Z]{3}-\d{6}$"


@dataclass
class ToolContext:
    ro: Session
    log: Session | None
    principal: Principal
    source: ExecutionSource = ExecutionSource.RESOLVEIQ
    reference_date: Any = None

    def ref_date(self):
        if self.reference_date is None:
            self.reference_date = reference_date(self.ro)
        return self.reference_date


class ToolOutput(BaseModel):
    """Uniform tool response (also the MCP output schema)."""

    tool: str
    summary: str = Field(description="One-paragraph factual summary of what the tool found")
    data: dict[str, Any] = Field(default_factory=dict, description="Structured results")
    references: list[str] = Field(default_factory=list, description="Platform object ids (tickets, runs, findings)")
    injection_flags: list[dict[str, str]] = Field(
        default_factory=list, description="Suspicious instructions found in untrusted data"
    )


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchIncidentsIn(_In):
    query: str = Field(min_length=2, max_length=300, description="Free-text description of the problem")
    partner_code: str | None = Field(None, max_length=8, description="Optional partner filter, e.g. ACW")
    facility_code: str | None = Field(None, max_length=10, description="Optional facility filter, e.g. FAC-04")
    days: int = Field(120, ge=1, le=365, description="Look back this many days")
    limit: int = Field(5, ge=1, le=20)


class TicketIn(_In):
    ticket_number: str = Field(pattern=TICKET_PATTERN, description="Ticket id, e.g. FOPS-INC-001050")


class RunbookIn(_In):
    query: str = Field(min_length=2, max_length=300)
    limit: int = Field(3, ge=1, le=8)


class IntegrationLogsIn(_In):
    partner_code: str | None = Field(None, max_length=8)
    facility_code: str | None = Field(None, max_length=10)
    days: int = Field(3, ge=1, le=31, description="Number of days in the window")
    end_date: date | None = Field(
        None,
        description="Last day of the window (YYYY-MM-DD), e.g. the day after the production date being investigated "
        "(partner files usually arrive the next morning). Default: the current data date.",
    )
    only_problems: bool = Field(True, description="Only runs with rejected records / failed requests")


class PartnerHealthIn(_In):
    partner_code: str | None = Field(None, max_length=8)
    window_hours: int = Field(72, ge=1, le=744)


class DqCheckIn(_In):
    rule_codes: list[str] | None = Field(None, max_length=13, description="e.g. ['DQ-002']; default all")
    partner_code: str | None = Field(None, max_length=8)
    facility_code: str | None = Field(None, max_length=10)


class SqlDiagnosticIn(_In):
    query_id: str = Field(pattern=r"^SQL-\d{2}$", description="Approved catalog id, e.g. SQL-02")
    parameters: dict[str, str | int | float] = Field(
        default_factory=dict, description="Parameters by name; omitted ones use defaults"
    )


class ListDiagnosticsIn(_In):
    category: str | None = Field(None, max_length=40)


class BatchIn(_In):
    batch_number: str = Field(pattern=r"^B-\d{2}-\d{6}-L\d{2}$", description="e.g. B-04-261226-L01")


class ReconIn(_In):
    recon_type: ReconType
    partner_code: str | None = Field(None, max_length=8)
    facility_code: str | None = Field(None, max_length=10)
    days: int = Field(7, ge=1, le=60)


class StakeholderIn(_In):
    ticket_number: str = Field(pattern=TICKET_PATTERN)
    audience: Literal["operations", "partner", "executive"] = "operations"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    permission: Permission
    func: Callable[[ToolContext, Any], ToolOutput]
    read_only: bool = True


def deep_json(value: Any) -> Any:
    """Recursively convert dates, decimals and enums so tool output is plain JSON."""
    if isinstance(value, dict):
        return {str(k): deep_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [deep_json(v) for v in value]
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "value") and not isinstance(value, str | int | float | bool):
        return value.value
    return json_safe(value)


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [{k: json_safe(v) for k, v in dict(r).items()} for r in session.execute(text(sql), params).mappings()]


# ----------------------------------------------------------------------------- implementations
def search_incidents(ctx: ToolContext, a: SearchIncidentsIn) -> ToolOutput:
    params: dict[str, Any] = {"q": a.query, "since": utcnow() - timedelta(days=a.days), "limit": a.limit}
    extra = ""
    if a.partner_code:
        extra += " AND p.partner_code = :partner"
        params["partner"] = a.partner_code.upper()
    if a.facility_code:
        extra += " AND f.facility_code = :facility"
        params["facility"] = a.facility_code.upper()
    rows = _rows(
        ctx.ro,
        f"""
        WITH q AS (SELECT websearch_to_tsquery('english', :q) AS tsq,
                          to_tsquery('simple', coalesce((SELECT string_agg(quote_literal(l), ' | ')
                              FROM unnest(tsvector_to_array(to_tsvector('english', :q))) AS l), '')) AS any_tsq)
        SELECT t.ticket_number, t.title, t.status, t.category, t.severity, p.partner_code, f.facility_code,
               t.created_at, t.resolved_at, left(t.resolution_notes, 400) AS resolution_notes, t.recurrence_key,
               round(greatest(ts_rank(t.search_vector, q.tsq), ts_rank(t.search_vector, q.any_tsq) * 0.5)::numeric, 4)
                   AS relevance
          FROM support_tickets t
          LEFT JOIN manufacturing_partners p ON p.id = t.partner_id
          LEFT JOIN facilities f ON f.id = t.facility_id
          CROSS JOIN q
         WHERE (t.search_vector @@ q.tsq OR t.search_vector @@ q.any_tsq) AND t.created_at >= :since {extra}
         ORDER BY relevance DESC, t.created_at DESC LIMIT :limit""",
        params,
    )
    resolved = [r for r in rows if r["resolution_notes"]]
    summary = (
        f"{len(rows)} related ticket(s) found"
        + (f"; {len(resolved)} resolved with documented resolutions" if resolved else "")
        + "."
    )
    return ToolOutput(
        tool="search_incidents", summary=summary, data={"tickets": rows}, references=[r["ticket_number"] for r in rows]
    )


def get_incident_details(ctx: ToolContext, a: TicketIn) -> ToolOutput:
    t = incidents.get_ticket(ctx.ro, a.ticket_number, ctx.principal)
    names = incidents.lookup_names(ctx.ro)
    ev = incidents.evaluate_ticket_sla(t)
    findings = _rows(
        ctx.ro,
        """
        SELECT f.finding_number, r.rule_code, f.status, f.severity, f.summary
          FROM dq_findings f JOIN dq_rules r ON r.id = f.rule_id WHERE f.ticket_id = :tid""",
        {"tid": t.id},
    )
    data = {
        "ticket_number": t.ticket_number,
        "type": t.ticket_type.value,
        "title": t.title,
        "description": t.description,
        "status": t.status.value,
        "severity": t.severity.value,
        "category": t.category.value,
        "source": t.source.value,
        "partner_code": names["partners"].get(t.partner_id or -1),
        "facility_code": names["facilities"].get(t.facility_id or -1),
        "line_code": names["lines"].get(t.production_line_id or -1),
        "assignee": names["users"].get(t.assignee_user_id or -1),
        "created_at": json_safe(t.created_at),
        "sla": {
            "response": ev.response_state,
            "resolution": ev.resolution_state,
            "remaining_minutes": ev.resolution_remaining_minutes,
        },
        "incident": None
        if t.incident is None
        else {
            "impact_summary": t.incident.impact_summary,
            "affected_records": t.incident.affected_records,
            "detection_method": t.incident.detection_method.value,
        },
        "activities": [
            {
                "type": x.activity_type.value,
                "at": json_safe(x.created_at),
                "by": x.actor_name,
                "from": x.from_value,
                "to": x.to_value,
                "note": (x.note or "")[:500],
            }
            for x in t.activities[-25:]
        ],
        "evidence": [{"type": e.evidence_type.value, "reference": e.reference, "title": e.title} for e in t.evidence],
        "linked_findings": findings,
    }
    refs = [t.ticket_number, *[f["finding_number"] for f in findings], *[e.reference for e in t.evidence]]
    summary = (
        f"{t.ticket_number} ({t.severity.value}, {t.status.value}): {t.title}. "
        f"{len(t.activities)} activities, {len(t.evidence)} evidence items, {len(findings)} linked findings."
    )
    return ToolOutput(tool="get_incident_details", summary=summary, data=data, references=refs)


def search_runbooks(ctx: ToolContext, a: RunbookIn) -> ToolOutput:
    results = search_articles(ctx.ro, a.query, limit=a.limit)
    from forgeops.db.models import KnowledgeArticle

    for r in results:
        article = ctx.ro.scalar(select(KnowledgeArticle).where(KnowledgeArticle.slug == r["slug"]))
        r["excerpt"] = article.content[:1500] if article else ""
    return ToolOutput(
        tool="search_runbooks",
        summary=f"{len(results)} runbook(s) matched: " + ", ".join(r["title"] for r in results),
        data={"runbooks": json_safe(results)},
        references=[f"KB:{r['slug']}" for r in results],
    )


def query_integration_logs(ctx: ToolContext, a: IntegrationLogsIn) -> ToolOutput:
    # The window is anchored on the data being investigated, not on the wall clock: an investigation of
    # last week's data must still see last week's runs. Default last day = the current data date.
    last_day = a.end_date or (ctx.ref_date() + timedelta(days=1))
    end = datetime.combine(last_day + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    start = end - timedelta(days=a.days)
    params: dict[str, Any] = {"start": start, "end": end}
    pf = ""
    if a.partner_code:
        pf = " AND p.partner_code = :partner"
        params["partner"] = a.partner_code.upper()
    fac_filter = ""
    if a.facility_code:
        fac_filter = (
            " AND (r.source_name ILIKE :fac_like OR EXISTS (SELECT 1 FROM ingestion_records ir "
            "WHERE ir.run_id = r.id AND ir.payload::text ILIKE :fac_like))"
        )
        params["fac_like"] = f"%{a.facility_code.upper()}%"
    problem = (
        " AND (r.records_rejected > 0 OR r.status IN ('FAILED', 'COMPLETED_WITH_ERRORS'))" if a.only_problems else ""
    )
    runs = _rows(
        ctx.ro,
        f"""
        SELECT r.run_uid, p.partner_code, r.channel, r.record_type, r.source_name, r.status, r.schema_version,
               r.records_received, r.records_accepted, r.records_rejected, r.records_duplicate, r.started_at,
               r.error_summary
          FROM ingestion_runs r JOIN manufacturing_partners p ON p.id = r.partner_id
         WHERE r.started_at >= :start AND r.started_at < :end {pf} {problem} {fac_filter}
         ORDER BY r.records_rejected DESC, r.started_at DESC LIMIT 15""",
        params,
    )
    dlq = _rows(
        ctx.ro,
        f"""
        SELECT p.partner_code, d.failure_category, d.error_code, d.status, count(*) AS entries,
               min(d.created_at) AS first_at, max(d.created_at) AS last_at, min(d.error_message) AS example
          FROM dead_letter_events d JOIN manufacturing_partners p ON p.id = d.partner_id
         WHERE d.created_at >= :start AND d.created_at < :end {pf}
         GROUP BY 1, 2, 3, 4 ORDER BY entries DESC LIMIT 20""",
        params,
    )
    drift = _rows(
        ctx.ro,
        f"""
        SELECT r.run_uid, p.partner_code, d.drift_type, d.field_name, d.observed, d.suggested_mapping,
               d.affected_records, d.status, left(d.message, 300) AS message
          FROM schema_drift_events d JOIN manufacturing_partners p ON p.id = d.partner_id
          LEFT JOIN ingestion_runs r ON r.id = d.run_id
         WHERE d.detected_at >= :start AND d.detected_at < :end {pf}
         ORDER BY d.detected_at DESC LIMIT 20""",
        params,
    )
    api = _rows(
        ctx.ro,
        f"""
        SELECT i.integration_code, count(*) AS requests, count(*) FILTER (WHERE l.outcome <> 'SUCCESS') AS failures,
               count(*) FILTER (WHERE l.attempt > 1) AS retries, max(l.latency_ms) AS max_latency_ms
          FROM api_request_logs l JOIN partner_integrations i ON i.id = l.integration_id
          JOIN manufacturing_partners p ON p.id = l.partner_id
         WHERE l.requested_at >= :start AND l.requested_at < :end {pf}
         GROUP BY i.integration_code ORDER BY failures DESC""",
        params,
    )
    rejected = sum(r["records_rejected"] for r in runs)
    summary = (
        f"{len(runs)} ingestion run(s) with problems ({rejected} rejected records), "
        f"{sum(d['entries'] for d in dlq)} dead-letter entries, {len(drift)} schema-drift observation(s) "
        f"between {start:%Y-%m-%d} and {end:%Y-%m-%d}."
    )
    return ToolOutput(
        tool="query_integration_logs",
        summary=summary,
        data={
            "window": {"start": json_safe(start), "end": json_safe(end)},
            "runs": runs,
            "dead_letter": dlq,
            "schema_drift": drift,
            "api_traffic": api,
        },
        references=[r["run_uid"] for r in runs],
    )


def get_partner_health(ctx: ToolContext, a: PartnerHealthIn) -> ToolOutput:
    partner_id = None
    if a.partner_code:
        partner_id = ctx.ro.execute(
            text("SELECT id FROM manufacturing_partners WHERE partner_code = :c"), {"c": a.partner_code.upper()}
        ).scalar()
        if partner_id is None:
            raise ValidationFailedError(f"Unknown partner {a.partner_code}")
    rows = monitoring.integration_health(ctx.ro, window_hours=a.window_hours, partner_id=partner_id)
    keep = (
        "integration_code",
        "partner_code",
        "method",
        "health",
        "health_reasons",
        "requests_window",
        "errors_window",
        "error_rate_pct",
        "retries_window",
        "p95_ms",
        "last_success",
        "open_dlq",
        "open_drift",
        "unprocessed",
        "lag_p95_min",
        "expected_latency_minutes",
        "records_rejected",
    )
    data = [{k: json_safe(r.get(k)) for k in keep} for r in rows]
    worst = [d for d in data if d["health"] in ("DOWN", "DEGRADED", "STALE")]
    summary = "; ".join(f"{d['integration_code']}: {d['health']}" for d in data)
    return ToolOutput(
        tool="get_partner_health",
        summary=summary or "No integrations found",
        data={"integrations": data, "attention_needed": [d["integration_code"] for d in worst]},
        references=[d["integration_code"] for d in data],
    )


def run_data_quality_check(ctx: ToolContext, a: DqCheckIn) -> ToolOutput:
    results = evaluate_rules(ctx.ro, a.rule_codes)
    facility_ids = {code: fid for fid, code in ctx.ro.execute(text("SELECT id, facility_code FROM facilities"))}
    partner_ids = {
        code: pid for pid, code in ctx.ro.execute(text("SELECT id, partner_code FROM manufacturing_partners"))
    }
    out = []
    for code, (_, violations, _ms) in results.items():
        for v in violations:
            if a.partner_code and v.partner_id != partner_ids.get(a.partner_code.upper()):
                continue
            if (
                a.facility_code
                and v.facility_id is not None
                and v.facility_id != facility_ids.get(a.facility_code.upper())
            ):
                continue
            out.append(
                {
                    "rule_code": code,
                    "entity_ref": v.entity_ref,
                    "summary": v.summary,
                    "affected_count": v.affected_count,
                    "severity": (v.severity.value if v.severity else None),
                }
            )
    stmt = (
        select(
            DataQualityFinding.finding_number,
            DataQualityRule.rule_code,
            DataQualityFinding.status,
            DataQualityFinding.summary,
        )
        .join(DataQualityRule)
        .where(DataQualityFinding.status.in_(["OPEN", "ACKNOWLEDGED", "IN_PROGRESS"]))
    )
    if a.rule_codes:
        stmt = stmt.where(DataQualityRule.rule_code.in_(a.rule_codes))
    if a.partner_code and a.partner_code.upper() in partner_ids:
        stmt = stmt.where(DataQualityFinding.partner_id == partner_ids[a.partner_code.upper()])
    existing = [
        {"finding_number": n, "rule_code": c, "status": s.value, "summary": sm}
        for n, c, s, sm in ctx.ro.execute(stmt.limit(30))
    ]
    summary = (
        f"Dry-run of {len(results)} rule(s) found {len(out)} current violation(s); "
        f"{len(existing)} matching finding(s) are already open."
    )
    return ToolOutput(
        tool="run_data_quality_check",
        summary=summary,
        data={"violations": out[:40], "open_findings": existing, "mode": "dry-run (nothing persisted)"},
        references=[e["finding_number"] for e in existing],
    )


def run_approved_sql_diagnostic(ctx: ToolContext, a: SqlDiagnosticIn) -> ToolOutput:
    result = run_catalog_query(
        ctx.ro, ctx.log, ctx.principal, a.query_id, dict(a.parameters), source=ctx.source, max_rows=50
    )
    query = CATALOG_BY_ID[result.query_id]
    summary = (
        f"{result.query_id} '{query.title}' returned {result.row_count} row(s)"
        f"{' (truncated)' if result.truncated else ''} with parameters {result.parameters}."
    )
    return ToolOutput(
        tool="run_approved_sql_diagnostic",
        summary=summary,
        data={
            "query_id": result.query_id,
            "title": query.title,
            "business_question": query.business_question,
            "parameters": result.parameters,
            "columns": result.columns,
            "rows": result.rows[:50],
            "row_count": result.row_count,
            "run_uid": result.run_uid,
            "sql": query.sql,
        },
        references=[r for r in (result.run_uid, result.query_id) if r],
    )


def list_sql_diagnostics(ctx: ToolContext, a: ListDiagnosticsIn) -> ToolOutput:
    items = []
    for q in CATALOG:
        if not q.ai_approved or (a.category and q.category != a.category):
            continue
        params = parameter_form(ctx.ro, q)
        items.append(
            {
                "query_id": q.id,
                "title": q.title,
                "category": q.category,
                "business_question": q.business_question,
                "scenarios": list(q.scenarios),
                "parameters": [{"name": p["name"], "type": p["type"], "default": p["default"]} for p in params],
            }
        )
    return ToolOutput(
        tool="list_sql_diagnostics",
        summary=f"{len(items)} approved diagnostic queries available.",
        data={"queries": items},
    )


def get_production_batch_details(ctx: ToolContext, a: BatchIn) -> ToolOutput:
    batch = manufacturing.batch_detail(ctx.ro, ctx.principal, a.batch_number)
    summary = (
        f"Batch {a.batch_number} at {batch['facility_code']}/{batch['line_code']} ({batch['status']}): "
        f"{batch['devices']} devices, {batch['events_received']} of {batch['expected_events']} expected "
        f"events, partner reported {batch['partner_reported_units']} units."
    )
    return ToolOutput(tool="get_production_batch_details", summary=summary, data=batch, references=[a.batch_number])


def get_reconciliation_summary(ctx: ToolContext, a: ReconIn) -> ToolOutput:
    end = ctx.ref_date()
    result = reconciliation.compute(
        ctx.ro,
        a.recon_type,
        end - timedelta(days=a.days - 1),
        end,
        partner_code=a.partner_code.upper() if a.partner_code else None,
        facility_code=a.facility_code.upper() if a.facility_code else None,
    )
    exceptions = result["exceptions"][:30]
    summary = (
        f"{a.recon_type.value} {result['period_start']}..{result['period_end']}: {result['total_checked']} "
        f"checked, {result['matched']} matched ({result['reconciliation_pct']}%), "
        f"{result['missing']} missing, {result['mismatched']} mismatched, {result['duplicate']} duplicate."
    )
    return ToolOutput(
        tool="get_reconciliation_summary",
        summary=summary,
        data=json_safe({**{k: v for k, v in result.items() if k != "exceptions"}, "exceptions": exceptions}),
    )


def generate_rca_draft(ctx: ToolContext, a: TicketIn) -> ToolOutput:
    """Assemble an RCA scaffold from the ticket's real history (nothing is saved)."""
    t = incidents.get_ticket(ctx.ro, a.ticket_number, ctx.principal)
    runs = list(
        ctx.ro.scalars(select(SqlQueryRun).where(SqlQueryRun.ticket_id == t.id).order_by(SqlQueryRun.id).limit(10))
    )
    timeline = [
        {
            "at": json_safe(x.created_at),
            "description": f"{x.activity_type.value}: {(x.note or x.to_value or '')[:200]}",
            "source": x.actor_name,
        }
        for x in t.activities
    ]
    draft = {
        "incident_summary": f"{t.title}. {t.description[:600]}",
        "business_impact": (t.incident.business_impact or t.incident.impact_summary) if t.incident else "",
        "initial_observations": "",
        "timeline": timeline[:20],
        "evidence": [{"ref": e.reference, "description": f"{e.evidence_type.value}: {e.title}"} for e in t.evidence],
        "sql_queries": [
            {
                "label": r.query_id or "ad-hoc",
                "query_id": r.query_id,
                "run_uid": r.run_uid,
                "purpose": "",
                "result_summary": f"{r.row_count} rows",
            }
            for r in runs
        ],
        "findings": [],
        "root_cause": "",
        "root_cause_status": "UNRESOLVED",
        "root_cause_category": "UNKNOWN",
        "resolution": t.resolution_notes or "",
        "preventive_actions": [],
    }
    gaps = [
        g
        for g, ok in (
            ("findings", False),
            ("root cause", False),
            ("SQL evidence", bool(runs)),
            ("evidence", bool(t.evidence)),
        )
        if not ok
    ]
    return ToolOutput(
        tool="generate_rca_draft",
        summary=f"RCA scaffold assembled for {t.ticket_number} from "
        f"{len(timeline)} activities and {len(t.evidence)} evidence items; still needed: "
        f"{', '.join(gaps)}. Draft only - nothing saved.",
        data={"draft": draft, "saved": False},
        references=[t.ticket_number],
    )


def prepare_stakeholder_update(ctx: ToolContext, a: StakeholderIn) -> ToolOutput:
    """Draft (not send) a stakeholder communication from the ticket's facts."""
    t = incidents.get_ticket(ctx.ro, a.ticket_number, ctx.principal)
    names = incidents.lookup_names(ctx.ro)
    cadence = {"SEV1": "30 minutes", "SEV2": "1 hour", "SEV3": "4 hours", "SEV4": "1 business day"}[t.severity.value]
    impact = t.incident.impact_summary if t.incident else t.description[:300]
    where = " / ".join(
        x for x in (names["partners"].get(t.partner_id or -1), names["facilities"].get(t.facility_id or -1)) if x
    )
    tone = {"operations": "Operations update", "partner": "Partner notification", "executive": "Executive summary"}
    body = (
        f"[DRAFT - review before sending]\n{tone[a.audience]}: {t.ticket_number} - {t.title}\n\n"
        f"Status: {t.status.value.replace('_', ' ').title()} ({t.severity.value})\nScope: {where or 'n/a'}\n"
        f"Impact: {impact}\nCurrent action: <summarise the investigation findings>\n"
        f"Next update: within {cadence}.\nContact: Manufacturing Data Operations"
    )
    return ToolOutput(
        tool="prepare_stakeholder_update",
        summary=f"Draft {a.audience} update prepared for {t.ticket_number} (not sent).",
        data={"draft": body, "audience": a.audience, "sent": False, "update_cadence": cadence},
        references=[t.ticket_number],
    )


TOOLS: dict[str, ToolSpec] = {
    s.name: s
    for s in [
        ToolSpec(
            "search_incidents",
            "Full-text search of current and historical tickets to find similar incidents and "
            "their documented resolutions.",
            SearchIncidentsIn,
            Permission.INCIDENTS_READ,
            search_incidents,
        ),
        ToolSpec(
            "get_incident_details",
            "Full details of one ticket: description, SLA, activity history, evidence and "
            "linked data-quality findings.",
            TicketIn,
            Permission.INCIDENTS_READ,
            get_incident_details,
        ),
        ToolSpec(
            "search_runbooks",
            "Search the operational runbook / SOP knowledge base.",
            RunbookIn,
            Permission.KB_READ,
            search_runbooks,
        ),
        ToolSpec(
            "query_integration_logs",
            "Recent ingestion runs with problems, dead-letter queue summary, schema-drift "
            "observations and partner API traffic for a partner/facility.",
            IntegrationLogsIn,
            Permission.PARTNERSYNC_READ,
            query_integration_logs,
        ),
        ToolSpec(
            "get_partner_health",
            "Health status (HEALTHY/DEGRADED/STALE/DOWN) and metrics of partner integrations.",
            PartnerHealthIn,
            Permission.PARTNERSYNC_READ,
            get_partner_health,
        ),
        ToolSpec(
            "run_data_quality_check",
            "Dry-run data-quality rules (read-only) and list matching open findings.",
            DqCheckIn,
            Permission.DQ_READ,
            run_data_quality_check,
        ),
        ToolSpec(
            "list_sql_diagnostics",
            "List the approved, parameterised read-only SQL diagnostics.",
            ListDiagnosticsIn,
            Permission.RESOLVEIQ_USE,
            list_sql_diagnostics,
        ),
        ToolSpec(
            "run_approved_sql_diagnostic",
            "Run one approved catalog query (read-only role, parameterised, 50-row "
            "limit). Arbitrary SQL is not possible.",
            SqlDiagnosticIn,
            Permission.RESOLVEIQ_USE,
            run_approved_sql_diagnostic,
        ),
        ToolSpec(
            "get_production_batch_details",
            "Batch facts: stage event counts, device status, expected vs received "
            "events, partner-reported units and shipments.",
            BatchIn,
            Permission.MANUFACTURING_READ,
            get_production_batch_details,
        ),
        ToolSpec(
            "get_reconciliation_summary",
            "Compute (without saving) a reconciliation of partner vs ForgeOps data.",
            ReconIn,
            Permission.RECONCILIATION_READ,
            get_reconciliation_summary,
        ),
        ToolSpec(
            "generate_rca_draft",
            "Assemble an RCA scaffold from a ticket's real history. Returns a draft; never saves it.",
            TicketIn,
            Permission.INCIDENTS_READ,
            generate_rca_draft,
        ),
        ToolSpec(
            "prepare_stakeholder_update",
            "Draft a stakeholder communication for a ticket. Never sends it.",
            StakeholderIn,
            Permission.INCIDENTS_READ,
            prepare_stakeholder_update,
        ),
    ]
}


@dataclass
class ToolCallRecord:
    sequence: int
    tool: str
    arguments: dict[str, Any]
    status: str
    output: ToolOutput | None
    error: str | None
    duration_ms: int
    evidence_ref: str
    extra: dict[str, Any] = field(default_factory=dict)


def execute_tool(
    ctx: ToolContext, name: str, arguments: dict[str, Any] | None, *, sequence: int = 0, evidence_ref: str = ""
) -> ToolCallRecord:
    """Validate, authorise, run and audit one tool call. Never raises for tool-level failures."""
    started = time.perf_counter()
    spec = TOOLS.get(name)
    args = arguments or {}
    status, output, error = "SUCCESS", None, None
    try:
        if spec is None:
            raise PermissionDeniedError(f"Tool '{name}' is not on the approved tool list")
        if not ctx.principal.can(spec.permission):
            raise PermissionDeniedError(f"Role {ctx.principal.role.value} lacks '{spec.permission.value}' for {name}")
        try:
            parsed = spec.input_model.model_validate(args)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
            raise ValidationFailedError(f"Invalid arguments for {name}: {problems}") from exc
        output = spec.func(ctx, parsed)
        output.data = deep_json(output.data)
        output.injection_flags = scan_data(output.data)
        ctx.ro.rollback()
    except PermissionDeniedError as exc:
        status, error = "DENIED", exc.message
        ctx.ro.rollback()
    except ForgeOpsError as exc:
        status, error = "ERROR", exc.message
        ctx.ro.rollback()
    except Exception as exc:  # tool failures are reported to the caller, never crash the investigation
        status, error = "ERROR", f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"
        ctx.ro.rollback()
    duration = int((time.perf_counter() - started) * 1000)
    details = {
        "tool": name,
        "arguments": args,
        "status": status,
        "duration_ms": duration,
        "error": error,
        "evidence_ref": evidence_ref,
    }
    outcome = (
        AuditOutcome.SUCCESS
        if status == "SUCCESS"
        else (AuditOutcome.DENIED if status == "DENIED" else AuditOutcome.FAILURE)
    )
    if ctx.log is not None:
        record_audit(
            ctx.log,
            actor=ctx.principal,
            action=f"resolveiq.tool.{name}",
            outcome=outcome,
            entity_type="tool",
            entity_id=name,
            details=details,
        )
    else:
        record_audit_now(
            actor=ctx.principal,
            action=f"resolveiq.tool.{name}",
            outcome=outcome,
            entity_type="tool",
            entity_id=name,
            details=details,
        )
    return ToolCallRecord(sequence, name, args, status, output, error, duration, evidence_ref)


def anthropic_tool_definitions() -> list[dict[str, Any]]:
    """Tool definitions for the Messages API, generated from the Pydantic input models."""
    defs = []
    for spec in TOOLS.values():
        schema = spec.input_model.model_json_schema()
        schema.pop("title", None)
        defs.append({"name": spec.name, "description": spec.description, "input_schema": schema})
    return defs


def ticket_exists(session: Session, number: str) -> bool:
    return session.scalar(select(SupportTicket.id).where(SupportTicket.ticket_number == number)) is not None
