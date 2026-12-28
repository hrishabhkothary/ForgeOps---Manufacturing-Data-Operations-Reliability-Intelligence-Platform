"""Domain enumerations.

Stored as VARCHAR + CHECK constraints (``native_enum=False``) so that adding a value
is a simple, reviewable migration instead of an ``ALTER TYPE``.
"""

from __future__ import annotations

from enum import StrEnum


class PartnerType(StrEnum):
    EMS = "EMS"  # electronics manufacturing services
    ODM = "ODM"  # original design manufacturer


class PartnerStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ONBOARDING = "ONBOARDING"
    SUSPENDED = "SUSPENDED"


class IntegrationMethod(StrEnum):
    REST_API = "REST_API"
    CSV_BATCH = "CSV_BATCH"
    JSON_UPLOAD = "JSON_UPLOAD"
    WEBHOOK = "WEBHOOK"
    EVENT_STREAM = "EVENT_STREAM"


class SourceChannel(StrEnum):
    REST_API = "REST_API"
    CSV_BATCH = "CSV_BATCH"
    JSON_UPLOAD = "JSON_UPLOAD"
    WEBHOOK = "WEBHOOK"
    EVENT_STREAM = "EVENT_STREAM"
    MANUAL = "MANUAL"
    SEED = "SEED"


class FacilityStatus(StrEnum):
    ACTIVE = "ACTIVE"
    MAINTENANCE = "MAINTENANCE"
    DECOMMISSIONED = "DECOMMISSIONED"


class LineType(StrEnum):
    SMT = "SMT"
    FINAL_ASSEMBLY = "FINAL_ASSEMBLY"
    MIXED = "MIXED"


class LineStatus(StrEnum):
    RUNNING = "RUNNING"
    IDLE = "IDLE"
    MAINTENANCE = "MAINTENANCE"
    DECOMMISSIONED = "DECOMMISSIONED"


class ProductFamily(StrEnum):
    WEARABLE = "WEARABLE"
    TABLET = "TABLET"
    AUDIO = "AUDIO"
    SMART_HOME = "SMART_HOME"
    PHONE = "PHONE"


class LifecycleStatus(StrEnum):
    ACTIVE = "ACTIVE"
    END_OF_LIFE = "END_OF_LIFE"


class FirmwareStatus(StrEnum):
    APPROVED = "APPROVED"
    PENDING = "PENDING"
    REVOKED = "REVOKED"


class WorkOrderStatus(StrEnum):
    PLANNED = "PLANNED"
    RELEASED = "RELEASED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class BatchStatus(StrEnum):
    PLANNED = "PLANNED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    ON_HOLD = "ON_HOLD"
    QUARANTINED = "QUARANTINED"


class Shift(StrEnum):
    A = "A"  # 06:00-14:00 local
    B = "B"  # 14:00-22:00 local
    C = "C"  # 22:00-06:00 local


class DeviceStatus(StrEnum):
    IN_PRODUCTION = "IN_PRODUCTION"
    PASSED = "PASSED"
    FAILED = "FAILED"
    SCRAPPED = "SCRAPPED"
    SHIPPED = "SHIPPED"


class EventType(StrEnum):
    """Device-level production stages, in their required order."""

    KITTING = "KITTING"
    SMT_PLACEMENT = "SMT_PLACEMENT"
    ASSEMBLY = "ASSEMBLY"
    FIRMWARE_FLASH = "FIRMWARE_FLASH"
    FUNCTIONAL_TEST = "FUNCTIONAL_TEST"
    FINAL_QA = "FINAL_QA"
    PACKAGING = "PACKAGING"
    SCRAP = "SCRAP"


# Expected stage order (SCRAP may occur after any stage and is excluded from sequencing).
STAGE_SEQUENCE: dict[EventType, int] = {
    EventType.KITTING: 1,
    EventType.SMT_PLACEMENT: 2,
    EventType.ASSEMBLY: 3,
    EventType.FIRMWARE_FLASH: 4,
    EventType.FUNCTIONAL_TEST: 5,
    EventType.FINAL_QA: 6,
    EventType.PACKAGING: 7,
    EventType.SCRAP: 99,
}
PRODUCTION_STAGES: list[EventType] = [
    e for e, _ in sorted(STAGE_SEQUENCE.items(), key=lambda kv: kv[1]) if e != EventType.SCRAP
]


class EventResult(StrEnum):
    PASS = "PASS"  # noqa: S105 - test outcome value, not a password
    FAIL = "FAIL"


class ComponentType(StrEnum):
    SOC = "SOC"
    PCB = "PCB"
    BATTERY = "BATTERY"
    DISPLAY = "DISPLAY"
    ENCLOSURE = "ENCLOSURE"
    MAINBOARD_ASSEMBLY = "MAINBOARD_ASSEMBLY"


class LotStatus(StrEnum):
    RELEASED = "RELEASED"
    QUARANTINED = "QUARANTINED"
    CONSUMED = "CONSUMED"
    REJECTED = "REJECTED"


class AllocationStatus(StrEnum):
    ACTIVE = "ACTIVE"
    EXHAUSTED = "EXHAUSTED"
    REVOKED = "REVOKED"


class ShipmentStatus(StrEnum):
    PLANNED = "PLANNED"
    DISPATCHED = "DISPATCHED"
    IN_TRANSIT = "IN_TRANSIT"
    DELIVERED = "DELIVERED"
    EXCEPTION = "EXCEPTION"


# ----------------------------------------------------------------------------- PartnerSync
class IntegrationDirection(StrEnum):
    INBOUND_PUSH = "INBOUND_PUSH"  # partner calls ForgeOps
    OUTBOUND_PULL = "OUTBOUND_PULL"  # ForgeOps polls the partner


class IntegrationStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    DISABLED = "DISABLED"


class RecordType(StrEnum):
    PRODUCTION_EVENT = "PRODUCTION_EVENT"
    PRODUCTION_SUMMARY = "PRODUCTION_SUMMARY"
    SERIAL_MANIFEST = "SERIAL_MANIFEST"
    SHIPMENT_NOTICE = "SHIPMENT_NOTICE"


class SchemaStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PROPOSED = "PROPOSED"
    DEPRECATED = "DEPRECATED"
    REJECTED = "REJECTED"


class RunStatus(StrEnum):
    RECEIVED = "RECEIVED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
    FAILED = "FAILED"
    DUPLICATE = "DUPLICATE"


class RecordStatus(StrEnum):
    RECEIVED = "RECEIVED"  # queued, not yet processed (event stream)
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    DUPLICATE = "DUPLICATE"  # identical record already processed - ignored (idempotency)
    DEAD_LETTERED = "DEAD_LETTERED"
    REPROCESSED = "REPROCESSED"  # accepted later from the dead-letter queue


class RequestDirection(StrEnum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class RequestOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    CLIENT_ERROR = "CLIENT_ERROR"
    SERVER_ERROR = "SERVER_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"
    CONNECTION_ERROR = "CONNECTION_ERROR"


class FailureCategory(StrEnum):
    SCHEMA_VALIDATION = "SCHEMA_VALIDATION"
    REFERENTIAL_INTEGRITY = "REFERENTIAL_INTEGRITY"
    BUSINESS_RULE = "BUSINESS_RULE"
    DUPLICATE_CONFLICT = "DUPLICATE_CONFLICT"
    FETCH_FAILURE = "FETCH_FAILURE"
    PROCESSING_ERROR = "PROCESSING_ERROR"


class DlqStatus(StrEnum):
    OPEN = "OPEN"
    RETRY_SCHEDULED = "RETRY_SCHEDULED"
    REPROCESSED = "REPROCESSED"
    DISCARDED = "DISCARDED"


class DriftType(StrEnum):
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    UNEXPECTED_FIELD = "UNEXPECTED_FIELD"
    POSSIBLE_RENAME = "POSSIBLE_RENAME"
    TYPE_MISMATCH = "TYPE_MISMATCH"
    FORMAT_MISMATCH = "FORMAT_MISMATCH"
    MALFORMED_PAYLOAD = "MALFORMED_PAYLOAD"


class DriftStatus(StrEnum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


class ReconType(StrEnum):
    PARTNER_VS_INTERNAL_PRODUCTION = "PARTNER_VS_INTERNAL_PRODUCTION"
    SERIAL_MANIFEST_VS_REGISTRY = "SERIAL_MANIFEST_VS_REGISTRY"
    PRODUCTION_VS_SHIPMENT = "PRODUCTION_VS_SHIPMENT"
    EXPECTED_VS_RECEIVED_EVENTS = "EXPECTED_VS_RECEIVED_EVENTS"


class ReconOutcome(StrEnum):
    MATCHED = "MATCHED"
    MISSING_INTERNAL = "MISSING_INTERNAL"  # partner has it, ForgeOps does not
    MISSING_PARTNER = "MISSING_PARTNER"  # ForgeOps has it, partner did not report it
    DUPLICATE = "DUPLICATE"
    MISMATCHED = "MISMATCHED"


class ReconRunStatus(StrEnum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


# ----------------------------------------------------------------------------- Support / RCA
class TicketType(StrEnum):
    INCIDENT = "INCIDENT"
    SERVICE_REQUEST = "SERVICE_REQUEST"
    DATA_CORRECTION = "DATA_CORRECTION"
    PARTNER_QUERY = "PARTNER_QUERY"


TICKET_TYPE_PREFIX = {
    TicketType.INCIDENT: "INC",
    TicketType.SERVICE_REQUEST: "REQ",
    TicketType.DATA_CORRECTION: "DCR",
    TicketType.PARTNER_QUERY: "PQY",
}


class TicketCategory(StrEnum):
    DATA_SYNC = "DATA_SYNC"
    DATA_QUALITY = "DATA_QUALITY"
    INTEGRATION_FAILURE = "INTEGRATION_FAILURE"
    SCHEMA_CHANGE = "SCHEMA_CHANGE"
    SERIAL_NUMBER = "SERIAL_NUMBER"
    SHIPMENT_DISCREPANCY = "SHIPMENT_DISCREPANCY"
    EVENT_SEQUENCE = "EVENT_SEQUENCE"
    FIRMWARE = "FIRMWARE"
    ACCESS = "ACCESS"
    OTHER = "OTHER"


class Severity(StrEnum):
    SEV1 = "SEV1"  # critical: production data flow stopped / regulatory or shipment impact
    SEV2 = "SEV2"  # high: major degradation, workaround difficult
    SEV3 = "SEV3"  # medium: limited impact, workaround available
    SEV4 = "SEV4"  # low: cosmetic / informational


class Priority(StrEnum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class TicketStatus(StrEnum):
    NEW = "NEW"
    ASSIGNED = "ASSIGNED"
    INVESTIGATING = "INVESTIGATING"
    WAITING_FOR_PARTNER = "WAITING_FOR_PARTNER"
    ESCALATED = "ESCALATED"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


OPEN_TICKET_STATUSES = (
    TicketStatus.NEW,
    TicketStatus.ASSIGNED,
    TicketStatus.INVESTIGATING,
    TicketStatus.WAITING_FOR_PARTNER,
    TicketStatus.ESCALATED,
)


class TicketSource(StrEnum):
    MANUAL = "MANUAL"
    DATA_QUALITY = "DATA_QUALITY"
    INTEGRATION_MONITOR = "INTEGRATION_MONITOR"
    RECONCILIATION = "RECONCILIATION"
    PARTNER_PORTAL = "PARTNER_PORTAL"
    EMAIL = "EMAIL"
    RESOLVEIQ = "RESOLVEIQ"


class ResolutionCode(StrEnum):
    FIXED = "FIXED"
    DATA_CORRECTED = "DATA_CORRECTED"
    PARTNER_FIXED = "PARTNER_FIXED"
    CONFIGURATION_CHANGE = "CONFIGURATION_CHANGE"
    NO_FAULT_FOUND = "NO_FAULT_FOUND"
    DUPLICATE = "DUPLICATE"
    WONT_FIX = "WONT_FIX"


class DetectionMethod(StrEnum):
    AUTOMATED_MONITORING = "AUTOMATED_MONITORING"
    DATA_QUALITY_RULE = "DATA_QUALITY_RULE"
    RECONCILIATION = "RECONCILIATION"
    PARTNER_REPORT = "PARTNER_REPORT"
    USER_REPORT = "USER_REPORT"


class ActivityType(StrEnum):
    CREATED = "CREATED"
    STATUS_CHANGE = "STATUS_CHANGE"
    ASSIGNMENT = "ASSIGNMENT"
    NOTE = "NOTE"
    EVIDENCE_ADDED = "EVIDENCE_ADDED"
    ESCALATION = "ESCALATION"
    FIELD_UPDATE = "FIELD_UPDATE"
    RESOLUTION = "RESOLUTION"
    RCA_UPDATED = "RCA_UPDATED"
    LINK_ADDED = "LINK_ADDED"


class EvidenceType(StrEnum):
    SQL_QUERY_RUN = "SQL_QUERY_RUN"
    DQ_FINDING = "DQ_FINDING"
    RECONCILIATION_RUN = "RECONCILIATION_RUN"
    INGESTION_RUN = "INGESTION_RUN"
    DLQ_EVENT = "DLQ_EVENT"
    SCHEMA_DRIFT = "SCHEMA_DRIFT"
    RESOLVEIQ_INVESTIGATION = "RESOLVEIQ_INVESTIGATION"
    LOG_REFERENCE = "LOG_REFERENCE"
    URL = "URL"
    FILE_REFERENCE = "FILE_REFERENCE"


class RcaStatus(StrEnum):
    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"


class RootCauseStatus(StrEnum):
    CONFIRMED = "CONFIRMED"
    SUSPECTED = "SUSPECTED"
    UNRESOLVED = "UNRESOLVED"


class RootCauseCategory(StrEnum):
    PARTNER_CHANGE = "PARTNER_CHANGE"
    INFRASTRUCTURE = "INFRASTRUCTURE"
    CONFIGURATION = "CONFIGURATION"
    DATA_ENTRY = "DATA_ENTRY"
    SOFTWARE_DEFECT = "SOFTWARE_DEFECT"
    PROCESS_GAP = "PROCESS_GAP"
    UNKNOWN = "UNKNOWN"


class FindingVerification(StrEnum):
    CONFIRMED = "CONFIRMED"
    SUSPECTED = "SUSPECTED"
    NEEDS_VERIFICATION = "NEEDS_VERIFICATION"


class AuthoredBy(StrEnum):
    HUMAN = "HUMAN"
    RESOLVEIQ_DRAFT = "RESOLVEIQ_DRAFT"


# ----------------------------------------------------------------------------- Data quality
class DqSeverity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class FindingStatus(StrEnum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"
    FALSE_POSITIVE = "FALSE_POSITIVE"


OPEN_FINDING_STATUSES = (FindingStatus.OPEN, FindingStatus.ACKNOWLEDGED, FindingStatus.IN_PROGRESS)


class DqRunStatus(StrEnum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


# ----------------------------------------------------------------------------- Security / audit
class Role(StrEnum):
    ADMIN = "ADMIN"
    TECHNICAL_ANALYST = "TECHNICAL_ANALYST"
    OPERATIONS_VIEWER = "OPERATIONS_VIEWER"
    PARTNER_VIEWER = "PARTNER_VIEWER"


class AuditSource(StrEnum):
    API = "API"
    UI = "UI"
    MCP = "MCP"
    CLI = "CLI"
    SYSTEM = "SYSTEM"
    RESOLVEIQ = "RESOLVEIQ"


class AuditOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    DENIED = "DENIED"


# ----------------------------------------------------------------------------- ResolveIQ / SQL lab
class InvestigationMode(StrEnum):
    LIVE = "LIVE"
    OFFLINE = "OFFLINE"
    OFFLINE_FALLBACK = "OFFLINE_FALLBACK"


class InvestigationStatus(StrEnum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ToolCallStatus(StrEnum):
    SUCCESS = "SUCCESS"
    ERROR = "ERROR"
    DENIED = "DENIED"


class QueryRunStatus(StrEnum):
    SUCCESS = "SUCCESS"
    ERROR = "ERROR"
    REJECTED = "REJECTED"


class ExecutionSource(StrEnum):
    UI = "UI"
    API = "API"
    RESOLVEIQ = "RESOLVEIQ"
    MCP = "MCP"
    CLI = "CLI"
