"""Incident & support-request lifecycle service.

State machine (enforced here, documented in docs/03_Module_ForgeOps_Core.md):

    NEW -> ASSIGNED | INVESTIGATING | ESCALATED | RESOLVED
    ASSIGNED -> INVESTIGATING | WAITING_FOR_PARTNER | ESCALATED | RESOLVED
    INVESTIGATING -> WAITING_FOR_PARTNER | ESCALATED | RESOLVED
    WAITING_FOR_PARTNER -> INVESTIGATING | ESCALATED | RESOLVED
    ESCALATED -> INVESTIGATING | WAITING_FOR_PARTNER | RESOLVED
    RESOLVED -> CLOSED | INVESTIGATING (re-open)
    CLOSED -> (terminal)

Closing is a human decision: automated principals (ResolveIQ, MCP, system jobs)
can never resolve or close a ticket.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from forgeops.audit.service import record_audit
from forgeops.common.errors import (
    InvalidTransitionError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
)
from forgeops.common.numbering import next_ticket_number
from forgeops.common.timeutils import utcnow
from forgeops.core import sla
from forgeops.db.enums import (
    OPEN_TICKET_STATUSES,
    ActivityType,
    AuditSource,
    DetectionMethod,
    EvidenceType,
    Priority,
    ResolutionCode,
    Role,
    Severity,
    TicketCategory,
    TicketSource,
    TicketStatus,
    TicketType,
)
from forgeops.db.models import (
    Facility,
    IncidentDetail,
    ManufacturingPartner,
    ProductionLine,
    SlaPolicy,
    SupportTicket,
    TicketActivity,
    TicketEvidence,
    User,
)
from forgeops.security.rbac import Permission, Principal

S = TicketStatus
ALLOWED_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    S.NEW: frozenset({S.ASSIGNED, S.INVESTIGATING, S.ESCALATED, S.RESOLVED}),
    S.ASSIGNED: frozenset({S.INVESTIGATING, S.WAITING_FOR_PARTNER, S.ESCALATED, S.RESOLVED}),
    S.INVESTIGATING: frozenset({S.WAITING_FOR_PARTNER, S.ESCALATED, S.RESOLVED}),
    S.WAITING_FOR_PARTNER: frozenset({S.INVESTIGATING, S.ESCALATED, S.RESOLVED}),
    S.ESCALATED: frozenset({S.INVESTIGATING, S.WAITING_FOR_PARTNER, S.RESOLVED}),
    S.RESOLVED: frozenset({S.CLOSED, S.INVESTIGATING}),
    S.CLOSED: frozenset(),
}
AUTOMATED_SOURCES = {AuditSource.RESOLVEIQ, AuditSource.MCP, AuditSource.SYSTEM}
MAX_ESCALATION_LEVEL = 3


def can_transition(current: TicketStatus, target: TicketStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


# ----------------------------------------------------------------------------- helpers
def _policy(session: Session, severity: Severity) -> SlaPolicy:
    policy = session.scalar(select(SlaPolicy).where(SlaPolicy.severity == severity))
    if policy is None:
        raise NotFoundError(f"No SLA policy configured for {severity.value}")
    return policy


def _activity(
    session: Session,
    ticket: SupportTicket,
    actor: Principal,
    activity_type: ActivityType,
    *,
    from_value: str | None = None,
    to_value: str | None = None,
    note: str | None = None,
    is_internal: bool = True,
    details: dict[str, Any] | None = None,
) -> TicketActivity:
    act = TicketActivity(
        ticket_id=ticket.id,
        activity_type=activity_type,
        from_value=from_value,
        to_value=to_value,
        note=note,
        is_internal=is_internal,
        actor_user_id=actor.user_id,
        actor_name=actor.full_name,
        created_at=utcnow(),
        details=details or {},
    )
    session.add(act)
    return act


def _mark_first_response(ticket: SupportTicket, actor: Principal) -> None:
    if ticket.first_response_at is None and actor.source not in AUTOMATED_SOURCES:
        ticket.first_response_at = utcnow()


def _require_human(actor: Principal, action: str) -> None:
    if actor.source in AUTOMATED_SOURCES:
        raise PermissionDeniedError(f"{action} requires a human operator; automated agents cannot perform it")


def _scope(stmt: Select, principal: Principal) -> Select:
    if principal.partner_scope is not None:
        stmt = stmt.where(SupportTicket.partner_id == principal.partner_scope)
    return stmt


def get_ticket(
    session: Session, ticket_number: str, principal: Principal, *, for_update: bool = False
) -> SupportTicket:
    stmt = select(SupportTicket).where(SupportTicket.ticket_number == ticket_number.strip().upper())
    stmt = stmt.options(
        selectinload(SupportTicket.activities),
        selectinload(SupportTicket.evidence),
        selectinload(SupportTicket.incident),
        selectinload(SupportTicket.sla_policy),
    )
    if for_update:
        stmt = stmt.with_for_update(of=SupportTicket)
    ticket = session.scalar(_scope(stmt, principal))
    if ticket is None:
        raise NotFoundError(f"Ticket {ticket_number} not found")
    return ticket


def resolve_user(session: Session, username: str) -> User:
    user = session.scalar(select(User).where(User.username == username.strip().lower()))
    if user is None or not user.is_active:
        raise ValidationFailedError(f"Unknown or inactive user '{username}'")
    if user.role not in (Role.ADMIN, Role.TECHNICAL_ANALYST):
        raise ValidationFailedError(f"User '{username}' cannot own tickets (role {user.role.value})")
    return user


# ----------------------------------------------------------------------------- create / update
@dataclass
class IncidentInfo:
    impact_summary: str
    business_impact: str | None = None
    affected_records: int | None = None
    affected_units: int | None = None
    impact_started_at: datetime | None = None
    impact_ended_at: datetime | None = None
    detection_method: DetectionMethod = DetectionMethod.USER_REPORT
    affected_systems: list[str] | None = None


def create_ticket(
    session: Session,
    actor: Principal,
    *,
    title: str,
    description: str,
    ticket_type: TicketType = TicketType.INCIDENT,
    category: TicketCategory = TicketCategory.OTHER,
    severity: Severity = Severity.SEV3,
    priority: Priority | None = None,
    source: TicketSource = TicketSource.MANUAL,
    partner_code: str | None = None,
    facility_code: str | None = None,
    line_code: str | None = None,
    reporter_name: str | None = None,
    assignee_username: str | None = None,
    recurrence_key: str | None = None,
    incident: IncidentInfo | None = None,
) -> SupportTicket:
    if len(title.strip()) < 5:
        raise ValidationFailedError("Title must be at least 5 characters")
    if actor.role == Role.PARTNER_VIEWER:
        # Partner portal users may raise queries about their own data, nothing else.
        if ticket_type != TicketType.PARTNER_QUERY:
            raise PermissionDeniedError("Partner users can only raise partner queries")
        assignee_username = None
        source = TicketSource.PARTNER_PORTAL
    else:
        actor.require(Permission.INCIDENTS_WRITE)
    now = utcnow()
    partner_id = facility_id = line_id = None
    if partner_code:
        partner = session.scalar(select(ManufacturingPartner).where(ManufacturingPartner.partner_code == partner_code))
        if partner is None:
            raise ValidationFailedError(f"Unknown partner '{partner_code}'")
        partner_id = partner.id
    if facility_code:
        facility = session.scalar(select(Facility).where(Facility.facility_code == facility_code))
        if facility is None:
            raise ValidationFailedError(f"Unknown facility '{facility_code}'")
        if partner_id is not None and facility.partner_id != partner_id:
            raise ValidationFailedError(f"Facility {facility_code} does not belong to partner {partner_code}")
        facility_id, partner_id = facility.id, facility.partner_id
    if line_code:
        line = session.scalar(select(ProductionLine).where(ProductionLine.line_code == line_code))
        if line is None:
            raise ValidationFailedError(f"Unknown production line '{line_code}'")
        line_id = line.id
    if actor.partner_scope is not None and partner_id is None:
        partner_id = actor.partner_scope
    if actor.partner_scope is not None and partner_id != actor.partner_scope:
        raise PermissionDeniedError("Partner users can only raise tickets for their own partner")

    policy = _policy(session, severity)
    response_due, resolution_due = sla.due_dates(
        now, sla.SlaTargets(policy.response_minutes, policy.resolution_minutes, policy.escalation_after_minutes)
    )
    assignee = resolve_user(session, assignee_username) if assignee_username else None
    ticket = SupportTicket(
        ticket_number=next_ticket_number(session, ticket_type),
        ticket_type=ticket_type,
        title=title.strip(),
        description=description.strip(),
        category=category,
        severity=severity,
        priority=priority or sla.SEVERITY_TO_PRIORITY[severity],
        status=TicketStatus.ASSIGNED if assignee else TicketStatus.NEW,
        source=source,
        partner_id=partner_id,
        facility_id=facility_id,
        production_line_id=line_id,
        reporter_name=reporter_name or actor.full_name,
        reporter_user_id=actor.user_id,
        assignee_user_id=assignee.id if assignee else None,
        sla_policy_id=policy.id,
        response_due_at=response_due,
        resolution_due_at=resolution_due,
        recurrence_key=recurrence_key,
        created_by=actor.username,
        created_at=now,
        updated_at=now,
    )
    session.add(ticket)
    session.flush()
    if ticket_type == TicketType.INCIDENT:
        info = incident or IncidentInfo(impact_summary=description[:500])
        session.add(
            IncidentDetail(
                ticket_id=ticket.id,
                impact_summary=info.impact_summary,
                business_impact=info.business_impact,
                affected_records=info.affected_records,
                affected_units=info.affected_units,
                impact_started_at=info.impact_started_at,
                impact_ended_at=info.impact_ended_at,
                detection_method=info.detection_method,
                affected_systems=info.affected_systems or [],
            )
        )
    _activity(
        session,
        ticket,
        actor,
        ActivityType.CREATED,
        to_value=ticket.status.value,
        note=f"Ticket created via {source.value}",
        is_internal=False,
    )
    if assignee:
        _activity(
            session,
            ticket,
            actor,
            ActivityType.ASSIGNMENT,
            to_value=assignee.username,
            note=f"Assigned to {assignee.full_name}",
        )
        _mark_first_response(ticket, actor)
    record_audit(
        session,
        actor=actor,
        action="ticket.create",
        entity_type="ticket",
        entity_id=ticket.ticket_number,
        details={"severity": severity.value, "category": category.value, "source": source.value},
    )
    return ticket


def update_fields(session: Session, actor: Principal, ticket_number: str, **fields: Any) -> SupportTicket:
    actor.require(Permission.INCIDENTS_WRITE)
    ticket = get_ticket(session, ticket_number, actor, for_update=True)
    if ticket.status == TicketStatus.CLOSED:
        raise InvalidTransitionError("Closed tickets cannot be modified")
    allowed = {"title", "description", "category", "severity", "priority", "owner_team"}
    changes: dict[str, list[str]] = {}
    for key, value in fields.items():
        if key not in allowed or value is None:
            continue
        old = getattr(ticket, key)
        if old != value:
            changes[key] = [str(getattr(old, "value", old)), str(getattr(value, "value", value))]
            setattr(ticket, key, value)
    if "severity" in changes:
        policy = _policy(session, ticket.severity)
        ticket.sla_policy_id = policy.id
        ticket.response_due_at, ticket.resolution_due_at = sla.due_dates(
            ticket.created_at,
            sla.SlaTargets(policy.response_minutes, policy.resolution_minutes, policy.escalation_after_minutes),
        )
    if changes:
        ticket.updated_at = utcnow()
        _activity(
            session,
            ticket,
            actor,
            ActivityType.FIELD_UPDATE,
            note="; ".join(f"{k}: {v[0]} -> {v[1]}" for k, v in changes.items()),
            details={"changes": changes},
        )
        record_audit(
            session,
            actor=actor,
            action="ticket.update",
            entity_type="ticket",
            entity_id=ticket.ticket_number,
            details={"changes": changes},
        )
    return ticket


def assign(
    session: Session, actor: Principal, ticket_number: str, assignee_username: str, note: str | None = None
) -> SupportTicket:
    actor.require(Permission.INCIDENTS_WRITE)
    ticket = get_ticket(session, ticket_number, actor, for_update=True)
    if ticket.status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        raise InvalidTransitionError(f"Cannot reassign a {ticket.status.value} ticket")
    user = resolve_user(session, assignee_username)
    previous = session.get(User, ticket.assignee_user_id) if ticket.assignee_user_id else None
    ticket.assignee_user_id = user.id
    if ticket.status == TicketStatus.NEW:
        _activity(
            session,
            ticket,
            actor,
            ActivityType.STATUS_CHANGE,
            from_value=S.NEW.value,
            to_value=S.ASSIGNED.value,
            is_internal=False,
        )
        ticket.status = TicketStatus.ASSIGNED
    ticket.updated_at = utcnow()
    _mark_first_response(ticket, actor)
    _activity(
        session,
        ticket,
        actor,
        ActivityType.ASSIGNMENT,
        from_value=previous.username if previous else None,
        to_value=user.username,
        note=note or f"Assigned to {user.full_name}",
    )
    record_audit(
        session,
        actor=actor,
        action="ticket.assign",
        entity_type="ticket",
        entity_id=ticket.ticket_number,
        details={"assignee": user.username, "previous": previous.username if previous else None},
    )
    return ticket


def transition(
    session: Session,
    actor: Principal,
    ticket_number: str,
    to_status: TicketStatus,
    *,
    note: str | None = None,
    resolution_code: ResolutionCode | None = None,
    resolution_notes: str | None = None,
) -> SupportTicket:
    actor.require(Permission.INCIDENTS_WRITE)
    ticket = get_ticket(session, ticket_number, actor, for_update=True)
    current = TicketStatus(ticket.status)
    # Raising the level of an already escalated ticket (1 -> 2 -> 3) keeps the status ESCALATED.
    re_escalation = current == TicketStatus.ESCALATED and to_status == TicketStatus.ESCALATED
    if not re_escalation and not can_transition(current, to_status):
        allowed = ", ".join(sorted(s.value for s in ALLOWED_TRANSITIONS[current])) or "none (terminal)"
        raise InvalidTransitionError(
            f"Cannot move {ticket.ticket_number} from {current.value} to {to_status.value}. Allowed: {allowed}"
        )
    now = utcnow()
    if to_status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
        _require_human(actor, f"Moving a ticket to {to_status.value}")
    if to_status == TicketStatus.RESOLVED:
        if resolution_code is None or not (resolution_notes or "").strip():
            raise ValidationFailedError("Resolving requires a resolution code and resolution notes")
        ticket.resolution_code = resolution_code
        ticket.resolution_notes = resolution_notes.strip()
        ticket.resolved_at = now
    if to_status == TicketStatus.CLOSED:
        ticket.closed_at = now
    if current == TicketStatus.RESOLVED and to_status == TicketStatus.INVESTIGATING:
        ticket.resolved_at = None
        note = (note or "") + " [re-opened]"
    if to_status == TicketStatus.ESCALATED:
        if not (note or "").strip():
            raise ValidationFailedError("Escalation requires a reason")
        if ticket.escalation_level >= MAX_ESCALATION_LEVEL:
            raise InvalidTransitionError("Ticket is already at the highest escalation level")
        ticket.escalation_level += 1
        ticket.escalated_at = now
        _activity(
            session,
            ticket,
            actor,
            ActivityType.ESCALATION,
            from_value=str(ticket.escalation_level - 1),
            to_value=str(ticket.escalation_level),
            note=note,
        )
    if to_status in (TicketStatus.INVESTIGATING, TicketStatus.ASSIGNED) and ticket.assignee_user_id is None:
        if actor.user_id is not None and actor.role in (Role.ADMIN, Role.TECHNICAL_ANALYST):
            ticket.assignee_user_id = actor.user_id
            _activity(
                session,
                ticket,
                actor,
                ActivityType.ASSIGNMENT,
                to_value=actor.username,
                note="Self-assigned when starting the investigation",
            )
    # SLA pause bookkeeping
    if to_status == TicketStatus.WAITING_FOR_PARTNER:
        ticket.sla_paused_since = now
    elif current == TicketStatus.WAITING_FOR_PARTNER and ticket.sla_paused_since is not None:
        ticket.sla_paused_minutes += int((now - ticket.sla_paused_since).total_seconds() // 60)
        ticket.sla_paused_since = None

    ticket.status = to_status
    ticket.updated_at = now
    _mark_first_response(ticket, actor)
    if not re_escalation:  # a re-escalation is recorded by its ESCALATION activity only
        _activity(
            session,
            ticket,
            actor,
            ActivityType.STATUS_CHANGE,
            from_value=current.value,
            to_value=to_status.value,
            note=note,
            is_internal=False,
        )
    if to_status == TicketStatus.RESOLVED:
        _activity(
            session,
            ticket,
            actor,
            ActivityType.RESOLUTION,
            to_value=resolution_code.value,
            note=resolution_notes,
            is_internal=False,
        )
    record_audit(
        session,
        actor=actor,
        action="ticket.transition",
        entity_type="ticket",
        entity_id=ticket.ticket_number,
        details={
            "from": current.value,
            "to": to_status.value,
            "resolution_code": resolution_code.value if resolution_code else None,
        },
    )
    return ticket


def escalate(session: Session, actor: Principal, ticket_number: str, reason: str) -> SupportTicket:
    return transition(session, actor, ticket_number, TicketStatus.ESCALATED, note=reason)


def add_note(
    session: Session,
    actor: Principal,
    ticket_number: str,
    note: str,
    *,
    is_internal: bool = True,
    details: dict[str, Any] | None = None,
) -> TicketActivity:
    actor.require(Permission.INCIDENTS_WRITE)
    if not note.strip():
        raise ValidationFailedError("Note text is required")
    ticket = get_ticket(session, ticket_number, actor)
    if ticket.status == TicketStatus.CLOSED:
        raise InvalidTransitionError("Closed tickets cannot be modified")
    _mark_first_response(ticket, actor)
    ticket.updated_at = utcnow()
    act = _activity(
        session, ticket, actor, ActivityType.NOTE, note=note.strip(), is_internal=is_internal, details=details
    )
    record_audit(
        session,
        actor=actor,
        action="ticket.note",
        entity_type="ticket",
        entity_id=ticket.ticket_number,
        details={"internal": is_internal, "length": len(note)},
    )
    return act


def add_evidence(
    session: Session,
    actor: Principal,
    ticket_number: str,
    *,
    evidence_type: EvidenceType,
    reference: str,
    title: str,
    description: str | None = None,
) -> TicketEvidence:
    actor.require(Permission.INCIDENTS_WRITE)
    ticket = get_ticket(session, ticket_number, actor)
    if ticket.status == TicketStatus.CLOSED:
        raise InvalidTransitionError("Closed tickets cannot be modified")
    if evidence_type == EvidenceType.URL and not reference.lower().startswith(("https://", "http://")):
        raise ValidationFailedError("URL evidence must start with http:// or https://")
    existing = session.scalar(
        select(TicketEvidence).where(
            TicketEvidence.ticket_id == ticket.id,
            TicketEvidence.evidence_type == evidence_type,
            TicketEvidence.reference == reference,
        )
    )
    if existing:
        return existing
    ev = TicketEvidence(
        ticket_id=ticket.id,
        evidence_type=evidence_type,
        reference=reference.strip(),
        title=title.strip(),
        description=description,
        added_by=actor.username,
        added_at=utcnow(),
    )
    session.add(ev)
    _activity(
        session, ticket, actor, ActivityType.EVIDENCE_ADDED, to_value=evidence_type.value, note=f"{title} ({reference})"
    )
    record_audit(
        session,
        actor=actor,
        action="ticket.evidence",
        entity_type="ticket",
        entity_id=ticket.ticket_number,
        details={"type": evidence_type.value, "reference": reference},
    )
    return ev


# ----------------------------------------------------------------------------- read models
@dataclass
class TicketFilters:
    status: list[TicketStatus] | None = None
    severity: list[Severity] | None = None
    priority: list[Priority] | None = None
    category: list[TicketCategory] | None = None
    ticket_type: list[TicketType] | None = None
    partner_code: str | None = None
    facility_code: str | None = None
    assignee: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    text: str | None = None
    open_only: bool = False


def list_tickets(
    session: Session, principal: Principal, filters: TicketFilters, *, limit: int = 100, offset: int = 0
) -> tuple[list[SupportTicket], int]:
    stmt = _scope(select(SupportTicket), principal)
    conds = []
    if filters.status:
        conds.append(SupportTicket.status.in_(filters.status))
    if filters.open_only:
        conds.append(SupportTicket.status.in_(OPEN_TICKET_STATUSES))
    if filters.severity:
        conds.append(SupportTicket.severity.in_(filters.severity))
    if filters.priority:
        conds.append(SupportTicket.priority.in_(filters.priority))
    if filters.category:
        conds.append(SupportTicket.category.in_(filters.category))
    if filters.ticket_type:
        conds.append(SupportTicket.ticket_type.in_(filters.ticket_type))
    if filters.partner_code:
        conds.append(
            SupportTicket.partner_id
            == select(ManufacturingPartner.id)
            .where(ManufacturingPartner.partner_code == filters.partner_code)
            .scalar_subquery()
        )
    if filters.facility_code:
        conds.append(
            SupportTicket.facility_id
            == select(Facility.id).where(Facility.facility_code == filters.facility_code).scalar_subquery()
        )
    if filters.assignee:
        if filters.assignee == "unassigned":
            conds.append(SupportTicket.assignee_user_id.is_(None))
        else:
            conds.append(
                SupportTicket.assignee_user_id
                == select(User.id).where(User.username == filters.assignee).scalar_subquery()
            )
    if filters.created_from:
        conds.append(SupportTicket.created_at >= filters.created_from)
    if filters.created_to:
        conds.append(SupportTicket.created_at < filters.created_to)
    if filters.text:
        q = filters.text.strip()
        conds.append(
            or_(
                SupportTicket.search_vector.op("@@")(func.websearch_to_tsquery("english", q)),
                SupportTicket.ticket_number.ilike(f"%{q}%"),
            )
        )
    if conds:
        stmt = stmt.where(and_(*conds))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    stmt = stmt.order_by(SupportTicket.created_at.desc()).limit(min(limit, 500)).offset(offset)
    return list(session.scalars(stmt)), int(total)


def evaluate_ticket_sla(ticket: SupportTicket, now: datetime | None = None) -> sla.SlaEvaluation:
    return sla.evaluate(
        created_at=ticket.created_at,
        response_due_at=ticket.response_due_at,
        resolution_due_at=ticket.resolution_due_at,
        first_response_at=ticket.first_response_at,
        resolved_at=ticket.resolved_at,
        paused_minutes=ticket.sla_paused_minutes,
        paused_since=ticket.sla_paused_since,
        escalation_after_minutes=ticket.sla_policy.escalation_after_minutes if ticket.sla_policy else 10**6,
        now=now or utcnow(),
    )


def lookup_names(session: Session) -> dict[str, dict[int, str]]:
    """id -> display maps used by the API to render tickets.

    Only non-sensitive user columns are selected, so this also works on the read-only role."""
    users = session.execute(select(User.id, User.username, User.full_name)).all()
    return {
        "users": {uid: username for uid, username, _ in users},
        "user_names": {uid: full_name for uid, _, full_name in users},
        "partners": {p.id: p.partner_code for p in session.scalars(select(ManufacturingPartner))},
        "facilities": {f.id: f.facility_code for f in session.scalars(select(Facility))},
        "lines": {line.id: line.line_code for line in session.scalars(select(ProductionLine))},
    }


def support_metrics(session: Session, principal: Principal, start: datetime, end: datetime) -> dict[str, Any]:
    """MTTR, first-response time, SLA compliance and recurrence for tickets created in [start, end)."""
    stmt = _scope(select(SupportTicket).options(selectinload(SupportTicket.sla_policy)), principal).where(
        SupportTicket.created_at >= start, SupportTicket.created_at < end
    )
    tickets = list(session.scalars(stmt))
    now = utcnow()
    resolved = [t for t in tickets if t.resolved_at is not None]
    responded = [t for t in tickets if t.first_response_at is not None]
    evaluations = [evaluate_ticket_sla(t, now) for t in tickets]
    finished = [e for e, t in zip(evaluations, tickets, strict=True) if t.resolved_at is not None]
    mttr = (sum(e.resolution_minutes or 0 for e in finished) / len(finished)) if finished else None
    frt = (
        sum((t.first_response_at - t.created_at).total_seconds() / 60 for t in responded) / len(responded)
        if responded
        else None
    )
    met = sum(1 for e in finished if e.resolution_state == "MET")
    response_met = sum(1 for t in responded if t.first_response_at <= t.response_due_at)
    open_breached = sum(
        1
        for e, t in zip(evaluations, tickets, strict=True)
        if t.resolved_at is None and e.resolution_state == "BREACHED"
    )
    recurrence: dict[str, int] = {}
    for t in tickets:
        if t.recurrence_key:
            recurrence[t.recurrence_key] = recurrence.get(t.recurrence_key, 0) + 1
    return {
        "window_start": start,
        "window_end": end,
        "tickets_created": len(tickets),
        "tickets_resolved": len(resolved),
        "open_tickets": sum(1 for t in tickets if t.status in OPEN_TICKET_STATUSES),
        "mttr_minutes": mttr,
        "first_response_minutes": frt,
        "resolution_sla_compliance_pct": round(100 * met / len(finished), 1) if finished else None,
        "response_sla_compliance_pct": round(100 * response_met / len(responded), 1) if responded else None,
        "open_breached": open_breached,
        "recurring_incidents": sorted(
            ({"recurrence_key": k, "count": v} for k, v in recurrence.items() if v > 1), key=lambda r: -r["count"]
        ),
        "by_severity": _count_by(tickets, "severity"),
        "by_status": _count_by(tickets, "status"),
        "by_category": _count_by(tickets, "category"),
    }


def _count_by(tickets: list[SupportTicket], attr: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in tickets:
        key = getattr(t, attr).value
        counts[key] = counts.get(key, 0) + 1
    return counts


def open_ticket_for_recurrence(session: Session, recurrence_key: str) -> SupportTicket | None:
    return session.scalar(
        select(SupportTicket)
        .where(SupportTicket.recurrence_key == recurrence_key, SupportTicket.status.in_(OPEN_TICKET_STATUSES))
        .order_by(SupportTicket.created_at.desc())
        .limit(1)
    )


def tickets_breaching_sla(session: Session, principal: Principal) -> list[tuple[SupportTicket, sla.SlaEvaluation]]:
    stmt = _scope(select(SupportTicket).options(selectinload(SupportTicket.sla_policy)), principal).where(
        SupportTicket.status.in_(OPEN_TICKET_STATUSES)
    )
    now = utcnow()
    out = []
    for t in session.scalars(stmt):
        ev = evaluate_ticket_sla(t, now)
        if ev.breached or ev.resolution_state == "AT_RISK":
            out.append((t, ev))
    return out


def stale_window(days: int = 30) -> tuple[datetime, datetime]:
    end = utcnow()
    return end - timedelta(days=days), end
