"""ORM -> JSON-ready dict conversion (with partner-viewer redaction where required)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.common.masking import mask_email
from forgeops.core.incidents import evaluate_ticket_sla
from forgeops.core.rca import to_document
from forgeops.db.enums import Role
from forgeops.db.models import (
    AuditLog,
    DataQualityFinding,
    DataQualityRule,
    DeadLetterEvent,
    ManufacturingPartner,
    RcaReport,
    ReconciliationItem,
    ReconciliationRun,
    SchemaDriftEvent,
    SupportTicket,
    User,
)
from forgeops.security.rbac import ROLE_PERMISSIONS, Principal


def enum(v: Any) -> Any:
    return getattr(v, "value", v)


def user(u: User, partner_codes: dict[int, str] | None = None, *, reveal_email: bool = False) -> dict[str, Any]:
    return {
        "username": u.username,
        "full_name": u.full_name,
        "role": enum(u.role),
        "partner_id": u.partner_id,
        "partner_code": (partner_codes or {}).get(u.partner_id or -1),
        "is_active": u.is_active,
        "is_service_account": u.is_service_account,
        "last_login_at": u.last_login_at,
        "email": u.email if reveal_email else mask_email(u.email),
        "locked": bool(u.locked_until),
        "permissions": sorted(p.value for p in ROLE_PERMISSIONS[Role(u.role)]),
    }


def ticket(
    t: SupportTicket, names: dict[str, dict[int, str]], *, detail: bool = False, principal: Principal | None = None
) -> dict[str, Any]:
    ev = evaluate_ticket_sla(t)
    out: dict[str, Any] = {
        "ticket_number": t.ticket_number,
        "ticket_type": enum(t.ticket_type),
        "title": t.title,
        "category": enum(t.category),
        "severity": enum(t.severity),
        "priority": enum(t.priority),
        "status": enum(t.status),
        "source": enum(t.source),
        "partner_code": names["partners"].get(t.partner_id or -1),
        "facility_code": names["facilities"].get(t.facility_id or -1),
        "line_code": names["lines"].get(t.production_line_id or -1),
        "assignee": names["users"].get(t.assignee_user_id or -1),
        "assignee_name": names["user_names"].get(t.assignee_user_id or -1),
        "reporter_name": t.reporter_name,
        "owner_team": t.owner_team,
        "escalation_level": t.escalation_level,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "first_response_at": t.first_response_at,
        "resolved_at": t.resolved_at,
        "closed_at": t.closed_at,
        "response_due_at": t.response_due_at,
        "resolution_due_at": ev.effective_resolution_due_at,
        "recurrence_key": t.recurrence_key,
        "sla": {
            "response": ev.response_state,
            "resolution": ev.resolution_state,
            "response_minutes": ev.response_minutes,
            "resolution_minutes": ev.resolution_minutes,
            "remaining_minutes": ev.resolution_remaining_minutes,
            "paused_minutes": ev.paused_minutes,
            "escalation_due": ev.escalation_due,
        },
    }
    if detail:
        partner_view = principal is not None and principal.partner_scope is not None
        out["description"] = t.description
        out["resolution_code"] = enum(t.resolution_code)
        out["resolution_notes"] = t.resolution_notes
        out["sla_policy"] = {
            "severity": enum(t.sla_policy.severity),
            "name": t.sla_policy.name,
            "response_minutes": t.sla_policy.response_minutes,
            "resolution_minutes": t.sla_policy.resolution_minutes,
            "escalation_after_minutes": t.sla_policy.escalation_after_minutes,
        }
        out["incident"] = (
            None
            if t.incident is None
            else {
                "impact_summary": t.incident.impact_summary,
                "business_impact": t.incident.business_impact,
                "affected_records": t.incident.affected_records,
                "affected_units": t.incident.affected_units,
                "impact_started_at": t.incident.impact_started_at,
                "impact_ended_at": t.incident.impact_ended_at,
                "detection_method": enum(t.incident.detection_method),
                "affected_systems": t.incident.affected_systems,
            }
        )
        out["activities"] = [
            {
                "activity_type": enum(a.activity_type),
                "from_value": a.from_value,
                "to_value": a.to_value,
                "note": a.note,
                "is_internal": a.is_internal,
                "actor_name": a.actor_name,
                "created_at": a.created_at,
            }
            for a in t.activities
            if not (partner_view and a.is_internal)
        ]
        out["evidence"] = (
            []
            if partner_view
            else [
                {
                    "evidence_type": enum(e.evidence_type),
                    "reference": e.reference,
                    "title": e.title,
                    "description": e.description,
                    "added_by": e.added_by,
                    "added_at": e.added_at,
                }
                for e in t.evidence
            ]
        )
    return out


def rca(r: RcaReport) -> dict[str, Any]:
    return {
        "status": enum(r.status),
        "version": r.version,
        "author_name": r.author_name,
        "reviewer_name": r.reviewer_name,
        "authored_by": enum(r.authored_by),
        "approved_at": r.approved_at,
        "created_at": r.created_at,
        "updated_at": r.updated_at,
        "document": to_document(r).model_dump(mode="json"),
    }


def finding(
    f: DataQualityFinding, rule: DataQualityRule, names: dict[str, dict[int, str]], ticket_numbers: dict[int, str]
) -> dict[str, Any]:
    return {
        "finding_number": f.finding_number,
        "rule_code": rule.rule_code,
        "rule_name": rule.name,
        "severity": enum(f.severity),
        "status": enum(f.status),
        "entity_type": f.entity_type,
        "entity_ref": f.entity_ref,
        "summary": f.summary,
        "affected_count": f.affected_count,
        "affected_record_refs": f.affected_record_refs,
        "partner_code": names["partners"].get(f.partner_id or -1),
        "facility_code": names["facilities"].get(f.facility_id or -1),
        "detected_at": f.detected_at,
        "last_seen_at": f.last_seen_at,
        "occurrence_count": f.occurrence_count,
        "evidence": f.evidence,
        "ticket_number": ticket_numbers.get(f.ticket_id or -1),
        "resolution_notes": f.resolution_notes,
        "resolved_by": f.resolved_by,
        "resolved_at": f.resolved_at,
    }


def dlq(
    e: DeadLetterEvent, partners: dict[int, str], runs: dict[int, str] | None = None, *, include_payload: bool = True
) -> dict[str, Any]:
    out = {
        "dlq_uid": e.dlq_uid,
        "partner_code": partners.get(e.partner_id),
        "record_type": enum(e.record_type),
        "failure_category": enum(e.failure_category),
        "error_code": e.error_code,
        "error_message": e.error_message,
        "status": enum(e.status),
        "attempts": e.attempts,
        "max_attempts": e.max_attempts,
        "is_retryable": e.is_retryable,
        "next_retry_at": e.next_retry_at,
        "created_at": e.created_at,
        "last_attempt_at": e.last_attempt_at,
        "resolved_by": e.resolved_by,
        "resolved_at": e.resolved_at,
        "resolution_note": e.resolution_note,
        "run_uid": (runs or {}).get(e.run_id or -1),
    }
    if include_payload:
        out["payload"] = e.payload
    return out


def drift(d: SchemaDriftEvent, partners: dict[int, str], runs: dict[int, str]) -> dict[str, Any]:
    return {
        "id": d.id,
        "partner_code": partners.get(d.partner_id),
        "run_uid": runs.get(d.run_id or -1),
        "record_type": enum(d.record_type),
        "expected_version": d.expected_version,
        "drift_type": enum(d.drift_type),
        "field_name": d.field_name,
        "expected": d.expected,
        "observed": d.observed,
        "suggested_mapping": d.suggested_mapping,
        "affected_records": d.affected_records,
        "sample_record_refs": d.sample_record_refs,
        "message": d.message,
        "status": enum(d.status),
        "detected_at": d.detected_at,
    }


def recon_run(
    r: ReconciliationRun,
    partners: dict[int, str],
    facilities: dict[int, str],
    items: list[ReconciliationItem] | None = None,
) -> dict[str, Any]:
    out = {
        "run_uid": r.run_uid,
        "recon_type": enum(r.recon_type),
        "partner_code": partners.get(r.partner_id or -1),
        "facility_code": facilities.get(r.facility_id or -1),
        "period_start": r.period_start,
        "period_end": r.period_end,
        "total_checked": r.total_checked,
        "matched": r.matched,
        "missing": r.missing,
        "duplicate": r.duplicate,
        "mismatched": r.mismatched,
        "reconciliation_pct": float(r.reconciliation_pct),
        "status": enum(r.status),
        "executed_by": r.executed_by,
        "executed_at": r.executed_at,
        "summary": r.summary,
    }
    if items is not None:
        out["items"] = [
            {
                "item_key": i.item_key,
                "outcome": enum(i.outcome),
                "partner_value": float(i.partner_value) if i.partner_value is not None else None,
                "internal_value": float(i.internal_value) if i.internal_value is not None else None,
                "difference": float(i.difference) if i.difference is not None else None,
                "facility_code": facilities.get(i.facility_id or -1),
                "details": i.details,
            }
            for i in items
        ]
    return out


def audit(a: AuditLog) -> dict[str, Any]:
    return {
        "id": a.id,
        "occurred_at": a.occurred_at,
        "actor_username": a.actor_username,
        "actor_role": a.actor_role,
        "source": enum(a.source),
        "action": a.action,
        "entity_type": a.entity_type,
        "entity_id": a.entity_id,
        "outcome": enum(a.outcome),
        "request_id": a.request_id,
        "client_ip": a.client_ip,
        "details": a.details,
    }


def partner_codes(session: Session) -> dict[int, str]:
    return {
        pid: code for pid, code in session.execute(select(ManufacturingPartner.id, ManufacturingPartner.partner_code))
    }
