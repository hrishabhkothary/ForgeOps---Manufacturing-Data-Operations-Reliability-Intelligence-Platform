"""Data Quality Engine: executes rules, persists findings, manages the finding lifecycle.

Finding lifecycle:  OPEN -> ACKNOWLEDGED -> IN_PROGRESS -> RESOLVED | FALSE_POSITIVE

* Each violation has a fingerprint (rule + stable key). Re-detection of an open finding
  updates ``last_seen_at`` and ``occurrence_count`` instead of creating a duplicate.
* A RESOLVED finding that is detected again is re-opened (the fix did not hold).
* FALSE_POSITIVE findings stay suppressed (``last_seen_at`` is still updated).
* ``verify_finding`` re-runs the rule on demand and resolves the finding only if it is no
  longer reproduced - the "validation after resolution" step.
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit
from forgeops.common.errors import InvalidTransitionError, NotFoundError, ValidationFailedError
from forgeops.common.numbering import next_finding_number, next_run_number
from forgeops.common.timeutils import utcnow
from forgeops.db.enums import (
    OPEN_FINDING_STATUSES,
    DetectionMethod,
    DqRunStatus,
    DqSeverity,
    EvidenceType,
    FindingStatus,
    Severity,
    TicketCategory,
    TicketSource,
)
from forgeops.db.models import DataQualityFinding, DataQualityRule, DataQualityRun, Facility, ManufacturingPartner
from forgeops.quality.rules import RULES, RULES_BY_CODE, Violation
from forgeops.security.rbac import SYSTEM_PRINCIPAL, Permission, Principal

DQ_TO_TICKET_SEVERITY = {
    DqSeverity.CRITICAL: Severity.SEV2,
    DqSeverity.HIGH: Severity.SEV3,
    DqSeverity.MEDIUM: Severity.SEV3,
    DqSeverity.LOW: Severity.SEV4,
}
RULE_CATEGORY = {
    "DQ-001": TicketCategory.SERIAL_NUMBER,
    "DQ-005": TicketCategory.EVENT_SEQUENCE,
    "DQ-009": TicketCategory.SHIPMENT_DISCREPANCY,
    "DQ-012": TicketCategory.FIRMWARE,
    "DQ-013": TicketCategory.SERIAL_NUMBER,
}


def fingerprint(rule_code: str, key: str) -> str:
    return hashlib.sha256(f"{rule_code}|{key}".encode()).hexdigest()


def sync_rule_catalog(session: Session) -> int:
    """Insert missing rule definitions (existing ones keep their admin-edited settings)."""
    existing = {code for (code,) in session.execute(select(DataQualityRule.rule_code))}
    added = 0
    for r in RULES:
        if r.code not in existing:
            session.add(
                DataQualityRule(
                    rule_code=r.code,
                    name=r.name,
                    description=r.description,
                    entity_type=r.entity_type,
                    default_severity=r.severity,
                    parameters=r.parameters,
                    auto_create_incident=r.auto_create_incident,
                )
            )
            added += 1
    session.flush()
    return added


def evaluate_rules(
    session: Session, rule_codes: list[str] | None = None, *, now: datetime | None = None
) -> dict[str, tuple[DataQualityRule | None, list[Violation], int]]:
    """Run detectors only (read-only). Returns {code: (rule row, violations, duration_ms)}."""
    now = now or utcnow()
    rows = {r.rule_code: r for r in session.scalars(select(DataQualityRule))}
    codes = rule_codes or [c for c in RULES_BY_CODE if rows.get(c) is None or rows[c].is_enabled]
    unknown = [c for c in codes if c not in RULES_BY_CODE]
    if unknown:
        raise ValidationFailedError(f"Unknown rule code(s): {unknown}")
    results = {}
    for code in codes:
        rule = rows.get(code)
        params = {**RULES_BY_CODE[code].parameters, **(rule.parameters if rule else {})}
        started = time.perf_counter()
        violations = RULES_BY_CODE[code].detector(session, params, now)
        results[code] = (rule, violations, int((time.perf_counter() - started) * 1000))
    return results


def run_data_quality(
    session: Session,
    *,
    rule_codes: list[str] | None = None,
    triggered_by: str = "system",
    actor: Principal | None = None,
    create_incidents: bool = True,
) -> dict[str, Any]:
    actor = actor or SYSTEM_PRINCIPAL
    actor.require(Permission.DQ_RUN)
    sync_rule_catalog(session)
    now = utcnow()
    run = DataQualityRun(
        run_uid=next_run_number(session, "DQR"),
        started_at=now,
        triggered_by=triggered_by[:80],
        status=DqRunStatus.COMPLETED,
    )
    session.add(run)
    session.flush()
    results = evaluate_rules(session, rule_codes, now=now)
    new = reopened = still_open = 0
    details: dict[str, Any] = {}
    incidents_created: list[str] = []
    for code, (rule, violations, duration) in results.items():
        assert rule is not None
        stats = {"violations": len(violations), "new": 0, "reopened": 0, "duration_ms": duration}
        for v in violations:
            fp = fingerprint(code, v.fingerprint_key)
            finding = session.scalar(
                select(DataQualityFinding).where(
                    DataQualityFinding.rule_id == rule.id, DataQualityFinding.fingerprint == fp
                )
            )
            severity = v.severity or rule.default_severity
            if finding is None:
                finding = DataQualityFinding(
                    finding_number=next_finding_number(session),
                    rule_id=rule.id,
                    first_run_id=run.id,
                    last_run_id=run.id,
                    severity=severity,
                    entity_type=v.entity_type,
                    entity_ref=v.entity_ref[:160],
                    affected_record_refs=v.affected_refs[:200],
                    affected_count=v.affected_count,
                    partner_id=v.partner_id,
                    facility_id=v.facility_id,
                    summary=v.summary[:400],
                    evidence=_jsonable(v.evidence),
                    fingerprint=fp,
                    status=FindingStatus.OPEN,
                    detected_at=now,
                    last_seen_at=now,
                    occurrence_count=1,
                )
                session.add(finding)
                session.flush()
                new += 1
                stats["new"] += 1
                if create_incidents and rule.auto_create_incident:
                    number = _raise_incident(session, rule, finding)
                    if number:
                        incidents_created.append(number)
            else:
                grew = v.affected_count > finding.affected_count
                finding.last_seen_at = now
                finding.last_run_id = run.id
                finding.occurrence_count += 1
                finding.affected_record_refs = v.affected_refs[:200]
                finding.affected_count = v.affected_count
                finding.summary = v.summary[:400]
                finding.evidence = _jsonable(v.evidence)
                # A resolved finding re-opens only when the violation grew (new occurrences after the fix).
                # Historical violations that remain visible after resolution do not flap back open.
                if finding.status == FindingStatus.RESOLVED and grew:
                    finding.status = FindingStatus.OPEN
                    finding.resolution_notes = (
                        (finding.resolution_notes or "") + f"\nRe-opened by {run.run_uid}: new occurrences detected."
                    ).strip()
                    reopened += 1
                    stats["reopened"] += 1
                elif finding.status in OPEN_FINDING_STATUSES:
                    still_open += 1
        details[code] = stats
    run.finished_at = utcnow()
    run.rules_executed = len(results)
    run.findings_new = new
    run.findings_reopened = reopened
    run.findings_still_open = still_open
    run.details = {"rules": details, "incidents_created": incidents_created}
    record_audit(
        session,
        actor=actor,
        action="dq.run",
        entity_type="dq_run",
        entity_id=run.run_uid,
        details={"rules": len(results), "new": new, "reopened": reopened, "incidents": incidents_created},
    )
    return {
        "run_uid": run.run_uid,
        "rules_executed": len(results),
        "findings_new": new,
        "findings_reopened": reopened,
        "findings_still_open": still_open,
        "incidents_created": incidents_created,
        "rules": details,
    }


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "is_finite"):  # Decimal
        return float(value)
    return value


def _raise_incident(session: Session, rule: DataQualityRule, finding: DataQualityFinding) -> str | None:
    from forgeops.core import incidents

    partner_code = (
        session.scalar(select(ManufacturingPartner.partner_code).where(ManufacturingPartner.id == finding.partner_id))
        if finding.partner_id
        else None
    )
    facility_code = (
        session.scalar(select(Facility.facility_code).where(Facility.id == finding.facility_id))
        if finding.facility_id
        else None
    )
    key = f"DQ|{rule.rule_code}|{partner_code or '-'}|{facility_code or '-'}"
    existing = incidents.open_ticket_for_recurrence(session, key)
    if existing is not None:
        incidents.add_note(
            session,
            SYSTEM_PRINCIPAL,
            existing.ticket_number,
            f"Data-quality rule {rule.rule_code} raised a further finding {finding.finding_number}: {finding.summary}",
        )
        number = existing.ticket_number
    else:
        ticket = incidents.create_ticket(
            session,
            SYSTEM_PRINCIPAL,
            title=f"{rule.name}: {finding.entity_ref}"[:200],
            description=(
                f"Automatically raised by data-quality rule {rule.rule_code} ({rule.name}).\n\n"
                f"Finding {finding.finding_number}: {finding.summary}\n\nRule definition: "
                f"{rule.description}"
            ),
            category=RULE_CATEGORY.get(rule.rule_code, TicketCategory.DATA_QUALITY),
            severity=DQ_TO_TICKET_SEVERITY[DqSeverity(finding.severity)],
            source=TicketSource.DATA_QUALITY,
            partner_code=partner_code,
            facility_code=facility_code,
            recurrence_key=key,
            incident=incidents.IncidentInfo(
                impact_summary=finding.summary,
                affected_records=finding.affected_count,
                impact_started_at=finding.detected_at,
                detection_method=DetectionMethod.DATA_QUALITY_RULE,
                affected_systems=["Data Quality Engine"],
            ),
        )
        number = ticket.ticket_number
    incidents.add_evidence(
        session,
        SYSTEM_PRINCIPAL,
        number,
        evidence_type=EvidenceType.DQ_FINDING,
        reference=finding.finding_number,
        title=f"{rule.rule_code} finding {finding.finding_number}",
        description=finding.summary,
    )
    ticket_id = incidents.get_ticket(session, number, SYSTEM_PRINCIPAL).id
    finding.ticket_id = ticket_id
    if finding.status == FindingStatus.OPEN:
        finding.status = FindingStatus.IN_PROGRESS
    return number


# ----------------------------------------------------------------------------- finding lifecycle
FINDING_TRANSITIONS = {
    FindingStatus.OPEN: {
        FindingStatus.ACKNOWLEDGED,
        FindingStatus.IN_PROGRESS,
        FindingStatus.RESOLVED,
        FindingStatus.FALSE_POSITIVE,
    },
    FindingStatus.ACKNOWLEDGED: {FindingStatus.IN_PROGRESS, FindingStatus.RESOLVED, FindingStatus.FALSE_POSITIVE},
    FindingStatus.IN_PROGRESS: {FindingStatus.RESOLVED, FindingStatus.FALSE_POSITIVE, FindingStatus.ACKNOWLEDGED},
    FindingStatus.RESOLVED: {FindingStatus.OPEN},
    FindingStatus.FALSE_POSITIVE: {FindingStatus.OPEN},
}


def get_finding(session: Session, principal: Principal, number: str) -> DataQualityFinding:
    finding = session.scalar(select(DataQualityFinding).where(DataQualityFinding.finding_number == number))
    if finding is None or not principal.can_see_partner(finding.partner_id):
        raise NotFoundError(f"Finding {number} not found")
    return finding


def update_finding(
    session: Session, actor: Principal, number: str, status: FindingStatus, note: str | None = None
) -> DataQualityFinding:
    actor.require(Permission.DQ_MANAGE)
    finding = get_finding(session, actor, number)
    current = FindingStatus(finding.status)
    if status not in FINDING_TRANSITIONS[current]:
        raise InvalidTransitionError(f"Finding cannot move from {current.value} to {status.value}")
    if status in (FindingStatus.RESOLVED, FindingStatus.FALSE_POSITIVE) and len((note or "").strip()) < 5:
        raise ValidationFailedError("Resolution notes are required")
    finding.status = status
    if status in (FindingStatus.RESOLVED, FindingStatus.FALSE_POSITIVE):
        finding.resolved_by = actor.username
        finding.resolved_at = utcnow()
        finding.resolution_notes = note.strip()
    elif note:
        finding.resolution_notes = ((finding.resolution_notes or "") + "\n" + note.strip()).strip()
    record_audit(
        session,
        actor=actor,
        action="dq.finding.update",
        entity_type="dq_finding",
        entity_id=number,
        details={"from": current.value, "to": status.value},
    )
    return finding


def verify_finding(session: Session, actor: Principal, number: str) -> dict[str, Any]:
    """Re-run the finding's rule; resolve it only if the violation is no longer reproduced."""
    actor.require(Permission.DQ_MANAGE)
    finding = get_finding(session, actor, number)
    rule = session.get(DataQualityRule, finding.rule_id)
    results = evaluate_rules(session, [rule.rule_code])
    _, violations, _ = results[rule.rule_code]
    still = any(fingerprint(rule.rule_code, v.fingerprint_key) == finding.fingerprint for v in violations)
    now = utcnow()
    if still:
        finding.last_seen_at = now
        message = f"{number} is still reproduced by {rule.rule_code} - not resolved"
    else:
        previous = finding.status
        finding.status = FindingStatus.RESOLVED
        finding.resolved_by = actor.username
        finding.resolved_at = now
        finding.resolution_notes = (
            (finding.resolution_notes or "")
            + f"\nVerified {now:%Y-%m-%d %H:%M} UTC: {rule.rule_code} re-run no longer "
            f"reproduces the violation."
        ).strip()
        message = f"{number} verified as fixed ({previous.value} -> RESOLVED)"
    record_audit(
        session,
        actor=actor,
        action="dq.finding.verify",
        entity_type="dq_finding",
        entity_id=number,
        details={"still_present": still},
    )
    return {"finding_number": number, "still_present": still, "status": finding.status.value, "message": message}


def finding_trend(session: Session, principal: Principal, days: int = 30) -> list[dict[str, Any]]:
    from datetime import timedelta

    start = utcnow() - timedelta(days=days)
    stmt = (
        select(
            func.date_trunc("day", DataQualityFinding.detected_at).label("day"),
            DataQualityRule.rule_code,
            DataQualityFinding.severity,
            func.count(),
        )
        .join(DataQualityRule, DataQualityRule.id == DataQualityFinding.rule_id)
        .where(DataQualityFinding.detected_at >= start)
        .group_by("day", DataQualityRule.rule_code, DataQualityFinding.severity)
        .order_by("day")
    )
    if principal.partner_scope is not None:
        stmt = stmt.where(DataQualityFinding.partner_id == principal.partner_scope)
    return [{"day": d, "rule_code": c, "severity": s.value, "findings": n} for d, c, s, n in session.execute(stmt)]
