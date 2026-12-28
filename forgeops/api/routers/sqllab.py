"""SQL Investigation Lab endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.api.deps import get_db, get_ro_db, require
from forgeops.api.schemas import AdhocRequest, CatalogRunRequest
from forgeops.common.errors import NotFoundError
from forgeops.db.enums import ExecutionSource
from forgeops.db.models import SqlQueryRun, SupportTicket
from forgeops.security.rbac import Permission, Principal
from forgeops.sqllab.catalog import CATALOG, CATALOG_BY_ID, raw_sql
from forgeops.sqllab.executor import parameter_form, run_adhoc_query, run_catalog_query

router = APIRouter(prefix="/api/v1/sqllab", tags=["SQL Investigation Lab"])
CATALOG_PERM = require(Permission.SQLLAB_CATALOG)


def _summary(q) -> dict[str, Any]:
    return {
        "id": q.id,
        "title": q.title,
        "category": q.category,
        "business_question": q.business_question,
        "concepts": list(q.concepts),
        "scenarios": list(q.scenarios),
        "explain_demo": q.explain_demo,
        "ai_approved": q.ai_approved,
    }


@router.get("/queries", summary="Catalog of investigation queries")
def queries(_: Principal = Depends(CATALOG_PERM)) -> list[dict[str, Any]]:
    return [_summary(q) for q in CATALOG]


@router.get("/queries/{query_id}", summary="Query metadata, SQL and parameter form")
def query(query_id: str, _: Principal = Depends(CATALOG_PERM), session: Session = Depends(get_ro_db)):
    q = CATALOG_BY_ID.get(query_id.upper())
    if q is None:
        raise NotFoundError(f"Unknown query {query_id}")
    out = _summary(q)
    out.update(
        {
            "tables": list(q.tables),
            "explanation": q.explanation,
            "expected_output": list(q.expected_output),
            "interpretation": q.interpretation,
            "relevance": q.relevance,
            "sql": raw_sql(q.id),
            "parameters": parameter_form(session, q),
            "chart": q.chart,
        }
    )
    session.rollback()
    return out


@router.post("/queries/{query_id}/execute", summary="Execute a catalog query (read-only role)")
def execute(
    query_id: str,
    body: CatalogRunRequest,
    principal: Principal = Depends(CATALOG_PERM),
    ro: Session = Depends(get_ro_db),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = run_catalog_query(
        ro,
        session,
        principal,
        query_id,
        body.parameters,
        source=ExecutionSource.API,
        explain=body.explain,
        ticket_number=body.ticket_number,
    )
    session.commit()
    return result.as_dict()


@router.post("/adhoc", summary="Execute validated ad-hoc SELECT / WITH / EXPLAIN (analysts)")
def adhoc(
    body: AdhocRequest,
    principal: Principal = Depends(require(Permission.SQLLAB_ADHOC)),
    ro: Session = Depends(get_ro_db),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = run_adhoc_query(
        ro, session, principal, body.sql, source=ExecutionSource.API, ticket_number=body.ticket_number
    )
    session.commit()
    return result.as_dict()


@router.get("/runs", summary="Execution history")
def runs(
    mine: bool = False,
    limit: int = Query(50, le=500),
    principal: Principal = Depends(CATALOG_PERM),
    session: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = (
        select(SqlQueryRun, SupportTicket.ticket_number)
        .outerjoin(SupportTicket, SupportTicket.id == SqlQueryRun.ticket_id)
        .order_by(SqlQueryRun.id.desc())
        .limit(limit)
    )
    if mine:
        stmt = stmt.where(SqlQueryRun.executed_by == principal.username)
    return [
        {
            "run_uid": r.run_uid,
            "query_id": r.query_id,
            "is_adhoc": r.is_adhoc,
            "is_explain": r.is_explain,
            "status": r.status.value,
            "row_count": r.row_count,
            "duration_ms": r.duration_ms,
            "executed_by": r.executed_by,
            "source": r.source.value,
            "executed_at": r.executed_at,
            "ticket_number": t,
            "parameters": r.parameters,
            "error_message": r.error_message,
            "sql_text": r.sql_text if r.is_adhoc else None,
        }
        for r, t in session.execute(stmt)
    ]


@router.get("/runs/{run_uid}", summary="Get one logged query run")
def run(run_uid: str, _: Principal = Depends(CATALOG_PERM), session: Session = Depends(get_db)) -> dict[str, Any]:
    r = session.scalar(select(SqlQueryRun).where(SqlQueryRun.run_uid == run_uid))
    if r is None:
        raise NotFoundError(f"SQL run {run_uid} not found")
    return {
        "run_uid": r.run_uid,
        "query_id": r.query_id,
        "sql_text": r.sql_text,
        "parameters": r.parameters,
        "status": r.status.value,
        "row_count": r.row_count,
        "duration_ms": r.duration_ms,
        "executed_by": r.executed_by,
        "executed_at": r.executed_at,
        "result_preview": r.result_preview,
        "error_message": r.error_message,
    }
