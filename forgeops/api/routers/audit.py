"""Audit trail (administrators)."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from forgeops.api import serializers as ser
from forgeops.api.deps import get_db, require
from forgeops.audit.service import search_audit_logs
from forgeops.common.timeutils import day_end, day_start
from forgeops.db.enums import AuditOutcome, AuditSource
from forgeops.db.models import AuditLog
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/audit", tags=["Audit"])
READ = require(Permission.AUDIT_READ)


@router.get("/logs", summary="Search the audit trail")
def logs(
    actor: str | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    outcome: AuditOutcome | None = None,
    source: AuditSource | None = None,
    since: date | None = None,
    until: date | None = None,
    limit: int = Query(200, le=1000),
    offset: int = Query(0, ge=0),
    _: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = search_audit_logs(
        session,
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        outcome=outcome,
        source=source,
        since=day_start(since) if since else None,
        until=day_end(until) if until else None,
        limit=limit,
        offset=offset,
    )
    return [ser.audit(a) for a in rows]


@router.get("/summary", summary="Counts by action and outcome")
def summary(_: Principal = Depends(READ), session: Session = Depends(get_db)) -> dict[str, Any]:
    by_action = session.execute(
        select(AuditLog.action, AuditLog.outcome, func.count())
        .group_by(AuditLog.action, AuditLog.outcome)
        .order_by(func.count().desc())
        .limit(60)
    ).all()
    total = session.scalar(select(func.count()).select_from(AuditLog))
    return {"total": total, "by_action": [{"action": a, "outcome": o.value, "count": n} for a, o, n in by_action]}
