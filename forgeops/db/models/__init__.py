"""Import every model so ``Base.metadata`` is complete (Alembic, docs generator)."""

from sqlalchemy import Sequence

from forgeops.db.base import Base
from forgeops.db.models.intelligence import (
    Investigation,
    InvestigationToolCall,
    KnowledgeArticle,
    SeedMetadata,
    SqlQueryRun,
)
from forgeops.db.models.partnersync import (
    ApiRequestLog,
    DeadLetterEvent,
    IngestionRecord,
    IngestionRun,
    IntegrationSchema,
    PartnerIntegration,
    PartnerProductionReport,
    PartnerSerialManifest,
    ReconciliationItem,
    ReconciliationRun,
    SchemaDriftEvent,
)
from forgeops.db.models.production import (
    ComponentLot,
    ComponentLotGenealogy,
    Device,
    DeviceComponent,
    ProductionBatch,
    ProductionEvent,
    SerialAllocation,
    Shipment,
    ShipmentLine,
    WorkOrder,
)
from forgeops.db.models.quality import DataQualityFinding, DataQualityRule, DataQualityRun
from forgeops.db.models.reference import (
    Facility,
    FirmwareRelease,
    ManufacturingPartner,
    ProductionLine,
    ProductModel,
    Region,
)
from forgeops.db.models.security import AuditLog, RevokedToken, User
from forgeops.db.models.support import (
    IncidentDetail,
    RcaReport,
    SlaPolicy,
    SupportTicket,
    TicketActivity,
    TicketEvidence,
)

# Human-friendly business identifiers (FOPS-INC-000123, DQF-000045, ...) come from sequences
# so they are unique and gap-tolerant under concurrency.
TICKET_NUMBER_SEQ = Sequence("ticket_number_seq", metadata=Base.metadata)
FINDING_NUMBER_SEQ = Sequence("dq_finding_number_seq", metadata=Base.metadata)
DLQ_NUMBER_SEQ = Sequence("dlq_number_seq", metadata=Base.metadata)
RUN_NUMBER_SEQ = Sequence("business_run_number_seq", metadata=Base.metadata)

__all__ = [
    "ApiRequestLog",
    "AuditLog",
    "Base",
    "ComponentLot",
    "ComponentLotGenealogy",
    "DLQ_NUMBER_SEQ",
    "DataQualityFinding",
    "DataQualityRule",
    "DataQualityRun",
    "DeadLetterEvent",
    "Device",
    "DeviceComponent",
    "FINDING_NUMBER_SEQ",
    "Facility",
    "FirmwareRelease",
    "IncidentDetail",
    "IngestionRecord",
    "IngestionRun",
    "IntegrationSchema",
    "Investigation",
    "InvestigationToolCall",
    "KnowledgeArticle",
    "ManufacturingPartner",
    "PartnerIntegration",
    "PartnerProductionReport",
    "PartnerSerialManifest",
    "ProductModel",
    "ProductionBatch",
    "ProductionEvent",
    "ProductionLine",
    "RUN_NUMBER_SEQ",
    "RcaReport",
    "ReconciliationItem",
    "ReconciliationRun",
    "Region",
    "RevokedToken",
    "SchemaDriftEvent",
    "SeedMetadata",
    "SerialAllocation",
    "Shipment",
    "ShipmentLine",
    "SlaPolicy",
    "SqlQueryRun",
    "SupportTicket",
    "TICKET_NUMBER_SEQ",
    "TicketActivity",
    "TicketEvidence",
    "User",
    "WorkOrder",
]
