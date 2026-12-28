"""In-memory snapshot of master data used to validate references during a run."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.db.enums import BatchStatus, FirmwareStatus
from forgeops.db.models import (
    Facility,
    FirmwareRelease,
    ManufacturingPartner,
    ProductionBatch,
    ProductionLine,
    ProductModel,
    WorkOrder,
)


@dataclass(frozen=True)
class FacilityRef:
    id: int
    code: str
    partner_id: int
    timezone: str


@dataclass(frozen=True)
class LineRef:
    id: int
    code: str
    facility_id: int


@dataclass(frozen=True)
class WorkOrderRef:
    id: int
    number: str
    facility_id: int
    partner_id: int
    product_model_id: int


@dataclass
class BatchRef:
    id: int
    number: str
    work_order_id: int
    line_id: int
    status: BatchStatus
    planned_quantity: int


@dataclass(frozen=True)
class ProductRef:
    id: int
    sku: str
    serial_prefix: str


@dataclass
class MasterData:
    partners: dict[str, int] = field(default_factory=dict)
    facilities: dict[str, FacilityRef] = field(default_factory=dict)
    lines: dict[str, LineRef] = field(default_factory=dict)
    work_orders: dict[str, WorkOrderRef] = field(default_factory=dict)
    batches: dict[str, BatchRef] = field(default_factory=dict)
    products: dict[str, ProductRef] = field(default_factory=dict)
    firmware: dict[tuple[int, str], FirmwareStatus] = field(default_factory=dict)

    @property
    def products_by_id(self) -> dict[int, ProductRef]:
        return {p.id: p for p in self.products.values()}


def load_master_data(session: Session) -> MasterData:
    md = MasterData()
    md.partners = {code: pid for pid, code in session.execute(
        select(ManufacturingPartner.id, ManufacturingPartner.partner_code))}
    for f in session.scalars(select(Facility)):
        md.facilities[f.facility_code] = FacilityRef(f.id, f.facility_code, f.partner_id, f.timezone)
    for line in session.scalars(select(ProductionLine)):
        md.lines[line.line_code] = LineRef(line.id, line.line_code, line.facility_id)
    for wo in session.scalars(select(WorkOrder)):
        md.work_orders[wo.work_order_number] = WorkOrderRef(wo.id, wo.work_order_number, wo.facility_id,
                                                            wo.partner_id, wo.product_model_id)
    for b in session.scalars(select(ProductionBatch)):
        md.batches[b.batch_number] = BatchRef(b.id, b.batch_number, b.work_order_id, b.production_line_id,
                                              b.status, b.planned_quantity)
    for p in session.scalars(select(ProductModel)):
        md.products[p.sku] = ProductRef(p.id, p.sku, p.serial_prefix)
    for fw in session.scalars(select(FirmwareRelease)):
        md.firmware[(fw.product_model_id, fw.version)] = fw.status
    return md
