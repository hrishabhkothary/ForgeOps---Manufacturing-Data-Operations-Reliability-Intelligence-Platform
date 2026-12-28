"""PartnerSync: integrations, schema registry, ingestion, API logs, DLQ, reconciliation."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from forgeops.db.base import Base, CreatedAtMixin, TimestampMixin, enum_column
from forgeops.db.enums import (
    DlqStatus,
    DriftStatus,
    DriftType,
    FailureCategory,
    IntegrationDirection,
    IntegrationMethod,
    IntegrationStatus,
    ReconOutcome,
    ReconRunStatus,
    ReconType,
    RecordStatus,
    RecordType,
    RequestDirection,
    RequestOutcome,
    RunStatus,
    SchemaStatus,
    SourceChannel,
)


class PartnerIntegration(TimestampMixin, Base):
    """A partner data feed: method, endpoint, expected frequency, latency SLA and retry policy."""

    __tablename__ = "partner_integrations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_code: Mapped[str] = mapped_column(String(32), unique=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    method: Mapped[IntegrationMethod] = mapped_column(enum_column(IntegrationMethod, "integration_method"))
    direction: Mapped[IntegrationDirection] = mapped_column(enum_column(IntegrationDirection, "integration_direction"))
    record_types: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    endpoint_url: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[IntegrationStatus] = mapped_column(enum_column(IntegrationStatus, "integration_status"))
    # Maximum acceptable delay between event time and arrival in ForgeOps.
    expected_latency_minutes: Mapped[int] = mapped_column(Integer, server_default=text("60"))
    # How often data is expected (used to flag a silent integration).
    expected_frequency_minutes: Mapped[int] = mapped_column(Integer, server_default=text("60"))
    retry_max_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("5"))
    retry_base_delay_ms: Mapped[int] = mapped_column(Integer, server_default=text("500"))
    config: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class IntegrationSchema(CreatedAtMixin, Base):
    """Expected payload schema per partner/record type/version (the schema registry)."""

    __tablename__ = "integration_schemas"
    __table_args__ = (
        UniqueConstraint("partner_id", "record_type", "version"),
        # At most one ACTIVE schema per partner and record type.
        Index(
            "uq_integration_schemas_one_active",
            "partner_id",
            "record_type",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    record_type: Mapped[RecordType] = mapped_column(enum_column(RecordType, "schema_record_type"))
    version: Mapped[str] = mapped_column(String(10))
    status: Mapped[SchemaStatus] = mapped_column(enum_column(SchemaStatus, "schema_status"))
    # [{"name": "qty_completed", "type": "integer", "required": true, "maps_to": "reported_completed",
    #   "format": null, "min": 0}]
    fields: Mapped[list[Any]]
    approved_by: Mapped[str | None] = mapped_column(String(80))
    approved_at: Mapped[datetime | None]
    notes: Mapped[str | None] = mapped_column(Text)


class IngestionRun(Base):
    """One ingestion execution (file, webhook delivery, REST poll or stream batch) with record counts and status."""

    __tablename__ = "ingestion_runs"
    __table_args__ = (
        Index("ix_ingestion_runs_partner_started", "partner_id", "started_at"),
        Index("ix_ingestion_runs_integration_hash", "integration_id", "content_sha256"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_uid: Mapped[str] = mapped_column(String(32), unique=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("partner_integrations.id", ondelete="RESTRICT"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    channel: Mapped[SourceChannel] = mapped_column(enum_column(SourceChannel, "run_channel"))
    record_type: Mapped[RecordType | None] = mapped_column(enum_column(RecordType, "run_record_type"))
    source_name: Mapped[str] = mapped_column(String(255))
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    schema_version: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[RunStatus] = mapped_column(enum_column(RunStatus, "run_status"))
    records_received: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_accepted: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_rejected: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    records_duplicate: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    triggered_by: Mapped[str] = mapped_column(String(80))
    error_summary: Mapped[str | None] = mapped_column(Text)

    integration: Mapped[PartnerIntegration] = relationship()


class IngestionRecord(Base):
    """Every inbound record as received (raw payload) plus its processing outcome."""

    __tablename__ = "ingestion_records"
    __table_args__ = (
        Index("ix_ingestion_records_partner_ext", "partner_id", "record_type", "external_record_id"),
        Index("ix_ingestion_records_run", "run_id"),
        # Queue index for the event-stream processor (only RECEIVED rows are scanned).
        Index("ix_ingestion_records_queue", "received_at", postgresql_where=text("status = 'RECEIVED'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="RESTRICT"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    record_type: Mapped[RecordType] = mapped_column(enum_column(RecordType, "ingestion_record_type"))
    external_record_id: Mapped[str | None] = mapped_column(String(80))
    record_index: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, Any]]
    canonical: Mapped[dict[str, Any] | None]
    content_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[RecordStatus] = mapped_column(enum_column(RecordStatus, "ingestion_record_status"))
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_details: Mapped[dict[str, Any] | None]
    applied_entity_type: Mapped[str | None] = mapped_column(String(40))
    applied_entity_id: Mapped[int | None] = mapped_column(BigInteger)
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime | None]


class ApiRequestLog(Base):
    """One partner API exchange (inbound webhook/upload/API call or outbound REST poll): status, latency, error."""

    __tablename__ = "api_request_logs"
    __table_args__ = (Index("ix_api_request_logs_integration_ts", "integration_id", "requested_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("partner_integrations.id", ondelete="RESTRICT"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"), index=True)
    direction: Mapped[RequestDirection] = mapped_column(enum_column(RequestDirection, "request_direction"))
    http_method: Mapped[str] = mapped_column(String(8))
    endpoint: Mapped[str] = mapped_column(String(255))
    status_code: Mapped[int | None] = mapped_column(SmallInteger)
    latency_ms: Mapped[int] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(SmallInteger, server_default=text("1"))
    outcome: Mapped[RequestOutcome] = mapped_column(enum_column(RequestOutcome, "request_outcome"))
    request_id: Mapped[str] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(500))
    records_in_payload: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now())


class DeadLetterEvent(Base):
    """Dead-letter queue: records or fetches that failed, with raw payload, error, retry schedule and outcome."""

    __tablename__ = "dead_letter_events"
    __table_args__ = (Index("ix_dead_letter_events_status_partner", "status", "partner_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    dlq_uid: Mapped[str] = mapped_column(String(24), unique=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("partner_integrations.id", ondelete="RESTRICT"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    ingestion_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_records.id", ondelete="RESTRICT"), index=True
    )
    run_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), index=True)
    record_type: Mapped[RecordType | None] = mapped_column(enum_column(RecordType, "dlq_record_type"))
    failure_category: Mapped[FailureCategory] = mapped_column(enum_column(FailureCategory, "dlq_failure_category"))
    error_code: Mapped[str] = mapped_column(String(40))
    error_message: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]]
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("5"))
    is_retryable: Mapped[bool] = mapped_column(Boolean)
    next_retry_at: Mapped[datetime | None]
    status: Mapped[DlqStatus] = mapped_column(enum_column(DlqStatus, "dlq_status"))
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(String(80))
    resolved_at: Mapped[datetime | None]
    last_attempt_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SchemaDriftEvent(Base):
    """Observed difference between partner payloads and the active schema (missing, unexpected, renamed fields)."""

    __tablename__ = "schema_drift_events"
    __table_args__ = (Index("ix_schema_drift_events_partner_detected", "partner_id", "detected_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    integration_id: Mapped[int] = mapped_column(ForeignKey("partner_integrations.id", ondelete="RESTRICT"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), index=True)
    record_type: Mapped[RecordType] = mapped_column(enum_column(RecordType, "drift_record_type"))
    expected_version: Mapped[str] = mapped_column(String(10))
    drift_type: Mapped[DriftType] = mapped_column(enum_column(DriftType, "drift_type"))
    field_name: Mapped[str] = mapped_column(String(80))
    expected: Mapped[str | None] = mapped_column(String(160))
    observed: Mapped[str | None] = mapped_column(String(160))
    suggested_mapping: Mapped[str | None] = mapped_column(String(80))
    affected_records: Mapped[int] = mapped_column(Integer)
    sample_record_refs: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[DriftStatus] = mapped_column(enum_column(DriftStatus, "drift_status"))
    detected_at: Mapped[datetime] = mapped_column(server_default=func.now())


class PartnerProductionReport(Base):
    """Partner-reported production totals (partner's view), as validated at ingestion.

    Business keys are kept as reported (soft references) and resolved to ForgeOps ids
    where they match, so reconciliation can show both sides.
    """

    __tablename__ = "partner_production_reports"
    __table_args__ = (
        UniqueConstraint("partner_id", "line_code", "work_order_number", "production_date", "shift"),
        Index("ix_partner_production_reports_date", "production_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    facility_code: Mapped[str] = mapped_column(String(10))
    line_code: Mapped[str] = mapped_column(String(16))
    work_order_number: Mapped[str] = mapped_column(String(20))
    production_date: Mapped[date] = mapped_column(Date)
    shift: Mapped[str] = mapped_column(String(3), server_default=text("'ALL'"))
    reported_completed: Mapped[int] = mapped_column(Integer)
    reported_scrap: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"), index=True)
    production_line_id: Mapped[int | None] = mapped_column(ForeignKey("production_lines.id", ondelete="RESTRICT"))
    work_order_id: Mapped[int | None] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"))
    ingestion_record_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_records.id", ondelete="SET NULL"))
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())


class PartnerSerialManifest(Base):
    """Serial numbers a partner declares it assigned to a batch."""

    __tablename__ = "partner_serial_manifests"
    __table_args__ = (
        UniqueConstraint("partner_id", "serial_number", "batch_number"),
        Index("ix_partner_serial_manifests_serial", "serial_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    batch_number: Mapped[str] = mapped_column(String(24))
    work_order_number: Mapped[str] = mapped_column(String(20))
    serial_number: Mapped[str] = mapped_column(String(32))
    reported_at: Mapped[datetime]
    ingestion_record_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_records.id", ondelete="SET NULL"))


class ReconciliationRun(Base):
    """One reconciliation execution: type, scope, period, outcome counts and reconciliation percentage."""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (Index("ix_reconciliation_runs_type_executed", "recon_type", "executed_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_uid: Mapped[str] = mapped_column(String(24), unique=True)
    recon_type: Mapped[ReconType] = mapped_column(enum_column(ReconType, "recon_type"))
    partner_id: Mapped[int | None] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"))
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    total_checked: Mapped[int] = mapped_column(Integer)
    matched: Mapped[int] = mapped_column(Integer)
    missing: Mapped[int] = mapped_column(Integer)
    duplicate: Mapped[int] = mapped_column(Integer)
    mismatched: Mapped[int] = mapped_column(Integer)
    reconciliation_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    status: Mapped[ReconRunStatus] = mapped_column(enum_column(ReconRunStatus, "recon_run_status"))
    executed_by: Mapped[str] = mapped_column(String(80))
    executed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    parameters: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    summary: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class ReconciliationItem(Base):
    """Exceptions found by a reconciliation run (matched items are counted, not stored)."""

    __tablename__ = "reconciliation_items"
    __table_args__ = (Index("ix_reconciliation_items_run_outcome", "run_id", "outcome"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("reconciliation_runs.id", ondelete="CASCADE"))
    item_key: Mapped[str] = mapped_column(String(160))
    outcome: Mapped[ReconOutcome] = mapped_column(enum_column(ReconOutcome, "recon_outcome"))
    partner_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    internal_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    difference: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"))
    details: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
