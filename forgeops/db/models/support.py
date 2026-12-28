"""Support tickets / incidents, SLA policies, activity history, evidence and RCA."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from forgeops.db.base import Base, TimestampMixin, enum_column
from forgeops.db.enums import (
    ActivityType,
    AuthoredBy,
    DetectionMethod,
    EvidenceType,
    Priority,
    RcaStatus,
    ResolutionCode,
    RootCauseCategory,
    RootCauseStatus,
    Severity,
    TicketCategory,
    TicketSource,
    TicketStatus,
    TicketType,
)


class SlaPolicy(Base):
    """Configurable SLA targets per severity (editable by administrators)."""

    __tablename__ = "sla_policies"
    __table_args__ = (
        CheckConstraint("response_minutes > 0", name="sla_response_positive"),
        CheckConstraint("resolution_minutes > response_minutes", name="sla_resolution_after_response"),
        CheckConstraint("escalation_after_minutes > 0", name="sla_escalation_positive"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    severity: Mapped[Severity] = mapped_column(enum_column(Severity, "sla_severity", length=6), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text)
    response_minutes: Mapped[int] = mapped_column(Integer)
    resolution_minutes: Mapped[int] = mapped_column(Integer)
    escalation_after_minutes: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[str] = mapped_column(String(80), server_default=text("'system'"))


class SupportTicket(TimestampMixin, Base):
    """Support request / incident lifecycle record (supertype)."""

    __tablename__ = "support_tickets"
    __table_args__ = (
        Index("ix_support_tickets_status", "status"),
        Index("ix_support_tickets_partner_status", "partner_id", "status"),
        Index("ix_support_tickets_assignee_status", "assignee_user_id", "status"),
        Index("ix_support_tickets_created_at", "created_at"),
        Index("ix_support_tickets_search", "search_vector", postgresql_using="gin"),
        CheckConstraint("escalation_level BETWEEN 0 AND 3", name="ticket_escalation_level_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_number: Mapped[str] = mapped_column(String(20), unique=True)
    ticket_type: Mapped[TicketType] = mapped_column(enum_column(TicketType, "ticket_type"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[TicketCategory] = mapped_column(enum_column(TicketCategory, "ticket_category"))
    severity: Mapped[Severity] = mapped_column(enum_column(Severity, "ticket_severity", length=6))
    priority: Mapped[Priority] = mapped_column(enum_column(Priority, "ticket_priority", length=4))
    status: Mapped[TicketStatus] = mapped_column(enum_column(TicketStatus, "ticket_status"))
    source: Mapped[TicketSource] = mapped_column(enum_column(TicketSource, "ticket_source"))
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"), index=True)
    production_line_id: Mapped[int | None] = mapped_column(ForeignKey("production_lines.id", ondelete="RESTRICT"))
    reporter_name: Mapped[str] = mapped_column(String(120))
    reporter_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    assignee_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    owner_team: Mapped[str] = mapped_column(String(80), server_default=text("'Manufacturing Data Operations'"))
    sla_policy_id: Mapped[int] = mapped_column(ForeignKey("sla_policies.id", ondelete="RESTRICT"))
    response_due_at: Mapped[datetime]
    resolution_due_at: Mapped[datetime]
    first_response_at: Mapped[datetime | None]
    resolved_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    # SLA clock pauses while waiting for the partner; paused time extends the resolution target.
    sla_paused_since: Mapped[datetime | None]
    sla_paused_minutes: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    escalation_level: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    escalated_at: Mapped[datetime | None]
    resolution_code: Mapped[ResolutionCode | None] = mapped_column(enum_column(ResolutionCode, "resolution_code"))
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    # Fingerprint used to detect recurring incidents (category + partner + facility + error signature).
    recurrence_key: Mapped[str | None] = mapped_column(String(160), index=True)
    created_by: Mapped[str] = mapped_column(String(80))
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', coalesce(ticket_number, '') || ' ' || coalesce(title, '')), 'A') || "
            "setweight(to_tsvector('english', coalesce(description, '')), 'B')",
            persisted=True,
        ),
    )

    incident: Mapped[IncidentDetail | None] = relationship(back_populates="ticket", uselist=False)
    activities: Mapped[list[TicketActivity]] = relationship(
        back_populates="ticket", order_by="TicketActivity.created_at"
    )
    evidence: Mapped[list[TicketEvidence]] = relationship(back_populates="ticket", order_by="TicketEvidence.added_at")
    sla_policy: Mapped[SlaPolicy] = relationship()


class IncidentDetail(Base):
    """Incident-specific attributes (subtype of SupportTicket, 1:1 for ticket_type=INCIDENT)."""

    __tablename__ = "incident_details"
    __table_args__ = (
        CheckConstraint("impact_ended_at IS NULL OR impact_ended_at >= impact_started_at", name="impact_window"),
    )

    ticket_id: Mapped[int] = mapped_column(ForeignKey("support_tickets.id", ondelete="CASCADE"), primary_key=True)
    impact_summary: Mapped[str] = mapped_column(Text)
    business_impact: Mapped[str | None] = mapped_column(Text)
    affected_records: Mapped[int | None] = mapped_column(Integer)
    affected_units: Mapped[int | None] = mapped_column(Integer)
    impact_started_at: Mapped[datetime | None]
    impact_ended_at: Mapped[datetime | None]
    detection_method: Mapped[DetectionMethod] = mapped_column(enum_column(DetectionMethod, "detection_method"))
    affected_systems: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))

    ticket: Mapped[SupportTicket] = relationship(back_populates="incident")


class TicketActivity(Base):
    """Append-only history of everything that happened to a ticket."""

    __tablename__ = "ticket_activities"
    __table_args__ = (Index("ix_ticket_activities_ticket_created", "ticket_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("support_tickets.id", ondelete="CASCADE"))
    activity_type: Mapped[ActivityType] = mapped_column(enum_column(ActivityType, "activity_type"))
    from_value: Mapped[str | None] = mapped_column(String(80))
    to_value: Mapped[str | None] = mapped_column(String(80))
    note: Mapped[str | None] = mapped_column(Text)
    # Internal notes are hidden from partner viewers.
    is_internal: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    actor_name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    details: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))

    ticket: Mapped[SupportTicket] = relationship(back_populates="activities")


class TicketEvidence(Base):
    """Evidence attached to a ticket: references to platform objects or external links."""

    __tablename__ = "ticket_evidence"
    __table_args__ = (UniqueConstraint("ticket_id", "evidence_type", "reference"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("support_tickets.id", ondelete="CASCADE"), index=True)
    evidence_type: Mapped[EvidenceType] = mapped_column(enum_column(EvidenceType, "evidence_type"))
    reference: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    added_by: Mapped[str] = mapped_column(String(80))
    added_at: Mapped[datetime] = mapped_column(server_default=func.now())

    ticket: Mapped[SupportTicket] = relationship(back_populates="evidence")


class RcaReport(TimestampMixin, Base):
    """Structured root cause analysis. List-shaped sections are validated JSON documents."""

    __tablename__ = "rca_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("support_tickets.id", ondelete="CASCADE"), unique=True)
    status: Mapped[RcaStatus] = mapped_column(enum_column(RcaStatus, "rca_status"))
    incident_summary: Mapped[str] = mapped_column(Text, server_default=text("''"))
    business_impact: Mapped[str] = mapped_column(Text, server_default=text("''"))
    initial_observations: Mapped[str] = mapped_column(Text, server_default=text("''"))
    timeline: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    evidence: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    sql_queries: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    findings: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    root_cause: Mapped[str] = mapped_column(Text, server_default=text("''"))
    root_cause_status: Mapped[RootCauseStatus] = mapped_column(enum_column(RootCauseStatus, "root_cause_status"))
    root_cause_category: Mapped[RootCauseCategory] = mapped_column(
        enum_column(RootCauseCategory, "root_cause_category")
    )
    resolution: Mapped[str] = mapped_column(Text, server_default=text("''"))
    preventive_actions: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    author_name: Mapped[str] = mapped_column(String(120))
    # The user who created the RCA: separation of duties - the author can never approve it (migration 0002).
    author_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewer_name: Mapped[str | None] = mapped_column(String(120))
    authored_by: Mapped[AuthoredBy] = mapped_column(enum_column(AuthoredBy, "rca_authored_by"))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    approved_at: Mapped[datetime | None]
