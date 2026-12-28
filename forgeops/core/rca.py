"""Root Cause Analysis workflow.

An RCA moves DRAFT -> IN_REVIEW -> APPROVED. Approval (permission ``rca:approve``,
administrators only - separation of duties) requires either a CONFIRMED root cause,
or an UNRESOLVED/SUSPECTED one together with at least one open preventive action.
Findings marked CONFIRMED must cite evidence.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit
from forgeops.common.errors import (
    InvalidTransitionError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
)
from forgeops.common.timeutils import utcnow
from forgeops.core.incidents import _activity, get_ticket
from forgeops.db.enums import (
    ActivityType,
    AuthoredBy,
    FindingVerification,
    RcaStatus,
    RootCauseCategory,
    RootCauseStatus,
)
from forgeops.db.models import RcaReport, SupportTicket
from forgeops.security.rbac import Permission, Principal


class TimelineEntry(BaseModel):
    at: datetime
    description: str = Field(min_length=3, max_length=1000)
    source: str | None = Field(default=None, max_length=120)


class EvidenceItem(BaseModel):
    ref: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=3, max_length=1000)
    link: str | None = Field(default=None, max_length=255)


class SqlQueryItem(BaseModel):
    label: str = Field(min_length=2, max_length=160)
    query_id: str | None = Field(default=None, max_length=10)
    run_uid: str | None = Field(default=None, max_length=24)
    sql: str | None = Field(default=None, max_length=20000)
    purpose: str = Field(default="", max_length=1000)
    result_summary: str = Field(default="", max_length=2000)


class RcaFinding(BaseModel):
    statement: str = Field(min_length=3, max_length=2000)
    verification: FindingVerification
    evidence_refs: list[str] = Field(default_factory=list)


class PreventiveAction(BaseModel):
    action: str = Field(min_length=3, max_length=1000)
    owner: str = Field(min_length=2, max_length=120)
    due_date: date | None = None
    status: Literal["OPEN", "IN_PROGRESS", "DONE"] = "OPEN"


class RcaDocument(BaseModel):
    incident_summary: str = Field(default="", max_length=10000)
    business_impact: str = Field(default="", max_length=10000)
    initial_observations: str = Field(default="", max_length=10000)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    sql_queries: list[SqlQueryItem] = Field(default_factory=list)
    findings: list[RcaFinding] = Field(default_factory=list)
    root_cause: str = Field(default="", max_length=10000)
    root_cause_status: RootCauseStatus = RootCauseStatus.UNRESOLVED
    root_cause_category: RootCauseCategory = RootCauseCategory.UNKNOWN
    resolution: str = Field(default="", max_length=10000)
    preventive_actions: list[PreventiveAction] = Field(default_factory=list)

    @field_validator("timeline")
    @classmethod
    def _sort_timeline(cls, v: list[TimelineEntry]) -> list[TimelineEntry]:
        return sorted(v, key=lambda e: e.at)


def approval_problems(doc: RcaDocument) -> list[str]:
    problems: list[str] = []
    if len(doc.incident_summary.strip()) < 20:
        problems.append("Incident summary is missing or too short")
    if not doc.timeline:
        problems.append("Investigation timeline is empty")
    if not doc.evidence and not doc.sql_queries:
        problems.append("At least one evidence item or SQL query is required")
    evidence_refs = (
        {e.ref for e in doc.evidence}
        | {q.run_uid for q in doc.sql_queries if q.run_uid}
        | {q.query_id for q in doc.sql_queries if q.query_id}
    )
    for f in doc.findings:
        if f.verification == FindingVerification.CONFIRMED and not f.evidence_refs:
            problems.append(f"Confirmed finding has no evidence reference: {f.statement[:60]}")
        unknown = [r for r in f.evidence_refs if r not in evidence_refs]
        if unknown:
            problems.append(f"Finding cites unknown evidence {unknown}: {f.statement[:60]}")
    if doc.root_cause_status == RootCauseStatus.CONFIRMED:
        if len(doc.root_cause.strip()) < 10:
            problems.append("A confirmed root cause must be described")
        if not any(f.verification == FindingVerification.CONFIRMED for f in doc.findings):
            problems.append("A confirmed root cause needs at least one confirmed finding")
    elif not any(a.status != "DONE" for a in doc.preventive_actions):
        problems.append("A suspected/unresolved root cause needs at least one open follow-up action")
    if not doc.resolution.strip():
        problems.append("Resolution section is empty")
    return problems


def to_document(rca: RcaReport) -> RcaDocument:
    return RcaDocument(
        incident_summary=rca.incident_summary,
        business_impact=rca.business_impact,
        initial_observations=rca.initial_observations,
        timeline=rca.timeline,
        evidence=rca.evidence,
        sql_queries=rca.sql_queries,
        findings=rca.findings,
        root_cause=rca.root_cause,
        root_cause_status=rca.root_cause_status,
        root_cause_category=rca.root_cause_category,
        resolution=rca.resolution,
        preventive_actions=rca.preventive_actions,
    )


def get_rca(session: Session, principal: Principal, ticket_number: str) -> tuple[SupportTicket, RcaReport | None]:
    principal.require(Permission.RCA_READ)
    ticket = get_ticket(session, ticket_number, principal)
    rca = session.scalar(select(RcaReport).where(RcaReport.ticket_id == ticket.id))
    return ticket, rca


def save_rca(
    session: Session,
    actor: Principal,
    ticket_number: str,
    doc: RcaDocument,
    *,
    authored_by: AuthoredBy = AuthoredBy.HUMAN,
) -> RcaReport:
    actor.require(Permission.RCA_WRITE)
    ticket = get_ticket(session, ticket_number, actor, for_update=True)
    rca = session.scalar(select(RcaReport).where(RcaReport.ticket_id == ticket.id))
    payload = doc.model_dump(mode="json")
    now = utcnow()
    if rca is None:
        rca = RcaReport(
            ticket_id=ticket.id,
            status=RcaStatus.DRAFT,
            author_name=actor.full_name,
            author_user_id=actor.user_id,
            authored_by=authored_by,
            created_at=now,
            updated_at=now,
            version=1,
            **payload,
        )
        session.add(rca)
        action = "created"
    else:
        if rca.status == RcaStatus.APPROVED:
            raise InvalidTransitionError("Approved RCAs are immutable; re-open it for revision first")
        for key, value in payload.items():
            setattr(rca, key, value)
        rca.version += 1
        rca.updated_at = now
        if authored_by == AuthoredBy.HUMAN:
            rca.authored_by = AuthoredBy.HUMAN
        action = "updated"
    session.flush()
    _activity(
        session,
        ticket,
        actor,
        ActivityType.RCA_UPDATED,
        to_value=rca.status.value,
        note=f"RCA {action} (version {rca.version}, root cause {doc.root_cause_status.value})",
    )
    record_audit(
        session,
        actor=actor,
        action=f"rca.{action}",
        entity_type="rca",
        entity_id=ticket.ticket_number,
        details={
            "version": rca.version,
            "root_cause_status": doc.root_cause_status.value,
            "authored_by": authored_by.value,
        },
    )
    return rca


def change_rca_status(
    session: Session, actor: Principal, ticket_number: str, target: RcaStatus, reviewer_note: str | None = None
) -> RcaReport:
    ticket = get_ticket(session, ticket_number, actor, for_update=True)
    rca = session.scalar(select(RcaReport).where(RcaReport.ticket_id == ticket.id))
    if rca is None:
        raise NotFoundError("No RCA exists for this ticket yet")
    current = RcaStatus(rca.status)
    allowed = {
        RcaStatus.DRAFT: {RcaStatus.IN_REVIEW},
        RcaStatus.IN_REVIEW: {RcaStatus.APPROVED, RcaStatus.DRAFT},
        RcaStatus.APPROVED: {RcaStatus.DRAFT},
    }
    if target not in allowed[current]:
        raise InvalidTransitionError(f"RCA cannot move from {current.value} to {target.value}")
    if target == RcaStatus.APPROVED:
        actor.require(Permission.RCA_APPROVE)
        # Separation of duties: whoever created the RCA cannot approve it (name check for pre-0002 RCAs).
        is_author = (
            rca.author_user_id == actor.user_id
            if rca.author_user_id is not None
            else rca.author_name == actor.full_name
        )
        if is_author:
            raise PermissionDeniedError(
                "Separation of duties: the author of an RCA cannot approve it - another administrator must review it",
                details={"required": "a reviewer other than the author"},
            )
        problems = approval_problems(to_document(rca))
        if problems:
            raise ValidationFailedError("RCA is not ready for approval", details={"problems": problems})
        rca.reviewer_name = actor.full_name
        rca.approved_at = utcnow()
    else:
        actor.require(Permission.RCA_WRITE)
        if target == RcaStatus.DRAFT:
            rca.approved_at = None
    rca.status = target
    rca.updated_at = utcnow()
    _activity(
        session,
        ticket,
        actor,
        ActivityType.RCA_UPDATED,
        from_value=current.value,
        to_value=target.value,
        note=reviewer_note or f"RCA moved to {target.value}",
    )
    record_audit(
        session,
        actor=actor,
        action="rca.status",
        entity_type="rca",
        entity_id=ticket.ticket_number,
        details={"from": current.value, "to": target.value},
    )
    return rca


_VERIFICATION_LABEL = {
    FindingVerification.CONFIRMED: "CONFIRMED",
    FindingVerification.SUSPECTED: "SUSPECTED - not yet proven",
    FindingVerification.NEEDS_VERIFICATION: "REQUIRES VERIFICATION",
}


def render_markdown(ticket: SupportTicket, rca: RcaReport, names: dict[str, dict[int, str]] | None = None) -> str:
    """Render the RCA as a professional, self-contained Markdown report."""
    doc = to_document(rca)
    names = names or {}
    partner = names.get("partners", {}).get(ticket.partner_id or -1, "-")
    facility = names.get("facilities", {}).get(ticket.facility_id or -1, "-")
    lines = [
        f"# Root Cause Analysis - {ticket.ticket_number}",
        "",
        f"**{ticket.title}**",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Ticket | {ticket.ticket_number} ({ticket.ticket_type.value}) |",
        f"| Severity / priority | {ticket.severity.value} / {ticket.priority.value} |",
        f"| Category | {ticket.category.value} |",
        f"| Partner / facility | {partner} / {facility} |",
        f"| Ticket status | {ticket.status.value} |",
        f"| RCA status | {rca.status.value} (version {rca.version}) |",
        f"| Root cause status | **{doc.root_cause_status.value}** |",
        f"| Root cause category | {doc.root_cause_category.value} |",
        f"| Author | {rca.author_name}"
        + (" (drafted with ResolveIQ, human reviewed)" if rca.authored_by == AuthoredBy.RESOLVEIQ_DRAFT else "")
        + " |",
        f"| Reviewer | {rca.reviewer_name or '-'} |",
        f"| Approved at | {rca.approved_at.isoformat() if rca.approved_at else '-'} |",
        "",
        "## 1. Incident summary",
        "",
        doc.incident_summary or "_Not documented._",
        "",
        "## 2. Business and operational impact",
        "",
        doc.business_impact or "_Not documented._",
        "",
        "## 3. Initial observations",
        "",
        doc.initial_observations or "_Not documented._",
        "",
        "## 4. Investigation timeline (UTC)",
        "",
    ]
    if doc.timeline:
        lines += ["| Time | Event | Source |", "|---|---|---|"]
        lines += [f"| {e.at.strftime('%Y-%m-%d %H:%M')} | {e.description} | {e.source or '-'} |" for e in doc.timeline]
    else:
        lines.append("_No timeline entries._")
    lines += ["", "## 5. Evidence collected", ""]
    if doc.evidence:
        lines += ["| Ref | Description |", "|---|---|"] + [
            f"| {e.ref} | {e.description}{f' ({e.link})' if e.link else ''} |" for e in doc.evidence
        ]
    else:
        lines.append("_No evidence attached._")
    lines += ["", "## 6. SQL queries executed", ""]
    if doc.sql_queries:
        for q in doc.sql_queries:
            ref = " / ".join(x for x in (q.query_id, q.run_uid) if x)
            lines += [f"**{q.label}**{f' ({ref})' if ref else ''}", "", f"Purpose: {q.purpose or '-'}", ""]
            if q.sql:
                lines += ["```sql", q.sql.strip(), "```", ""]
            lines += [f"Result: {q.result_summary or '-'}", ""]
    else:
        lines.append("_No queries recorded._")
    lines += ["", "## 7. Findings", ""]
    if doc.findings:
        lines += ["| # | Finding | Verification | Evidence |", "|---|---|---|---|"]
        for i, f in enumerate(doc.findings, 1):
            lines.append(
                f"| {i} | {f.statement} | {_VERIFICATION_LABEL[f.verification]} | {', '.join(f.evidence_refs) or '-'} |"
            )
    else:
        lines.append("_No findings recorded._")
    status_note = {
        RootCauseStatus.CONFIRMED: "Root cause **confirmed** by the evidence above.",
        RootCauseStatus.SUSPECTED: "Root cause is **suspected** - supported by evidence but not yet proven.",
        RootCauseStatus.UNRESOLVED: "Root cause **unresolved** - the statement below is a working hypothesis.",
    }[doc.root_cause_status]
    lines += [
        "",
        "## 8. Root cause",
        "",
        status_note,
        "",
        doc.root_cause or "_Not documented._",
        "",
        "## 9. Resolution",
        "",
        doc.resolution or "_Not documented._",
        "",
        "## 10. Preventive actions",
        "",
    ]
    if doc.preventive_actions:
        lines += ["| Action | Owner | Due | Status |", "|---|---|---|---|"] + [
            f"| {a.action} | {a.owner} | {a.due_date or '-'} | {a.status} |" for a in doc.preventive_actions
        ]
    else:
        lines.append("_No preventive actions recorded._")
    lines += ["", "---", "_Generated by ForgeOps. Synthetic demonstration data; fictional organisations._", ""]
    return "\n".join(lines)
