"""Incident & support-request lifecycle, SLA metrics and root cause analysis."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.api import serializers as ser
from forgeops.api.deps import get_db, require
from forgeops.api.schemas import (
    AssignRequest,
    EscalateRequest,
    EvidenceRequest,
    NoteRequest,
    RcaStatusRequest,
    TicketCreate,
    TicketUpdate,
    TransitionRequest,
)
from forgeops.common.errors import NotFoundError
from forgeops.common.timeutils import day_end, day_start
from forgeops.core import incidents, rca
from forgeops.core.incidents import ALLOWED_TRANSITIONS, IncidentInfo, TicketFilters
from forgeops.db.enums import DetectionMethod, Priority, Severity, TicketCategory, TicketStatus, TicketType
from forgeops.db.models import SlaPolicy, User
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/incidents", tags=["Incidents & RCA"])
READ = require(Permission.INCIDENTS_READ)
WRITE = require(Permission.INCIDENTS_WRITE)


def _detail(session: Session, principal: Principal, number: str) -> dict[str, Any]:
    ticket = incidents.get_ticket(session, number, principal)
    names = incidents.lookup_names(session)
    out = ser.ticket(ticket, names, detail=True, principal=principal)
    out["allowed_transitions"] = sorted(s.value for s in ALLOWED_TRANSITIONS[TicketStatus(ticket.status)])
    _, report = rca.get_rca(session, principal, number) if principal.can(Permission.RCA_READ) else (None, None)
    out["rca"] = ser.rca(report) if report else None
    return out


@router.get("", summary="List tickets with filters")
def list_tickets(
    status: list[TicketStatus] | None = Query(None),
    severity: list[Severity] | None = Query(None),
    priority: list[Priority] | None = Query(None),
    category: list[TicketCategory] | None = Query(None),
    ticket_type: list[TicketType] | None = Query(None),
    partner_code: str | None = None,
    facility_code: str | None = None,
    assignee: str | None = None,
    created_from: date | None = None,
    created_to: date | None = None,
    text: str | None = Query(None, max_length=200),
    open_only: bool = False,
    limit: int = Query(100, le=500),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    filters = TicketFilters(
        status=status,
        severity=severity,
        priority=priority,
        category=category,
        ticket_type=ticket_type,
        partner_code=partner_code,
        facility_code=facility_code,
        assignee=assignee,
        created_from=day_start(created_from) if created_from else None,
        created_to=day_end(created_to) if created_to else None,
        text=text,
        open_only=open_only,
    )
    items, total = incidents.list_tickets(session, principal, filters, limit=limit, offset=offset)
    names = incidents.lookup_names(session)
    return {"total": total, "items": [ser.ticket(t, names) for t in items]}


@router.post("", status_code=201, summary="Create a ticket (partners may only raise partner queries)")
def create_ticket(
    body: TicketCreate, principal: Principal = Depends(READ), session: Session = Depends(get_db)
) -> dict[str, Any]:
    info = None
    if body.incident:
        info = IncidentInfo(
            impact_summary=body.incident.impact_summary,
            business_impact=body.incident.business_impact,
            affected_records=body.incident.affected_records,
            affected_units=body.incident.affected_units,
            impact_started_at=body.incident.impact_started_at,
            detection_method=DetectionMethod.USER_REPORT,
        )
    ticket = incidents.create_ticket(
        session,
        principal,
        title=body.title,
        description=body.description,
        ticket_type=body.ticket_type,
        category=body.category,
        severity=body.severity,
        priority=body.priority,
        source=body.source,
        partner_code=body.partner_code,
        facility_code=body.facility_code,
        line_code=body.line_code,
        reporter_name=body.reporter_name,
        assignee_username=body.assignee_username,
        incident=info,
    )
    session.commit()
    return _detail(session, principal, ticket.ticket_number)


@router.get("/metrics", summary="MTTR, first response, SLA compliance and recurrence")
def metrics(
    start: date | None = None,
    end: date | None = None,
    principal: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    from forgeops.core.dashboard import default_period

    d_start, d_end = default_period(session)
    start, end = start or (d_end - timedelta(days=29)), end or d_end
    return incidents.support_metrics(session, principal, day_start(start), day_end(end))


@router.get("/sla-at-risk", summary="Open tickets breaching or at risk of breaching SLA")
def sla_at_risk(principal: Principal = Depends(READ), session: Session = Depends(get_db)) -> list[dict[str, Any]]:
    names = incidents.lookup_names(session)
    return [ser.ticket(t, names) for t, _ in incidents.tickets_breaching_sla(session, principal)]


@router.get("/sla-policies", summary="Configured SLA targets per severity")
def sla_policies(_: Principal = Depends(READ), session: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [
        {
            "severity": p.severity.value,
            "name": p.name,
            "description": p.description,
            "response_minutes": p.response_minutes,
            "resolution_minutes": p.resolution_minutes,
            "escalation_after_minutes": p.escalation_after_minutes,
            "updated_at": p.updated_at,
            "updated_by": p.updated_by,
        }
        for p in session.scalars(select(SlaPolicy).order_by(SlaPolicy.severity))
    ]


@router.get("/assignees", summary="Users who can own tickets")
def assignees(_: Principal = Depends(READ), session: Session = Depends(get_db)) -> list[dict[str, str]]:
    users = session.scalars(
        select(User)
        .where(
            User.is_active.is_(True), User.is_service_account.is_(False), User.role.in_(["ADMIN", "TECHNICAL_ANALYST"])
        )
        .order_by(User.username)
    )
    return [{"username": u.username, "full_name": u.full_name, "role": u.role.value} for u in users]


@router.get("/{ticket_number}", summary="Ticket with full history, evidence, SLA and RCA")
def get_ticket(
    ticket_number: str, principal: Principal = Depends(READ), session: Session = Depends(get_db)
) -> dict[str, Any]:
    return _detail(session, principal, ticket_number)


@router.patch("/{ticket_number}", summary="Update ticket fields")
def update_ticket(
    ticket_number: str, body: TicketUpdate, principal: Principal = Depends(WRITE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    incidents.update_fields(session, principal, ticket_number, **body.model_dump(exclude_none=True))
    session.commit()
    return _detail(session, principal, ticket_number)


@router.post("/{ticket_number}/transition", summary="Change the ticket status (validated state machine)")
def transition(
    ticket_number: str,
    body: TransitionRequest,
    principal: Principal = Depends(WRITE),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    incidents.transition(
        session,
        principal,
        ticket_number,
        body.to_status,
        note=body.note,
        resolution_code=body.resolution_code,
        resolution_notes=body.resolution_notes,
    )
    session.commit()
    return _detail(session, principal, ticket_number)


@router.post("/{ticket_number}/assign", summary="Assign the ticket to an analyst")
def assign(
    ticket_number: str, body: AssignRequest, principal: Principal = Depends(WRITE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    incidents.assign(session, principal, ticket_number, body.assignee_username, body.note)
    session.commit()
    return _detail(session, principal, ticket_number)


@router.post("/{ticket_number}/notes", summary="Add a note to the ticket history")
def add_note(
    ticket_number: str, body: NoteRequest, principal: Principal = Depends(WRITE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    incidents.add_note(session, principal, ticket_number, body.note, is_internal=body.is_internal)
    session.commit()
    return _detail(session, principal, ticket_number)


@router.post("/{ticket_number}/evidence", summary="Attach evidence to the ticket")
def add_evidence(
    ticket_number: str, body: EvidenceRequest, principal: Principal = Depends(WRITE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    incidents.add_evidence(
        session,
        principal,
        ticket_number,
        evidence_type=body.evidence_type,
        reference=body.reference,
        title=body.title,
        description=body.description,
    )
    session.commit()
    return _detail(session, principal, ticket_number)


@router.post("/{ticket_number}/escalate", summary="Escalate the ticket (reason required, maximum level 3)")
def escalate(
    ticket_number: str, body: EscalateRequest, principal: Principal = Depends(WRITE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    incidents.escalate(session, principal, ticket_number, body.reason)
    session.commit()
    return _detail(session, principal, ticket_number)


# ----------------------------------------------------------------------------- RCA
@router.get("/{ticket_number}/rca", summary="Root cause analysis document")
def get_rca(
    ticket_number: str, principal: Principal = Depends(require(Permission.RCA_READ)), session: Session = Depends(get_db)
) -> dict[str, Any]:
    ticket, report = rca.get_rca(session, principal, ticket_number)
    if report is None:
        return {
            "ticket_number": ticket.ticket_number,
            "rca": None,
            "template": rca.RcaDocument().model_dump(mode="json"),
        }
    return {
        "ticket_number": ticket.ticket_number,
        "rca": ser.rca(report),
        "approval_problems": rca.approval_problems(rca.to_document(report)),
    }


@router.put("/{ticket_number}/rca", summary="Create or update the RCA draft")
def save_rca(
    ticket_number: str,
    body: rca.RcaDocument,
    principal: Principal = Depends(require(Permission.RCA_WRITE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    report = rca.save_rca(session, principal, ticket_number, body)
    session.commit()
    return {
        "ticket_number": ticket_number,
        "rca": ser.rca(report),
        "approval_problems": rca.approval_problems(rca.to_document(report)),
    }


@router.post("/{ticket_number}/rca/status", summary="Move RCA DRAFT -> IN_REVIEW -> APPROVED")
def rca_status(
    ticket_number: str,
    body: RcaStatusRequest,
    principal: Principal = Depends(require(Permission.RCA_READ)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    report = rca.change_rca_status(session, principal, ticket_number, body.status, body.note)
    session.commit()
    return {"ticket_number": ticket_number, "rca": ser.rca(report)}


@router.get(
    "/{ticket_number}/rca/report.md", response_class=PlainTextResponse, summary="RCA rendered as a Markdown report"
)
def rca_markdown(
    ticket_number: str, principal: Principal = Depends(require(Permission.RCA_READ)), session: Session = Depends(get_db)
) -> str:
    ticket, report = rca.get_rca(session, principal, ticket_number)
    if report is None:
        raise NotFoundError("No RCA exists for this ticket yet")
    return rca.render_markdown(ticket, report, incidents.lookup_names(session))
