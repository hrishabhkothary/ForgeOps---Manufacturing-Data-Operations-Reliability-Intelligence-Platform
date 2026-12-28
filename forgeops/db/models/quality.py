"""Data Quality Engine: rule catalog, runs and findings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from forgeops.db.base import Base, enum_column
from forgeops.db.enums import DqRunStatus, DqSeverity, FindingStatus


class DataQualityRule(Base):
    """Catalogue of data-quality rules (DQ-001 ... DQ-013): dimension, severity, auto-incident flag, enabled flag."""

    __tablename__ = "dq_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rule_code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(String(40))
    default_severity: Mapped[DqSeverity] = mapped_column(enum_column(DqSeverity, "dq_rule_severity"))
    is_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    parameters: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    auto_create_incident: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[str] = mapped_column(String(80), server_default=text("'system'"))


class DataQualityRun(Base):
    """One execution of the data-quality engine with per-rule results."""

    __tablename__ = "dq_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_uid: Mapped[str] = mapped_column(String(24), unique=True)
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    triggered_by: Mapped[str] = mapped_column(String(80))
    status: Mapped[DqRunStatus] = mapped_column(enum_column(DqRunStatus, "dq_run_status"))
    rules_executed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    findings_new: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    findings_reopened: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    findings_still_open: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    details: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class DataQualityFinding(Base):
    """A data-quality problem found by a rule, de-duplicated by fingerprint, with triage status and verification."""

    __tablename__ = "dq_findings"
    __table_args__ = (
        # Same rule + same fingerprint = same finding: re-detection updates it instead of duplicating.
        UniqueConstraint("rule_id", "fingerprint"),
        Index("ix_dq_findings_status_severity", "status", "severity"),
        Index("ix_dq_findings_partner_status", "partner_id", "status"),
        Index("ix_dq_findings_detected_at", "detected_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    finding_number: Mapped[str] = mapped_column(String(20), unique=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("dq_rules.id", ondelete="RESTRICT"))
    first_run_id: Mapped[int | None] = mapped_column(ForeignKey("dq_runs.id", ondelete="SET NULL"))
    last_run_id: Mapped[int | None] = mapped_column(ForeignKey("dq_runs.id", ondelete="SET NULL"))
    severity: Mapped[DqSeverity] = mapped_column(enum_column(DqSeverity, "dq_finding_severity"))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_ref: Mapped[str] = mapped_column(String(160))
    affected_record_refs: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    affected_count: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"))
    summary: Mapped[str] = mapped_column(String(400))
    evidence: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[FindingStatus] = mapped_column(enum_column(FindingStatus, "dq_finding_status"))
    detected_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    occurrence_count: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("support_tickets.id", ondelete="SET NULL"), index=True)
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(String(80))
    resolved_at: Mapped[datetime | None]

    rule: Mapped[DataQualityRule] = relationship()
