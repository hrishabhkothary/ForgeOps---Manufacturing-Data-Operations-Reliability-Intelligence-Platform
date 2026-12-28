"""Production data: work orders, batches, devices, events, components, serials, shipments."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from forgeops.db.base import Base, CreatedAtMixin, TimestampMixin, enum_column
from forgeops.db.enums import (
    AllocationStatus,
    BatchStatus,
    ComponentType,
    DeviceStatus,
    EventResult,
    EventType,
    LotStatus,
    Shift,
    ShipmentStatus,
    SourceChannel,
    WorkOrderStatus,
)


class WorkOrder(TimestampMixin, Base):
    """Planned production order for a product at a facility (planned vs completed quantity)."""

    __tablename__ = "work_orders"
    __table_args__ = (
        CheckConstraint("planned_quantity > 0", name="wo_planned_qty_positive"),
        CheckConstraint("planned_end >= planned_start", name="wo_dates_ordered"),
        Index("ix_work_orders_facility_status", "facility_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_order_number: Mapped[str] = mapped_column(String(20), unique=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"), index=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"))
    product_model_id: Mapped[int] = mapped_column(ForeignKey("product_models.id", ondelete="RESTRICT"), index=True)
    planned_quantity: Mapped[int] = mapped_column(Integer)
    status: Mapped[WorkOrderStatus] = mapped_column(enum_column(WorkOrderStatus, "work_order_status"))
    planned_start: Mapped[date] = mapped_column(Date)
    planned_end: Mapped[date] = mapped_column(Date)
    released_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]

    batches: Mapped[list[ProductionBatch]] = relationship(back_populates="work_order")


class ProductionBatch(CreatedAtMixin, Base):
    """A batch of devices built on one line for one work order (one production day and shift)."""

    __tablename__ = "production_batches"
    __table_args__ = (
        CheckConstraint("planned_quantity > 0", name="batch_planned_qty_positive"),
        CheckConstraint("completed_quantity >= 0", name="batch_completed_qty_non_negative"),
        CheckConstraint("scrap_quantity >= 0", name="batch_scrap_qty_non_negative"),
        Index("ix_production_batches_line_date", "production_line_id", "production_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_number: Mapped[str] = mapped_column(String(24), unique=True)
    work_order_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"), index=True)
    production_line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id", ondelete="RESTRICT"))
    # Planned production day (facility local date) - lets reconciliation find batches with no data at all.
    production_date: Mapped[date] = mapped_column(Date)
    planned_quantity: Mapped[int] = mapped_column(Integer)
    # Quantity reported complete by the partner MES when the batch closes (system of record
    # for the partner); compared against serial-level data by reconciliation.
    completed_quantity: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    scrap_quantity: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    status: Mapped[BatchStatus] = mapped_column(enum_column(BatchStatus, "batch_status"))
    shift: Mapped[Shift] = mapped_column(enum_column(Shift, "batch_shift", length=2))
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]

    work_order: Mapped[WorkOrder] = relationship(back_populates="batches")


class Device(Base):
    """A serialised unit. ``serial_number`` is globally unique - the central registry."""

    __tablename__ = "devices"
    __table_args__ = (Index("ix_devices_batch_status", "batch_id", "status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    serial_number: Mapped[str] = mapped_column(String(32), unique=True)
    product_model_id: Mapped[int] = mapped_column(ForeignKey("product_models.id", ondelete="RESTRICT"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("production_batches.id", ondelete="RESTRICT"))
    status: Mapped[DeviceStatus] = mapped_column(enum_column(DeviceStatus, "device_status"))
    firmware_version: Mapped[str | None] = mapped_column(String(20))
    registered_at: Mapped[datetime] = mapped_column(server_default=func.now())
    completed_at: Mapped[datetime | None]
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id", ondelete="RESTRICT"), index=True)


class ProductionEvent(Base):
    """Device-level production stage event (the high-volume fact table)."""

    __tablename__ = "production_events"
    __table_args__ = (
        Index("ix_production_events_line_ts", "production_line_id", "event_timestamp"),
        Index("ix_production_events_batch_type", "batch_id", "event_type"),
        Index("ix_production_events_device_ts", "device_id", "event_timestamp"),
        Index("ix_production_events_received_at", "received_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Partner-supplied unique event identifier = idempotency key for ingestion.
    event_uid: Mapped[str] = mapped_column(String(64), unique=True)
    event_type: Mapped[EventType] = mapped_column(enum_column(EventType, "event_type", length=20))
    stage_sequence: Mapped[int] = mapped_column(SmallInteger)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("production_batches.id", ondelete="RESTRICT"))
    production_line_id: Mapped[int] = mapped_column(ForeignKey("production_lines.id", ondelete="RESTRICT"))
    station_code: Mapped[str] = mapped_column(String(20))
    result: Mapped[EventResult] = mapped_column(enum_column(EventResult, "event_result", length=8))
    firmware_version: Mapped[str | None] = mapped_column(String(20))
    # When it happened on the factory floor (partner clock) vs when ForgeOps received it.
    event_timestamp: Mapped[datetime]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    source_channel: Mapped[SourceChannel] = mapped_column(enum_column(SourceChannel, "event_source_channel"))
    ingestion_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_records.id", ondelete="SET NULL"), index=True
    )
    attributes: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class ComponentLot(Base):
    """A supplier lot of a component or sub-assembly; genealogy links it to the lots it was built from."""

    __tablename__ = "component_lots"
    __table_args__ = (CheckConstraint("quantity_received > 0", name="lot_qty_positive"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lot_number: Mapped[str] = mapped_column(String(24), unique=True)
    component_type: Mapped[ComponentType] = mapped_column(enum_column(ComponentType, "lot_component_type"))
    supplier_name: Mapped[str] = mapped_column(String(120))
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"), index=True)
    manufactured_on: Mapped[date] = mapped_column(Date)
    received_at: Mapped[datetime]
    quantity_received: Mapped[int] = mapped_column(Integer)
    status: Mapped[LotStatus] = mapped_column(enum_column(LotStatus, "lot_status"))


class ComponentLotGenealogy(Base):
    """Material genealogy: ``input_lot`` material was consumed to build ``output_lot``.

    Example: SoC lot + PCB lot -> mainboard sub-assembly lot. Traversed with recursive CTEs.
    """

    __tablename__ = "component_lot_genealogy"
    __table_args__ = (
        CheckConstraint("input_lot_id <> output_lot_id", name="genealogy_no_self_reference"),
        CheckConstraint("quantity_used > 0", name="genealogy_qty_positive"),
    )

    input_lot_id: Mapped[int] = mapped_column(ForeignKey("component_lots.id", ondelete="RESTRICT"), primary_key=True)
    output_lot_id: Mapped[int] = mapped_column(
        ForeignKey("component_lots.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    quantity_used: Mapped[int] = mapped_column(Integer)


class DeviceComponent(Base):
    """Which component lot was installed in a device (one lot per component type)."""

    __tablename__ = "device_components"

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True)
    component_type: Mapped[ComponentType] = mapped_column(
        enum_column(ComponentType, "device_component_type"), primary_key=True
    )
    component_lot_id: Mapped[int] = mapped_column(ForeignKey("component_lots.id", ondelete="RESTRICT"), index=True)
    installed_at: Mapped[datetime]


class SerialAllocation(Base):
    """Block of serial numbers allocated to a partner/facility for a product model.

    A serial is ``<prefix>-<9 digit sequence>``; ``range_start``/``range_end`` bound the sequence.
    """

    __tablename__ = "serial_allocations"
    __table_args__ = (
        CheckConstraint("range_end >= range_start", name="serial_range_ordered"),
        Index("ix_serial_allocations_product_range", "product_model_id", "range_start", "range_end"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    allocation_code: Mapped[str] = mapped_column(String(24), unique=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("manufacturing_partners.id", ondelete="RESTRICT"), index=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"))
    work_order_id: Mapped[int | None] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"))
    product_model_id: Mapped[int] = mapped_column(ForeignKey("product_models.id", ondelete="RESTRICT"))
    range_start: Mapped[int] = mapped_column(BigInteger)
    range_end: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[AllocationStatus] = mapped_column(enum_column(AllocationStatus, "allocation_status"))
    allocated_at: Mapped[datetime]
    allocated_by: Mapped[str] = mapped_column(String(80))


class Shipment(CreatedAtMixin, Base):
    """Advance shipping notice (ASN) from a partner facility to a distribution centre."""

    __tablename__ = "shipments"
    __table_args__ = (Index("ix_shipments_facility_dispatched", "facility_id", "dispatched_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_number: Mapped[str] = mapped_column(String(24), unique=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id", ondelete="RESTRICT"))
    destination_code: Mapped[str] = mapped_column(String(16))
    carrier: Mapped[str] = mapped_column(String(60))
    status: Mapped[ShipmentStatus] = mapped_column(enum_column(ShipmentStatus, "shipment_status"))
    dispatched_at: Mapped[datetime | None]
    source_channel: Mapped[SourceChannel] = mapped_column(enum_column(SourceChannel, "shipment_source_channel"))

    lines: Mapped[list[ShipmentLine]] = relationship(back_populates="shipment")


class ShipmentLine(Base):
    """Quantity of one batch dispatched on a shipment."""

    __tablename__ = "shipment_lines"
    __table_args__ = (
        CheckConstraint("quantity_shipped > 0", name="shipped_qty_positive"),
        UniqueConstraint("shipment_id", "batch_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    work_order_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"), index=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("production_batches.id", ondelete="RESTRICT"), index=True)
    product_model_id: Mapped[int] = mapped_column(ForeignKey("product_models.id", ondelete="RESTRICT"))
    quantity_shipped: Mapped[int] = mapped_column(Integer)

    shipment: Mapped[Shipment] = relationship(back_populates="lines")
