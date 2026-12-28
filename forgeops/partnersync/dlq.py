"""Dead-letter queue: inspection, reprocessing (optionally with a corrected payload),
discarding, bulk replay and scheduled retries. Every operation is audited.

Reprocessing goes through exactly the same pipeline as first-time ingestion, so a
replayed record can never bypass validation or overwrite an existing valid record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit
from forgeops.common.errors import InvalidTransitionError, NotFoundError, ValidationFailedError
from forgeops.common.timeutils import utcnow
from forgeops.db.enums import DlqStatus, FailureCategory, RecordStatus, RecordType, SourceChannel
from forgeops.db.models import DeadLetterEvent, IngestionRecord, IngestionRun, ManufacturingPartner
from forgeops.partnersync.parsers import record_hash
from forgeops.partnersync.pipeline import finish_run, process_raw, start_run
from forgeops.partnersync.retry import DLQ_RETRY_POLICY
from forgeops.security.rbac import Permission, Principal


@dataclass
class ReprocessResult:
    dlq_uid: str
    success: bool
    status: DlqStatus
    message: str
    run_uid: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _partner_code(session: Session, partner_id: int) -> str:
    return session.get(ManufacturingPartner, partner_id).partner_code


def list_dlq(
    session: Session,
    principal: Principal,
    *,
    status: list[DlqStatus] | None = None,
    partner_code: str | None = None,
    error_code: str | None = None,
    run_uid: str | None = None,
    category: FailureCategory | None = None,
    limit: int = 200,
    offset: int = 0,
) -> tuple[list[DeadLetterEvent], int]:
    principal.require(Permission.PARTNERSYNC_READ)
    stmt = select(DeadLetterEvent)
    conds = []
    if principal.partner_scope is not None:
        conds.append(DeadLetterEvent.partner_id == principal.partner_scope)
    if status:
        conds.append(DeadLetterEvent.status.in_(status))
    if partner_code:
        conds.append(
            DeadLetterEvent.partner_id
            == select(ManufacturingPartner.id)
            .where(ManufacturingPartner.partner_code == partner_code)
            .scalar_subquery()
        )
    if error_code:
        conds.append(DeadLetterEvent.error_code == error_code)
    if category:
        conds.append(DeadLetterEvent.failure_category == category)
    if run_uid:
        conds.append(
            DeadLetterEvent.run_id == select(IngestionRun.id).where(IngestionRun.run_uid == run_uid).scalar_subquery()
        )
    if conds:
        stmt = stmt.where(and_(*conds))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(session.scalars(stmt.order_by(DeadLetterEvent.id.desc()).limit(min(limit, 1000)).offset(offset)))
    return rows, int(total)


def get_dlq(session: Session, principal: Principal, dlq_uid: str, *, for_update: bool = False) -> DeadLetterEvent:
    stmt = select(DeadLetterEvent).where(DeadLetterEvent.dlq_uid == dlq_uid)
    if for_update:
        stmt = stmt.with_for_update()
    ev = session.scalar(stmt)
    if ev is None or not principal.can_see_partner(ev.partner_id):
        raise NotFoundError(f"Dead-letter entry {dlq_uid} not found")
    return ev


def reprocess(
    session: Session,
    actor: Principal,
    dlq_uid: str,
    *,
    corrected_payload: dict[str, Any] | None = None,
    note: str | None = None,
) -> ReprocessResult:
    actor.require(Permission.PARTNERSYNC_REPROCESS)
    ev = get_dlq(session, actor, dlq_uid, for_update=True)
    if ev.status in (DlqStatus.REPROCESSED, DlqStatus.DISCARDED):
        raise InvalidTransitionError(f"{dlq_uid} is already {ev.status.value}")
    partner_code = _partner_code(session, ev.partner_id)
    now = utcnow()
    if ev.failure_category == FailureCategory.FETCH_FAILURE:
        from forgeops.partnersync.connectors import refetch_page

        ok, outcome, message = refetch_page(session, actor, ev, partner_code)
        run_uid = outcome.run_uid if outcome else None
    else:
        if corrected_payload is not None and not isinstance(corrected_payload, dict):
            raise ValidationFailedError("Corrected payload must be a JSON object")
        payload = corrected_payload if corrected_payload is not None else ev.payload
        original_run = session.get(IngestionRun, ev.run_id) if ev.run_id else None
        channel = original_run.channel if original_run else SourceChannel.MANUAL
        ctx = start_run(
            session,
            partner_code=partner_code,
            record_type=ev.record_type or RecordType.PRODUCTION_EVENT,
            channel=channel,
            source_name=f"dlq-reprocess:{dlq_uid}",
            triggered_by=actor.username,
            actor=actor,
        )
        ctx.dlq_override = ev
        status = process_raw(ctx, 0, payload)
        outcome = finish_run(ctx, raise_incident=False)
        run_uid = outcome.run_uid
        ok = status in (RecordStatus.ACCEPTED, RecordStatus.DUPLICATE)
        message = (
            f"Reprocessed successfully ({status.value.lower()})"
            if ok
            else f"Still failing: {ev.error_code} - {ev.error_message[:300]}"
        )
        ev.attempts += 1
        ev.last_attempt_at = now
        if ok and ev.ingestion_record_id:
            original = session.get(IngestionRecord, ev.ingestion_record_id)
            if original is not None:
                original.status = RecordStatus.REPROCESSED
                original.processed_at = now
    if ok:
        ev.status = DlqStatus.REPROCESSED
        ev.resolved_by = actor.username
        ev.resolved_at = now
        ev.resolution_note = (note or ("Reprocessed with corrected payload" if corrected_payload else "Reprocessed"))[
            :2000
        ]
        ev.next_retry_at = None
    elif ev.is_retryable and ev.attempts < ev.max_attempts:
        ev.status = DlqStatus.RETRY_SCHEDULED
        ev.next_retry_at = DLQ_RETRY_POLICY.schedule(ev.attempts, now)
    else:
        ev.status = DlqStatus.OPEN
        ev.next_retry_at = None
    record_audit(
        session,
        actor=actor,
        action="partnersync.dlq.reprocess",
        entity_type="dead_letter",
        entity_id=dlq_uid,
        details={
            "success": ok,
            "corrected_payload": corrected_payload is not None,
            "original_payload_sha256": record_hash(ev.payload),
            "replayed_payload_sha256": record_hash(corrected_payload) if corrected_payload else None,
            "run_uid": run_uid,
            "note": note,
        },
    )
    return ReprocessResult(dlq_uid=dlq_uid, success=ok, status=ev.status, message=message, run_uid=run_uid)


def discard(session: Session, actor: Principal, dlq_uid: str, reason: str) -> DeadLetterEvent:
    actor.require(Permission.PARTNERSYNC_REPROCESS)
    if len((reason or "").strip()) < 5:
        raise ValidationFailedError("A reason (at least 5 characters) is required to discard a dead-letter entry")
    ev = get_dlq(session, actor, dlq_uid, for_update=True)
    if ev.status in (DlqStatus.REPROCESSED, DlqStatus.DISCARDED):
        raise InvalidTransitionError(f"{dlq_uid} is already {ev.status.value}")
    ev.status = DlqStatus.DISCARDED
    ev.resolved_by = actor.username
    ev.resolved_at = utcnow()
    ev.resolution_note = reason.strip()[:2000]
    ev.next_retry_at = None
    record_audit(
        session,
        actor=actor,
        action="partnersync.dlq.discard",
        entity_type="dead_letter",
        entity_id=dlq_uid,
        details={"reason": reason.strip()[:500]},
    )
    return ev


def bulk_reprocess(
    session: Session,
    actor: Principal,
    *,
    run_uid: str | None = None,
    partner_code: str | None = None,
    error_code: str | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    actor.require(Permission.PARTNERSYNC_REPROCESS)
    if not (run_uid or partner_code or error_code):
        raise ValidationFailedError("Bulk reprocessing needs at least one filter (run, partner or error code)")
    items, _ = list_dlq(
        session,
        actor,
        status=[DlqStatus.OPEN, DlqStatus.RETRY_SCHEDULED],
        run_uid=run_uid,
        partner_code=partner_code,
        error_code=error_code,
        limit=limit,
    )
    results = [reprocess(session, actor, ev.dlq_uid, note="Bulk reprocess") for ev in reversed(items)]
    ok = sum(1 for r in results if r.success)
    record_audit(
        session,
        actor=actor,
        action="partnersync.dlq.bulk_reprocess",
        entity_type="dead_letter",
        entity_id=run_uid or partner_code or error_code,
        details={"attempted": len(results), "succeeded": ok},
    )
    return {
        "attempted": len(results),
        "succeeded": ok,
        "still_failing": len(results) - ok,
        "failures": [r.as_dict() for r in results if not r.success][:50],
    }


def process_due_retries(session: Session, actor: Principal, *, limit: int = 100) -> dict[str, Any]:
    """Retry RETRY_SCHEDULED entries whose ``next_retry_at`` has passed (called by the scheduler)."""
    due = list(
        session.scalars(
            select(DeadLetterEvent)
            .where(DeadLetterEvent.status == DlqStatus.RETRY_SCHEDULED, DeadLetterEvent.next_retry_at <= utcnow())
            .order_by(DeadLetterEvent.next_retry_at)
            .limit(limit)
        )
    )
    results = [reprocess(session, actor, ev.dlq_uid, note="Scheduled retry") for ev in due]
    return {"due": len(due), "succeeded": sum(1 for r in results if r.success)}


def dlq_summary(session: Session, principal: Principal) -> list[dict[str, Any]]:
    stmt = (
        select(
            ManufacturingPartner.partner_code,
            DeadLetterEvent.status,
            DeadLetterEvent.failure_category,
            DeadLetterEvent.error_code,
            func.count(),
        )
        .join(ManufacturingPartner, ManufacturingPartner.id == DeadLetterEvent.partner_id)
        .group_by(
            ManufacturingPartner.partner_code,
            DeadLetterEvent.status,
            DeadLetterEvent.failure_category,
            DeadLetterEvent.error_code,
        )
    )
    if principal.partner_scope is not None:
        stmt = stmt.where(DeadLetterEvent.partner_id == principal.partner_scope)
    return [
        {"partner": p, "status": s.value, "category": c.value, "error_code": e, "count": n}
        for p, s, c, e, n in session.execute(stmt)
    ]
