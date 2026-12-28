"""Reference checks, business rules and idempotent application of canonical records.

Writes are insert-only for facts (events, manifests, shipments). An incoming record
that conflicts with an existing *valid* record is never applied over it - it is
rejected as a DUPLICATE_CONFLICT and sent to the dead-letter queue for review.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.db.enums import (
    STAGE_SEQUENCE,
    BatchStatus,
    DeviceStatus,
    EventResult,
    EventType,
    FailureCategory,
    RecordType,
    ShipmentStatus,
    SourceChannel,
)
from forgeops.db.models import (
    Device,
    PartnerProductionReport,
    PartnerSerialManifest,
    ProductionBatch,
    ProductionEvent,
    Shipment,
    ShipmentLine,
)
from forgeops.partnersync.masterdata import MasterData
from forgeops.partnersync.schema_registry import RecordError

MAX_FUTURE_SKEW = timedelta(minutes=10)
MAX_EVENT_AGE = timedelta(days=45)


@dataclass
class ApplyError(Exception):
    code: str
    category: FailureCategory
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    retryable: bool = False

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass
class ApplyResult:
    entity_type: str
    entity_id: int | None
    duplicate: bool = False


# ----------------------------------------------------------------------------- validation
def reference_errors(md: MasterData, record_type: RecordType, c: dict[str, Any]) -> list[RecordError]:
    errs: list[RecordError] = []
    partner_id = md.partners.get(c.get("partner_code", ""))
    if partner_id is None:
        return [RecordError("REFERENCE_NOT_FOUND", "partner_code", "Unknown partner", c.get("partner_code"))]

    def ref(code: str, fld: str, msg: str, observed: Any) -> None:
        errs.append(RecordError(code, fld, msg, None if observed is None else str(observed)))

    fac = md.facilities.get(c.get("facility_code", "")) if "facility_code" in c else None
    if "facility_code" in c:
        if fac is None:
            ref("REFERENCE_NOT_FOUND", "facility_code", "Unknown facility", c["facility_code"])
        elif fac.partner_id != partner_id:
            ref("REFERENCE_MISMATCH", "facility_code", "Facility belongs to another partner", c["facility_code"])
    if "line_code" in c:
        line = md.lines.get(c["line_code"])
        if line is None:
            ref("REFERENCE_NOT_FOUND", "line_code", "Unknown production line", c["line_code"])
        elif fac is not None and line.facility_id != fac.id:
            ref("REFERENCE_MISMATCH", "line_code", "Line does not belong to the facility", c["line_code"])
    wo = md.work_orders.get(c.get("work_order_number", "")) if "work_order_number" in c else None
    if "work_order_number" in c:
        if wo is None:
            ref("REFERENCE_NOT_FOUND", "work_order_number", "Unknown work order", c["work_order_number"])
        elif wo.partner_id != partner_id:
            ref(
                "REFERENCE_MISMATCH",
                "work_order_number",
                "Work order belongs to another partner",
                c["work_order_number"],
            )
        elif fac is not None and wo.facility_id != fac.id:
            ref(
                "REFERENCE_MISMATCH",
                "work_order_number",
                "Work order belongs to another facility",
                c["work_order_number"],
            )
    if "batch_number" in c:
        batch = md.batches.get(c["batch_number"])
        if batch is None:
            ref("REFERENCE_NOT_FOUND", "batch_number", "Unknown production batch", c["batch_number"])
        else:
            if wo is not None and batch.work_order_id != wo.id:
                ref("REFERENCE_MISMATCH", "batch_number", "Batch belongs to another work order", c["batch_number"])
            line = md.lines.get(c.get("line_code", ""))
            if record_type == RecordType.PRODUCTION_EVENT and line is not None and batch.line_id != line.id:
                ref("REFERENCE_MISMATCH", "batch_number", "Batch runs on another production line", c["batch_number"])
    if "sku" in c:
        product = md.products.get(c["sku"])
        if product is None:
            ref("REFERENCE_NOT_FOUND", "sku", "Unknown product SKU", c["sku"])
        elif wo is not None and wo.product_model_id != product.id:
            ref("REFERENCE_MISMATCH", "sku", "SKU differs from the work order's product", c["sku"])
        elif "serial_number" in c and not str(c["serial_number"]).startswith(product.serial_prefix + "-"):
            ref(
                "SERIAL_FORMAT_INVALID",
                "serial_number",
                f"Serial must start with '{product.serial_prefix}-'",
                c["serial_number"],
            )
    return errs


def business_rule_errors(record_type: RecordType, c: dict[str, Any], now: datetime) -> list[RecordError]:
    errs: list[RecordError] = []
    if record_type == RecordType.PRODUCTION_EVENT:
        ts: datetime = c["event_timestamp"]
        if ts > now + MAX_FUTURE_SKEW:
            errs.append(
                RecordError(
                    "INVALID_TIMESTAMP",
                    "event_timestamp",
                    "Event timestamp is in the future (beyond 10 min clock tolerance)",
                    ts.isoformat(),
                )
            )
        if ts < now - MAX_EVENT_AGE:
            errs.append(
                RecordError("INVALID_TIMESTAMP", "event_timestamp", "Event is older than 45 days", ts.isoformat())
            )
        if c["stage"] == EventType.FIRMWARE_FLASH.value and not c.get("firmware_version"):
            errs.append(
                RecordError(
                    "MISSING_REQUIRED_FIELD",
                    "firmware_version",
                    "FIRMWARE_FLASH events must carry the firmware version",
                )
            )
    elif record_type == RecordType.PRODUCTION_SUMMARY:
        for fld in ("completed_qty", "scrap_qty"):
            v = c.get(fld)
            if v is not None and v < 0:
                errs.append(RecordError("NEGATIVE_QUANTITY", fld, "Quantity cannot be negative", str(v)))
        if c["production_date"] > now.date():
            errs.append(
                RecordError(
                    "INVALID_TIMESTAMP",
                    "production_date",
                    "Production date is in the future",
                    str(c["production_date"]),
                )
            )
    elif record_type == RecordType.SHIPMENT_NOTICE:
        if not c["lines"]:
            errs.append(RecordError("MISSING_REQUIRED_FIELD", "lines", "Shipment notice has no lines"))
        for i, line in enumerate(c["lines"]):
            qty = line.get("quantity") if isinstance(line, dict) else None
            if not isinstance(qty, int) or qty <= 0:
                errs.append(
                    RecordError(
                        "NEGATIVE_QUANTITY",
                        f"lines[{i}].quantity",
                        "Shipment line quantity must be a positive integer",
                        str(qty),
                    )
                )
    return errs


# ----------------------------------------------------------------------------- application
def apply_record(
    session: Session,
    md: MasterData,
    record_type: RecordType,
    c: dict[str, Any],
    *,
    channel: SourceChannel,
    ingestion_record_id: int | None,
    received_at: datetime,
) -> ApplyResult:
    if record_type == RecordType.PRODUCTION_EVENT:
        return _apply_event(session, md, c, channel, ingestion_record_id, received_at)
    if record_type == RecordType.PRODUCTION_SUMMARY:
        return _apply_summary(session, md, c, ingestion_record_id, received_at)
    if record_type == RecordType.SERIAL_MANIFEST:
        return _apply_manifest(session, md, c, ingestion_record_id)
    if record_type == RecordType.SHIPMENT_NOTICE:
        return _apply_shipment(session, md, c, channel)
    raise ApplyError("UNSUPPORTED_RECORD_TYPE", FailureCategory.PROCESSING_ERROR, f"{record_type} not supported")


def _apply_event(
    session: Session,
    md: MasterData,
    c: dict[str, Any],
    channel: SourceChannel,
    ingestion_record_id: int | None,
    received_at: datetime,
) -> ApplyResult:
    batch_ref = md.batches[c["batch_number"]]
    line_ref = md.lines[c["line_code"]]
    product = md.products[c["sku"]]
    stage = EventType(c["stage"])
    result = EventResult(c["result"])

    existing_event = session.execute(
        select(
            ProductionEvent.id, ProductionEvent.device_id, ProductionEvent.event_type, ProductionEvent.event_timestamp
        ).where(ProductionEvent.event_uid == c["event_uid"])
    ).first()
    device = session.scalar(select(Device).where(Device.serial_number == c["serial_number"]).with_for_update())
    if device is not None and device.batch_id != batch_ref.id:
        owner = session.get(ProductionBatch, device.batch_id)
        raise ApplyError(
            "SERIAL_ALREADY_REGISTERED",
            FailureCategory.DUPLICATE_CONFLICT,
            f"Serial {c['serial_number']} is already registered to batch {owner.batch_number if owner else '?'}",
            details={
                "serial_number": c["serial_number"],
                "registered_batch": owner.batch_number if owner else None,
                "incoming_batch": c["batch_number"],
            },
        )
    if existing_event is not None:
        same = (
            device is not None
            and existing_event.device_id == device.id
            and existing_event.event_type == stage
            and existing_event.event_timestamp == c["event_timestamp"]
        )
        if same:
            return ApplyResult("production_event", existing_event.id, duplicate=True)
        raise ApplyError(
            "EVENT_UID_CONFLICT",
            FailureCategory.DUPLICATE_CONFLICT,
            f"Event id {c['event_uid']} was already received with different content",
            details={"event_uid": c["event_uid"], "existing_event_id": existing_event.id},
        )

    batch = session.get(ProductionBatch, batch_ref.id, with_for_update=True)
    if device is None:
        device = Device(
            serial_number=c["serial_number"],
            product_model_id=product.id,
            batch_id=batch.id,
            status=DeviceStatus.IN_PRODUCTION,
            registered_at=received_at,
        )
        session.add(device)
        session.flush()

    event = ProductionEvent(
        event_uid=c["event_uid"],
        event_type=stage,
        stage_sequence=STAGE_SEQUENCE[stage],
        device_id=device.id,
        batch_id=batch.id,
        production_line_id=line_ref.id,
        station_code=c["station_code"],
        result=result,
        firmware_version=c.get("firmware_version"),
        event_timestamp=c["event_timestamp"],
        received_at=received_at,
        source_channel=channel,
        ingestion_record_id=ingestion_record_id,
        attributes={},
    )
    session.add(event)

    # Device and batch progress (counters only move forward).
    if stage == EventType.FIRMWARE_FLASH and c.get("firmware_version"):
        device.firmware_version = c["firmware_version"]
    if stage == EventType.SCRAP:
        if device.status != DeviceStatus.SCRAPPED:
            batch.scrap_quantity += 1
        device.status = DeviceStatus.SCRAPPED
    elif stage == EventType.PACKAGING and result == EventResult.PASS:
        if device.status not in (DeviceStatus.PASSED, DeviceStatus.SHIPPED):
            batch.completed_quantity += 1
            device.status = DeviceStatus.PASSED
            device.completed_at = c["event_timestamp"]
    elif result == EventResult.FAIL and device.status == DeviceStatus.IN_PRODUCTION:
        device.status = DeviceStatus.FAILED
    if batch.status == BatchStatus.PLANNED:
        batch.status = BatchStatus.IN_PROGRESS
    if batch.started_at is None or c["event_timestamp"] < batch.started_at:
        batch.started_at = c["event_timestamp"]
    session.flush()
    return ApplyResult("production_event", event.id)


def _apply_summary(
    session: Session, md: MasterData, c: dict[str, Any], ingestion_record_id: int | None, received_at: datetime
) -> ApplyResult:
    partner_id = md.partners[c["partner_code"]]
    shift = (c.get("shift") or "ALL")[:3]
    existing = session.scalar(
        select(PartnerProductionReport).where(
            PartnerProductionReport.partner_id == partner_id,
            PartnerProductionReport.line_code == c["line_code"],
            PartnerProductionReport.work_order_number == c["work_order_number"],
            PartnerProductionReport.production_date == c["production_date"],
            PartnerProductionReport.shift == shift,
        )
    )
    if existing is not None:
        if existing.reported_completed == c["completed_qty"] and existing.reported_scrap == (c.get("scrap_qty") or 0):
            return ApplyResult("partner_production_report", existing.id, duplicate=True)
        raise ApplyError(
            "SUMMARY_CONFLICT",
            FailureCategory.DUPLICATE_CONFLICT,
            "A different production total was already reported for this line/work order/date - the "
            "original is kept; review the correction before applying it",
            details={"existing_completed": existing.reported_completed, "incoming_completed": c["completed_qty"]},
        )
    fac = md.facilities[c["facility_code"]]
    report = PartnerProductionReport(
        partner_id=partner_id,
        facility_code=c["facility_code"],
        line_code=c["line_code"],
        work_order_number=c["work_order_number"],
        production_date=c["production_date"],
        shift=shift,
        reported_completed=c["completed_qty"],
        reported_scrap=c.get("scrap_qty") or 0,
        facility_id=fac.id,
        production_line_id=md.lines[c["line_code"]].id,
        work_order_id=md.work_orders[c["work_order_number"]].id,
        ingestion_record_id=ingestion_record_id,
        received_at=received_at,
    )
    session.add(report)
    session.flush()
    return ApplyResult("partner_production_report", report.id)


def _apply_manifest(
    session: Session, md: MasterData, c: dict[str, Any], ingestion_record_id: int | None
) -> ApplyResult:
    partner_id = md.partners[c["partner_code"]]
    existing = session.scalar(
        select(PartnerSerialManifest.id).where(
            PartnerSerialManifest.partner_id == partner_id,
            PartnerSerialManifest.serial_number == c["serial_number"],
            PartnerSerialManifest.batch_number == c["batch_number"],
        )
    )
    if existing is not None:
        return ApplyResult("partner_serial_manifest", existing, duplicate=True)
    row = PartnerSerialManifest(
        partner_id=partner_id,
        batch_number=c["batch_number"],
        work_order_number=c["work_order_number"],
        serial_number=c["serial_number"],
        reported_at=c["reported_at"],
        ingestion_record_id=ingestion_record_id,
    )
    session.add(row)
    session.flush()
    return ApplyResult("partner_serial_manifest", row.id)


def _apply_shipment(session: Session, md: MasterData, c: dict[str, Any], channel: SourceChannel) -> ApplyResult:
    existing = session.scalar(select(Shipment).where(Shipment.shipment_number == c["shipment_number"]))
    if existing is not None:
        return ApplyResult("shipment", existing.id, duplicate=True)
    fac = md.facilities[c["facility_code"]]
    lines = []
    for i, raw in enumerate(c["lines"]):
        wo = md.work_orders.get(str(raw.get("work_order_number", "")))
        batch = md.batches.get(str(raw.get("batch_number", ""))) if raw.get("batch_number") else None
        product = md.products.get(str(raw.get("sku", "")))
        if wo is None or product is None or (raw.get("batch_number") and batch is None):
            raise ApplyError(
                "REFERENCE_NOT_FOUND",
                FailureCategory.REFERENTIAL_INTEGRITY,
                f"Shipment line {i} references an unknown work order, batch or SKU",
                details={"line": raw},
            )
        lines.append((wo, batch, product, int(raw["quantity"])))
    shipment = Shipment(
        shipment_number=c["shipment_number"],
        facility_id=fac.id,
        destination_code=c["destination_code"],
        carrier=c["carrier"],
        status=ShipmentStatus.DISPATCHED,
        dispatched_at=c["dispatched_at"],
        source_channel=channel,
        created_at=c["dispatched_at"],
    )
    session.add(shipment)
    session.flush()
    for wo, batch, product, qty in lines:
        session.add(
            ShipmentLine(
                shipment_id=shipment.id,
                work_order_id=wo.id,
                batch_id=batch.id if batch else None,
                product_model_id=product.id,
                quantity_shipped=qty,
            )
        )
        if batch is not None:
            devices = list(
                session.scalars(
                    select(Device)
                    .where(
                        Device.batch_id == batch.id, Device.status == DeviceStatus.PASSED, Device.shipment_id.is_(None)
                    )
                    .order_by(Device.id)
                    .limit(qty)
                )
            )
            for d in devices:
                d.status = DeviceStatus.SHIPPED
                d.shipment_id = shipment.id
    session.flush()
    return ApplyResult("shipment", shipment.id)
