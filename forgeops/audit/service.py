"""Audit trail service.

* :func:`record_audit` writes in the caller's transaction, so the audit record and
  the business change commit (or roll back) together.
* :func:`record_audit_now` writes in its own short transaction - used for denials and
  failures, which must be recorded even though the business transaction rolls back.

Details are passed through :func:`mask_data` so secrets never reach the audit table.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.common.masking import mask_data
from forgeops.common.timeutils import utcnow
from forgeops.db.enums import AuditOutcome, AuditSource
from forgeops.db.models import AuditLog
from forgeops.logging_config import request_id_var
from forgeops.security.rbac import Principal

log = logging.getLogger(__name__)


def _build(
    actor: Principal | None,
    action: str,
    outcome: AuditOutcome,
    entity_type: str | None,
    entity_id: str | int | None,
    details: dict[str, Any] | None,
    source: AuditSource | None,
    client_ip: str | None,
) -> AuditLog:
    rid = request_id_var.get()
    return AuditLog(
        occurred_at=utcnow(),
        actor_user_id=actor.user_id if actor else None,
        actor_username=actor.username if actor else "anonymous",
        actor_role=actor.role.value if actor else None,
        source=source or (actor.source if actor else AuditSource.SYSTEM),
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        outcome=outcome,
        request_id=None if rid == "-" else rid,
        client_ip=client_ip,
        details=mask_data(details or {}),
    )


def record_audit(
    session: Session,
    *,
    actor: Principal | None,
    action: str,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    entity_type: str | None = None,
    entity_id: str | int | None = None,
    details: dict[str, Any] | None = None,
    source: AuditSource | None = None,
    client_ip: str | None = None,
) -> AuditLog:
    entry = _build(actor, action, outcome, entity_type, entity_id, details, source, client_ip)
    session.add(entry)
    return entry


def record_audit_now(
    *,
    actor: Principal | None,
    action: str,
    outcome: AuditOutcome,
    entity_type: str | None = None,
    entity_id: str | int | None = None,
    details: dict[str, Any] | None = None,
    source: AuditSource | None = None,
    client_ip: str | None = None,
) -> None:
    """Persist an audit record in an independent transaction. Never raises."""
    from forgeops.db.session import app_session

    try:
        with app_session() as session:
            session.add(_build(actor, action, outcome, entity_type, entity_id, details, source, client_ip))
            session.commit()
    except Exception:  # auditing must not break the caller; the failure itself is logged
        log.exception("Failed to persist audit record for action %s", action)


def search_audit_logs(
    session: Session,
    *,
    actor: str | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    outcome: AuditOutcome | None = None,
    source: AuditSource | None = None,
    since=None,
    until=None,
    limit: int = 200,
    offset: int = 0,
) -> list[AuditLog]:
    stmt = select(AuditLog)
    if actor:
        stmt = stmt.where(AuditLog.actor_username.ilike(f"%{actor}%"))
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"{action}%"))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if outcome:
        stmt = stmt.where(AuditLog.outcome == outcome)
    if source:
        stmt = stmt.where(AuditLog.source == source)
    if since:
        stmt = stmt.where(AuditLog.occurred_at >= since)
    if until:
        stmt = stmt.where(AuditLog.occurred_at < until)
    stmt = stmt.order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc()).limit(min(limit, 1000)).offset(offset)
    return list(session.scalars(stmt))
