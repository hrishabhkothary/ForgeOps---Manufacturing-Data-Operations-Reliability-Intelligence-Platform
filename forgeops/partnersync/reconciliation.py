"""Data reconciliation between partner-declared data and ForgeOps records.

Types (all computed from processed data, never from estimates):

PARTNER_VS_INTERNAL_PRODUCTION
    Partner-reported completed units per facility / line / work order / production day
    versus devices that reached PACKAGING=PASS in ForgeOps on that local day.
SERIAL_MANIFEST_VS_REGISTRY
    Serials declared in partner manifests versus the central device registry.
PRODUCTION_VS_SHIPMENT
    Units dispatched per batch (shipment notices) versus units completed in production.
EXPECTED_VS_RECEIVED_EVENTS
    Stage events expected per batch (7 per completed unit, stages-so-far + SCRAP for scrapped
    units, or 7 x the partner-reported quantity when that is higher) versus events received.

reconciliation % = matched keys / keys checked x 100.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit
from forgeops.common.errors import ValidationFailedError
from forgeops.common.numbering import next_run_number
from forgeops.common.timeutils import day_start, utcnow
from forgeops.db.enums import ReconOutcome, ReconRunStatus, ReconType, RecordType, SchemaStatus
from forgeops.db.models import (
    Facility,
    IntegrationSchema,
    ManufacturingPartner,
    ReconciliationItem,
    ReconciliationRun,
)
from forgeops.security.rbac import Permission, Principal

MAX_STORED_ITEMS = 5000

RECON_DESCRIPTIONS = {
    ReconType.PARTNER_VS_INTERNAL_PRODUCTION: "Partner-reported completed units vs units completed in ForgeOps "
    "(per facility / line / work order / local production day).",
    ReconType.SERIAL_MANIFEST_VS_REGISTRY: "Serial numbers declared in partner manifests vs the central device "
    "registry.",
    ReconType.PRODUCTION_VS_SHIPMENT: "Units dispatched in shipment notices vs units completed, per batch.",
    ReconType.EXPECTED_VS_RECEIVED_EVENTS: "Production stage events expected vs received, per batch.",
}


def classify_quantity(partner_value: float | None, internal_value: float | None) -> ReconOutcome:
    """Pure classification used for quantity comparisons."""
    if partner_value is None and internal_value is None:
        raise ValueError("at least one side must be present")
    if partner_value is None or partner_value == 0 and (internal_value or 0) > 0:
        return ReconOutcome.MISSING_PARTNER
    if internal_value is None or (internal_value == 0 and partner_value > 0):
        return ReconOutcome.MISSING_INTERNAL
    if partner_value == internal_value:
        return ReconOutcome.MATCHED
    return ReconOutcome.MISMATCHED


@dataclass
class ReconItem:
    key: str
    outcome: ReconOutcome
    partner_value: float | None
    internal_value: float | None
    facility_code: str | None
    details: dict[str, Any]


def _filters(
    alias_partner: str, alias_fac: str, partner_code: str | None, facility_code: str | None, params: dict[str, Any]
) -> str:
    sql = ""
    if partner_code:
        sql += f" AND {alias_partner}.partner_code = :partner_code"
        params["partner_code"] = partner_code
    if facility_code:
        sql += f" AND {alias_fac}.facility_code = :facility_code"
        params["facility_code"] = facility_code
    return sql


def _partner_vs_internal(
    session: Session, start: date, end: date, partner_code: str | None, facility_code: str | None
) -> list[ReconItem]:
    summary_partners = list(
        session.scalars(
            select(ManufacturingPartner.partner_code)
            .join(IntegrationSchema, IntegrationSchema.partner_id == ManufacturingPartner.id)
            .where(
                IntegrationSchema.record_type == RecordType.PRODUCTION_SUMMARY,
                IntegrationSchema.status.in_([SchemaStatus.ACTIVE, SchemaStatus.DEPRECATED]),
            )
            .distinct()
        )
    )
    if partner_code and partner_code not in summary_partners:
        raise ValidationFailedError(
            f"Partner {partner_code} does not send production summaries; use EXPECTED_VS_RECEIVED_EVENTS instead"
        )
    params: dict[str, Any] = {
        "start": start,
        "end": end,
        "start_ts": day_start(start) - timedelta(days=1),
        "end_ts": day_start(end) + timedelta(days=2),
        "partners": summary_partners,
        "as_of": utcnow(),
    }
    pf = _filters("p", "f", partner_code, facility_code, params)
    sql = text(f"""
        WITH partner_side AS (
            SELECT r.facility_code, r.line_code, r.work_order_number, r.production_date,
                   sum(r.reported_completed) AS partner_qty, sum(r.reported_scrap) AS partner_scrap,
                   count(*) AS report_rows
              FROM partner_production_reports r
              JOIN manufacturing_partners p ON p.id = r.partner_id
              JOIN facilities f ON f.id = r.facility_id
             WHERE r.production_date BETWEEN :start AND :end AND p.partner_code = ANY(:partners)
               AND r.received_at <= :as_of {pf}
             GROUP BY 1, 2, 3, 4
        ), internal_side AS (
            SELECT f.facility_code, l.line_code, wo.work_order_number,
                   (pe.event_timestamp AT TIME ZONE f.timezone)::date AS production_date,
                   count(DISTINCT pe.device_id) AS internal_qty
              FROM production_events pe
              JOIN production_lines l ON l.id = pe.production_line_id
              JOIN facilities f ON f.id = l.facility_id
              JOIN manufacturing_partners p ON p.id = f.partner_id
              JOIN production_batches b ON b.id = pe.batch_id
              JOIN work_orders wo ON wo.id = b.work_order_id
             WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS' AND pe.received_at <= :as_of
               AND pe.event_timestamp >= :start_ts AND pe.event_timestamp < :end_ts
               AND (pe.event_timestamp AT TIME ZONE f.timezone)::date BETWEEN :start AND :end
               AND p.partner_code = ANY(:partners) {pf}
             GROUP BY 1, 2, 3, 4
        )
        SELECT coalesce(ps.facility_code, i.facility_code) AS facility_code,
               coalesce(ps.line_code, i.line_code) AS line_code,
               coalesce(ps.work_order_number, i.work_order_number) AS work_order_number,
               coalesce(ps.production_date, i.production_date) AS production_date,
               ps.partner_qty, ps.partner_scrap, ps.report_rows, i.internal_qty
          FROM partner_side ps
          FULL OUTER JOIN internal_side i
            ON i.facility_code = ps.facility_code AND i.line_code = ps.line_code
           AND i.work_order_number = ps.work_order_number AND i.production_date = ps.production_date
         ORDER BY 4, 1, 2""")
    items = []
    for r in session.execute(sql, params).mappings():
        pv = float(r["partner_qty"]) if r["partner_qty"] is not None else None
        iv = float(r["internal_qty"]) if r["internal_qty"] is not None else None
        outcome = classify_quantity(pv, iv)
        items.append(
            ReconItem(
                key=f"{r['facility_code']}|{r['line_code']}|{r['work_order_number']}|{r['production_date']}",
                outcome=outcome,
                partner_value=pv,
                internal_value=iv,
                facility_code=r["facility_code"],
                details={
                    "production_date": str(r["production_date"]),
                    "partner_scrap": r["partner_scrap"],
                    "report_rows": r["report_rows"],
                },
            )
        )
    return items


def _manifest_vs_registry(
    session: Session, start: date, end: date, partner_code: str | None, facility_code: str | None
) -> list[ReconItem]:
    params: dict[str, Any] = {
        "start_ts": day_start(start),
        "end_ts": day_start(end) + timedelta(days=1),
        "as_of": utcnow(),
    }
    pf = " AND p.partner_code = :partner_code" if partner_code else ""
    if partner_code:
        params["partner_code"] = partner_code
    sql = text(f"""
        WITH manifest AS (
            SELECT m.serial_number, m.batch_number, p.partner_code,
                   count(*) OVER (PARTITION BY m.serial_number) AS manifest_count
              FROM partner_serial_manifests m
              JOIN manufacturing_partners p ON p.id = m.partner_id
             WHERE m.reported_at >= :start_ts AND m.reported_at < :end_ts AND m.reported_at <= :as_of {pf}
        ), registry AS (
            SELECT d.serial_number, b.batch_number, rp.partner_code, f.facility_code
              FROM devices d
              JOIN production_batches b ON b.id = d.batch_id
              JOIN production_lines l ON l.id = b.production_line_id
              JOIN facilities f ON f.id = l.facility_id
              JOIN manufacturing_partners rp ON rp.id = f.partner_id
             WHERE d.registered_at <= :as_of AND (b.batch_number IN (SELECT batch_number FROM manifest)
                OR d.serial_number IN (SELECT serial_number FROM manifest))
        )
        SELECT coalesce(m.serial_number, r.serial_number) AS serial_number,
               m.batch_number AS manifest_batch, m.partner_code AS manifest_partner, m.manifest_count,
               r.batch_number AS registry_batch, r.partner_code AS registry_partner, r.facility_code
          FROM manifest m FULL OUTER JOIN registry r ON r.serial_number = m.serial_number
         ORDER BY 1""")
    items, seen = [], set()
    for r in session.execute(sql, params).mappings():
        if facility_code and r["facility_code"] not in (facility_code, None):
            continue
        key = f"{r['serial_number']}|{r['manifest_batch'] or '-'}"
        if key in seen:
            continue
        seen.add(key)
        if r["manifest_batch"] is None:
            outcome = ReconOutcome.MISSING_PARTNER
        elif r["registry_batch"] is None:
            outcome = ReconOutcome.MISSING_INTERNAL
        elif (r["manifest_count"] or 0) > 1:
            outcome = ReconOutcome.DUPLICATE
        elif r["registry_batch"] != r["manifest_batch"]:
            outcome = ReconOutcome.MISMATCHED
        else:
            outcome = ReconOutcome.MATCHED
        items.append(
            ReconItem(
                key=key,
                outcome=outcome,
                partner_value=None,
                internal_value=None,
                facility_code=r["facility_code"],
                details={
                    "serial_number": r["serial_number"],
                    "manifest_batch": r["manifest_batch"],
                    "manifest_partner": r["manifest_partner"],
                    "registry_batch": r["registry_batch"],
                    "registry_partner": r["registry_partner"],
                },
            )
        )
    return items


def _production_vs_shipment(
    session: Session, start: date, end: date, partner_code: str | None, facility_code: str | None
) -> list[ReconItem]:
    params: dict[str, Any] = {
        "start_ts": day_start(start),
        "end_ts": day_start(end) + timedelta(days=1),
        "as_of": utcnow(),
    }
    pf = _filters("p", "f", partner_code, facility_code, params)
    sql = text(f"""
        WITH shipped AS (
            SELECT sl.batch_id, sum(sl.quantity_shipped) AS shipped_qty,
                   string_agg(DISTINCT s.shipment_number, ', ') AS shipments
              FROM shipment_lines sl
              JOIN shipments s ON s.id = sl.shipment_id
             WHERE s.dispatched_at >= :start_ts AND s.dispatched_at < :end_ts AND s.dispatched_at <= :as_of
               AND sl.batch_id IS NOT NULL
             GROUP BY sl.batch_id
        )
        SELECT b.batch_number, f.facility_code, wo.work_order_number, b.planned_quantity, b.completed_quantity,
               b.scrap_quantity, sh.shipped_qty, sh.shipments,
               (SELECT count(*) FROM devices d WHERE d.batch_id = b.id AND d.status IN ('PASSED', 'SHIPPED'))
                   AS good_devices
          FROM shipped sh
          JOIN production_batches b ON b.id = sh.batch_id
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          JOIN manufacturing_partners p ON p.id = f.partner_id
          JOIN work_orders wo ON wo.id = b.work_order_id
         WHERE TRUE {pf}
         ORDER BY b.batch_number""")
    items = []
    for r in session.execute(sql, params).mappings():
        shipped, completed = float(r["shipped_qty"]), float(r["completed_quantity"])
        outcome = ReconOutcome.MATCHED if shipped == completed else ReconOutcome.MISMATCHED
        if completed == 0 and shipped > 0:
            outcome = ReconOutcome.MISSING_INTERNAL
        items.append(
            ReconItem(
                key=r["batch_number"],
                outcome=outcome,
                partner_value=shipped,
                internal_value=completed,
                facility_code=r["facility_code"],
                details={
                    "work_order": r["work_order_number"],
                    "shipments": r["shipments"],
                    "planned": r["planned_quantity"],
                    "scrap": r["scrap_quantity"],
                    "good_devices": r["good_devices"],
                    "direction": "OVER_SHIPPED"
                    if shipped > completed
                    else ("UNDER_SHIPPED" if shipped < completed else "BALANCED"),
                },
            )
        )
    return items


def _expected_vs_received(
    session: Session, start: date, end: date, partner_code: str | None, facility_code: str | None
) -> list[ReconItem]:
    as_of = utcnow()
    today = as_of.date()
    params: dict[str, Any] = {"start": start, "end": min(end, today - timedelta(days=1)), "as_of": as_of}
    pf = _filters("p", "f", partner_code, facility_code, params)
    sql = text(f"""
        WITH scope AS (
            SELECT b.id, b.batch_number, b.status, b.production_date, b.planned_quantity, f.facility_code,
                   l.line_code, wo.work_order_number, p.id AS partner_id
              FROM production_batches b
              JOIN production_lines l ON l.id = b.production_line_id
              JOIN facilities f ON f.id = l.facility_id
              JOIN manufacturing_partners p ON p.id = f.partner_id
              JOIN work_orders wo ON wo.id = b.work_order_id
             WHERE b.production_date BETWEEN :start AND :end {pf}
        ), per_device AS (
            SELECT pe.batch_id, pe.device_id,
                   count(DISTINCT pe.event_type) FILTER (WHERE pe.event_type <> 'SCRAP') AS stages,
                   bool_or(pe.event_type = 'SCRAP') AS scrapped,
                   count(*) AS raw_events
              FROM production_events pe
             WHERE pe.batch_id IN (SELECT id FROM scope) AND pe.received_at <= :as_of
             GROUP BY pe.batch_id, pe.device_id
        ), per_batch AS (
            SELECT batch_id, count(*) AS devices,
                   sum(CASE WHEN scrapped THEN stages + 1 ELSE 7 END) AS expected_from_devices,
                   sum(stages + CASE WHEN scrapped THEN 1 ELSE 0 END) AS received_distinct,
                   sum(raw_events) AS received_raw
              FROM per_device GROUP BY batch_id
        ), reported AS (
            SELECT r.partner_id, r.line_code, r.work_order_number, r.production_date,
                   sum(r.reported_completed) AS reported_completed, sum(r.reported_scrap) AS reported_scrap
              FROM partner_production_reports r
             WHERE r.received_at <= :as_of
             GROUP BY 1, 2, 3, 4
        )
        SELECT s.batch_number, s.facility_code, s.line_code, s.work_order_number, s.production_date, s.status,
               coalesce(pb.devices, 0) AS devices, coalesce(pb.expected_from_devices, 0) AS expected_from_devices,
               coalesce(rp.reported_completed, 0) AS reported_completed,
               coalesce(pb.received_distinct, 0) AS received, coalesce(pb.received_raw, 0) AS received_raw
          FROM scope s
          LEFT JOIN per_batch pb ON pb.batch_id = s.id
          LEFT JOIN reported rp ON rp.partner_id = s.partner_id AND rp.line_code = s.line_code
                               AND rp.work_order_number = s.work_order_number
                               AND rp.production_date = s.production_date
         WHERE coalesce(pb.devices, 0) > 0 OR coalesce(rp.reported_completed, 0) > 0
         ORDER BY s.production_date, s.batch_number""")
    items = []
    for r in session.execute(sql, params).mappings():
        expected = max(int(r["expected_from_devices"]), int(r["reported_completed"]) * 7)
        received = int(r["received"])
        if int(r["received_raw"]) > received:
            outcome = ReconOutcome.DUPLICATE
        elif received >= expected:
            outcome = ReconOutcome.MATCHED
        else:
            outcome = ReconOutcome.MISSING_INTERNAL
        items.append(
            ReconItem(
                key=r["batch_number"],
                outcome=outcome,
                partner_value=float(expected),
                internal_value=float(received),
                facility_code=r["facility_code"],
                details={
                    "production_date": str(r["production_date"]),
                    "line": r["line_code"],
                    "work_order": r["work_order_number"],
                    "devices_seen": r["devices"],
                    "partner_reported_units": r["reported_completed"],
                    "raw_events": r["received_raw"],
                    "missing_events": max(0, expected - received),
                    "duplicate_events": int(r["received_raw"]) - received,
                },
            )
        )
    return items


RUNNERS = {
    ReconType.PARTNER_VS_INTERNAL_PRODUCTION: _partner_vs_internal,
    ReconType.SERIAL_MANIFEST_VS_REGISTRY: _manifest_vs_registry,
    ReconType.PRODUCTION_VS_SHIPMENT: _production_vs_shipment,
    ReconType.EXPECTED_VS_RECEIVED_EVENTS: _expected_vs_received,
}


def compute(
    session: Session,
    recon_type: ReconType,
    start: date,
    end: date,
    *,
    partner_code: str | None = None,
    facility_code: str | None = None,
) -> dict[str, Any]:
    """Run a reconciliation without persisting it (read-only; used by ResolveIQ previews)."""
    if end < start:
        raise ValidationFailedError("period_end must not be before period_start")
    if (end - start).days > 92:
        raise ValidationFailedError("Reconciliation period is limited to 92 days")
    items = RUNNERS[recon_type](session, start, end, partner_code, facility_code)
    counts = {o: sum(1 for i in items if i.outcome == o) for o in ReconOutcome}
    total = len(items)
    matched = counts[ReconOutcome.MATCHED]
    pct = round(100.0 * matched / total, 2) if total else 100.0
    partner_total = sum(i.partner_value or 0 for i in items)
    internal_total = sum(i.internal_value or 0 for i in items)
    return {
        "recon_type": recon_type.value,
        "description": RECON_DESCRIPTIONS[recon_type],
        "period_start": start,
        "period_end": end,
        "partner_code": partner_code,
        "facility_code": facility_code,
        "total_checked": total,
        "matched": matched,
        "missing": counts[ReconOutcome.MISSING_INTERNAL] + counts[ReconOutcome.MISSING_PARTNER],
        "missing_internal": counts[ReconOutcome.MISSING_INTERNAL],
        "missing_partner": counts[ReconOutcome.MISSING_PARTNER],
        "duplicate": counts[ReconOutcome.DUPLICATE],
        "mismatched": counts[ReconOutcome.MISMATCHED],
        "reconciliation_pct": pct,
        "partner_value_total": partner_total,
        "internal_value_total": internal_total,
        "exceptions": [i.__dict__ | {"outcome": i.outcome.value} for i in items if i.outcome != ReconOutcome.MATCHED],
    }


def run_reconciliation(
    session: Session,
    actor: Principal,
    recon_type: ReconType,
    start: date,
    end: date,
    *,
    partner_code: str | None = None,
    facility_code: str | None = None,
) -> ReconciliationRun:
    actor.require(Permission.RECONCILIATION_RUN)
    result = compute(session, recon_type, start, end, partner_code=partner_code, facility_code=facility_code)
    partner_id = (
        session.scalar(select(ManufacturingPartner.id).where(ManufacturingPartner.partner_code == partner_code))
        if partner_code
        else None
    )
    facility_map = {code: fid for fid, code in session.execute(select(Facility.id, Facility.facility_code))}
    run = ReconciliationRun(
        run_uid=next_run_number(session, "REC"),
        recon_type=recon_type,
        partner_id=partner_id,
        facility_id=facility_map.get(facility_code) if facility_code else None,
        period_start=start,
        period_end=end,
        total_checked=result["total_checked"],
        matched=result["matched"],
        missing=result["missing"],
        duplicate=result["duplicate"],
        mismatched=result["mismatched"],
        reconciliation_pct=Decimal(str(result["reconciliation_pct"])),
        status=ReconRunStatus.COMPLETED,
        executed_by=actor.username,
        executed_at=utcnow(),
        parameters={"partner_code": partner_code, "facility_code": facility_code},
        summary={
            k: result[k]
            for k in (
                "missing_internal",
                "missing_partner",
                "partner_value_total",
                "internal_value_total",
                "description",
            )
        },
    )
    session.add(run)
    session.flush()
    for item in result["exceptions"][:MAX_STORED_ITEMS]:
        pv, iv = item["partner_value"], item["internal_value"]
        session.add(
            ReconciliationItem(
                run_id=run.id,
                item_key=item["key"][:160],
                outcome=ReconOutcome(item["outcome"]),
                partner_value=Decimal(str(pv)) if pv is not None else None,
                internal_value=Decimal(str(iv)) if iv is not None else None,
                difference=Decimal(str((pv or 0) - (iv or 0))) if pv is not None or iv is not None else None,
                facility_id=facility_map.get(item["facility_code"]),
                details=item["details"],
            )
        )
    record_audit(
        session,
        actor=actor,
        action="reconciliation.run",
        entity_type="reconciliation_run",
        entity_id=run.run_uid,
        details={
            "type": recon_type.value,
            "pct": result["reconciliation_pct"],
            "checked": result["total_checked"],
            "partner": partner_code,
            "facility": facility_code,
        },
    )
    return run
