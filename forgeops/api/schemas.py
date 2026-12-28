"""Request/response models shared by the routers (they also document the OpenAPI schema)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from forgeops.db.enums import (
    EvidenceType,
    FindingStatus,
    Priority,
    RcaStatus,
    ReconType,
    RecordType,
    ResolutionCode,
    Role,
    Severity,
    TicketCategory,
    TicketSource,
    TicketStatus,
    TicketType,
)


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ----------------------------------------------------------------------------- auth / users
class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_at: datetime
    user: UserOut


class UserOut(ORM):
    username: str
    full_name: str
    role: Role
    partner_id: int | None = None
    partner_code: str | None = None
    is_active: bool = True
    is_service_account: bool = False
    last_login_at: datetime | None = None
    permissions: list[str] = Field(default_factory=list)


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9._-]+$")
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=160, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: Role
    password: str = Field(min_length=12, max_length=128)
    partner_code: str | None = None


class UserUpdate(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=128)
    partner_code: str | None = None
    unlock: bool = False


# ----------------------------------------------------------------------------- tickets
class IncidentDetailIn(BaseModel):
    impact_summary: str = Field(min_length=3, max_length=2000)
    business_impact: str | None = Field(default=None, max_length=4000)
    affected_records: int | None = Field(default=None, ge=0)
    affected_units: int | None = Field(default=None, ge=0)
    impact_started_at: datetime | None = None


class TicketCreate(BaseModel):
    title: str = Field(min_length=5, max_length=200)
    description: str = Field(min_length=10, max_length=10000)
    ticket_type: TicketType = TicketType.INCIDENT
    category: TicketCategory = TicketCategory.OTHER
    severity: Severity = Severity.SEV3
    priority: Priority | None = None
    source: TicketSource = TicketSource.MANUAL
    partner_code: str | None = None
    facility_code: str | None = None
    line_code: str | None = None
    reporter_name: str | None = Field(default=None, max_length=120)
    assignee_username: str | None = None
    incident: IncidentDetailIn | None = None


class TicketUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=5, max_length=200)
    description: str | None = Field(default=None, min_length=10, max_length=10000)
    category: TicketCategory | None = None
    severity: Severity | None = None
    priority: Priority | None = None
    owner_team: str | None = Field(default=None, max_length=80)


class TransitionRequest(BaseModel):
    to_status: TicketStatus
    note: str | None = Field(default=None, max_length=4000)
    resolution_code: ResolutionCode | None = None
    resolution_notes: str | None = Field(default=None, max_length=4000)


class AssignRequest(BaseModel):
    assignee_username: str = Field(min_length=2, max_length=64)
    note: str | None = Field(default=None, max_length=2000)


class NoteRequest(BaseModel):
    note: str = Field(min_length=1, max_length=8000)
    is_internal: bool = True


class EvidenceRequest(BaseModel):
    evidence_type: EvidenceType
    reference: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=4000)


class EscalateRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=4000)


class RcaStatusRequest(BaseModel):
    status: RcaStatus
    note: str | None = Field(default=None, max_length=2000)


# ----------------------------------------------------------------------------- data quality
class DqRunRequest(BaseModel):
    rule_codes: list[str] | None = None


class FindingUpdate(BaseModel):
    status: FindingStatus
    note: str | None = Field(default=None, max_length=4000)


class RuleUpdate(BaseModel):
    is_enabled: bool | None = None
    auto_create_incident: bool | None = None
    parameters: dict[str, Any] | None = None


class SlaPolicyUpdate(BaseModel):
    response_minutes: int = Field(ge=1, le=60 * 24 * 30)
    resolution_minutes: int = Field(ge=2, le=60 * 24 * 90)
    escalation_after_minutes: int = Field(ge=1, le=60 * 24 * 90)


# ----------------------------------------------------------------------------- partnersync
class RecordsIn(BaseModel):
    record_type: RecordType
    records: list[dict[str, Any]] = Field(min_length=1, max_length=5000)
    source_name: str = Field(default="rest-push", max_length=200)


class ReprocessRequest(BaseModel):
    corrected_payload: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=2000)


class DiscardRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)


class BulkReprocessRequest(BaseModel):
    run_uid: str | None = None
    partner_code: str | None = None
    error_code: str | None = None
    limit: int = Field(default=500, ge=1, le=2000)


class PullRequest(BaseModel):
    max_pages: int = Field(default=10, ge=1, le=50)


class StreamRequest(BaseModel):
    devices: int = Field(default=3, ge=1, le=25)
    process: bool = True


class WebhookTestRequest(BaseModel):
    devices: int = Field(default=2, ge=1, le=10)


class SimulatorConfigUpdate(BaseModel):
    failure_rate: float | None = Field(default=None, ge=0, le=1)
    timeout_rate: float | None = Field(default=None, ge=0, le=1)
    rate_limit_every: int | None = Field(default=None, ge=0, le=100)
    outage: bool | None = None
    devices_per_pull: int | None = Field(default=None, ge=1, le=50)


class SchemaProposeRequest(BaseModel):
    partner_code: str
    record_type: RecordType
    version: str = Field(pattern=r"^\d+(\.\d+){0,2}$")
    fields: list[dict[str, Any]] = Field(min_length=1, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class SchemaFromDriftRequest(BaseModel):
    run_uid: str
    partner_code: str
    record_type: RecordType = RecordType.PRODUCTION_EVENT


class SchemaDecision(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


# ----------------------------------------------------------------------------- reconciliation / sql lab
class ReconRequest(BaseModel):
    recon_type: ReconType
    period_start: date
    period_end: date
    partner_code: str | None = None
    facility_code: str | None = None


class CatalogRunRequest(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)
    explain: bool = False
    ticket_number: str | None = None


class AdhocRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=20000)
    ticket_number: str | None = None


# ----------------------------------------------------------------------------- resolveiq
class InvestigationRequest(BaseModel):
    question: str = Field(min_length=10, max_length=4000)
    ticket_number: str | None = None
    mode: str | None = Field(default=None, pattern=r"^(auto|offline|live)$")


class SaveRcaDraftRequest(BaseModel):
    ticket_number: str | None = None
    confirm: bool = Field(description="Must be true: a human confirms the AI draft is saved as an RCA DRAFT")


TokenResponse.model_rebuild()
