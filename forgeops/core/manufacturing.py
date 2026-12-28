"""Manufacturing data explorer: master data, work orders, batches, devices, events, traceability."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from forgeops.common.errors import NotFoundError
from forgeops.common.timeutils import day_end, day_start
from forgeops.db.enums import PRODUCTION_STAGES
from forgeops.security.rbac import Principal


def _scope(principal: Principal, params: dict[str, Any], alias: str = "f") -> str:
    if principal.partner_scope is None:
        return ""
    params["scope_partner"] = principal.partner_scope
    return f" AND {alias}.partner_id = :scope_partner"


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(r) for r in session.execute(text(sql), params).mappings()]


def partners(session: Session, principal: Principal) -> list[dict[str, Any]]:
    params: dict[str, Any] = {}
    scope = " AND p.id = :scope_partner" if principal.partner_scope is not None else ""
    if scope:
        params["scope_partner"] = principal.partner_scope
    return _rows(
        session,
        f"""
        SELECT p.partner_code, p.name, p.partner_type, p.status, p.primary_integration_method, r.code AS region,
               p.onboarded_on, count(DISTINCT f.id) AS facilities, count(DISTINCT i.id) AS integrations
          FROM manufacturing_partners p
          JOIN regions r ON r.id = p.region_id
          LEFT JOIN facilities f ON f.partner_id = p.id
          LEFT JOIN partner_integrations i ON i.partner_id = p.id
         WHERE TRUE {scope}
         GROUP BY p.id, r.code ORDER BY p.partner_code""",
        params,
    )


def facilities(session: Session, principal: Principal) -> list[dict[str, Any]]:
    params: dict[str, Any] = {}
    return _rows(
        session,
        f"""
        SELECT f.facility_code, f.name, p.partner_code, r.code AS region, f.country, f.city, f.timezone, f.status,
               f.daily_capacity_units, count(l.id) AS lines,
               count(l.id) FILTER (WHERE l.status = 'RUNNING') AS running_lines
          FROM facilities f
          JOIN manufacturing_partners p ON p.id = f.partner_id
          JOIN regions r ON r.id = f.region_id
          LEFT JOIN production_lines l ON l.facility_id = f.id
         WHERE TRUE {_scope(principal, params)}
         GROUP BY f.id, p.partner_code, r.code ORDER BY f.facility_code""",
        params,
    )


def lines(session: Session, principal: Principal, facility_code: str | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"facility": facility_code}
    return _rows(
        session,
        f"""
        SELECT l.line_code, l.name, f.facility_code, l.line_type, l.status, l.design_capacity_per_hour
          FROM production_lines l JOIN facilities f ON f.id = l.facility_id
         WHERE (CAST(:facility AS text) IS NULL OR f.facility_code = :facility) {_scope(principal, params)}
         ORDER BY l.line_code""",
        params,
    )


def products(session: Session) -> list[dict[str, Any]]:
    return _rows(
        session,
        """
        SELECT pm.sku, pm.name, pm.product_family, pm.serial_prefix, pm.status,
               string_agg(fr.version || ' (' || fr.status || ')', ', ' ORDER BY fr.released_at) AS firmware
          FROM product_models pm LEFT JOIN firmware_releases fr ON fr.product_model_id = pm.id
         GROUP BY pm.id ORDER BY pm.sku""",
        {},
    )


def work_orders(
    session: Session,
    principal: Principal,
    *,
    facility_code: str | None = None,
    status: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"facility": facility_code, "status": status, "limit": min(limit, 1000)}
    return _rows(
        session,
        f"""
        SELECT wo.work_order_number, p.partner_code, f.facility_code, pm.sku, wo.planned_quantity, wo.status,
               wo.planned_start, wo.planned_end, count(b.id) AS batches,
               coalesce(sum(b.completed_quantity), 0) AS completed, coalesce(sum(b.scrap_quantity), 0) AS scrapped
          FROM work_orders wo
          JOIN facilities f ON f.id = wo.facility_id
          JOIN manufacturing_partners p ON p.id = wo.partner_id
          JOIN product_models pm ON pm.id = wo.product_model_id
          LEFT JOIN production_batches b ON b.work_order_id = wo.id
         WHERE (CAST(:facility AS text) IS NULL OR f.facility_code = :facility)
           AND (CAST(:status AS text) IS NULL OR wo.status = :status) {_scope(principal, params)}
         GROUP BY wo.id, p.partner_code, f.facility_code, pm.sku
         ORDER BY wo.planned_start DESC, wo.work_order_number LIMIT :limit""",
        params,
    )


def batches(
    session: Session,
    principal: Principal,
    *,
    facility_code: str | None = None,
    line_code: str | None = None,
    status: str | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int = 300,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "facility": facility_code,
        "line": line_code,
        "status": status,
        "start": start,
        "end": end,
        "limit": min(limit, 2000),
    }
    return _rows(
        session,
        f"""
        SELECT b.batch_number, b.production_date, f.facility_code, l.line_code, wo.work_order_number, pm.sku,
               b.shift, b.status, b.planned_quantity, b.completed_quantity, b.scrap_quantity,
               (SELECT count(*) FROM devices d WHERE d.batch_id = b.id) AS devices,
               (SELECT count(*) FROM production_events pe WHERE pe.batch_id = b.id) AS events,
               b.started_at, b.completed_at
          FROM production_batches b
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          JOIN work_orders wo ON wo.id = b.work_order_id
          JOIN product_models pm ON pm.id = wo.product_model_id
         WHERE (CAST(:facility AS text) IS NULL OR f.facility_code = :facility)
           AND (CAST(:line AS text) IS NULL OR l.line_code = :line)
           AND (CAST(:status AS text) IS NULL OR b.status = :status)
           AND (CAST(:start AS date) IS NULL OR b.production_date >= :start)
           AND (CAST(:end AS date) IS NULL OR b.production_date <= :end) {_scope(principal, params)}
         ORDER BY b.production_date DESC, b.batch_number LIMIT :limit""",
        params,
    )


def batch_detail(session: Session, principal: Principal, batch_number: str) -> dict[str, Any]:
    params: dict[str, Any] = {"batch": batch_number}
    rows = _rows(
        session,
        f"""
        SELECT b.id, b.batch_number, b.production_date, b.shift, b.status, b.planned_quantity, b.completed_quantity,
               b.scrap_quantity, b.started_at, b.completed_at, l.line_code, f.facility_code, f.timezone,
               p.partner_code, wo.work_order_number, wo.status AS work_order_status, pm.sku, pm.name AS product
          FROM production_batches b
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          JOIN manufacturing_partners p ON p.id = f.partner_id
          JOIN work_orders wo ON wo.id = b.work_order_id
          JOIN product_models pm ON pm.id = wo.product_model_id
         WHERE b.batch_number = :batch {_scope(principal, params)}""",
        params,
    )
    if not rows:
        raise NotFoundError(f"Batch {batch_number} not found")
    batch = rows[0]
    bid = {"bid": batch.pop("id")}
    stages = _rows(
        session,
        """
        SELECT event_type, count(*) AS events, count(DISTINCT device_id) AS devices,
               count(*) FILTER (WHERE result = 'FAIL') AS failures, min(event_timestamp) AS first_at,
               max(event_timestamp) AS last_at
          FROM production_events WHERE batch_id = :bid GROUP BY event_type ORDER BY min(stage_sequence)""",
        bid,
    )
    statuses = _rows(
        session,
        "SELECT status, count(*) AS devices FROM devices WHERE batch_id = :bid GROUP BY status ORDER BY status",
        bid,
    )
    shipments = _rows(
        session,
        """
        SELECT s.shipment_number, s.destination_code, s.carrier, s.status, s.dispatched_at, sl.quantity_shipped
          FROM shipment_lines sl JOIN shipments s ON s.id = sl.shipment_id WHERE sl.batch_id = :bid""",
        bid,
    )
    devices = sum(r["devices"] for r in statuses)
    completeness = (
        session.execute(
            text("""
        WITH per_device AS (
            SELECT device_id, count(DISTINCT event_type) FILTER (WHERE event_type <> 'SCRAP') AS stages,
                   bool_or(event_type = 'SCRAP') AS scrapped, count(*) AS raw_events
              FROM production_events WHERE batch_id = :bid GROUP BY device_id)
        SELECT coalesce(sum(CASE WHEN scrapped THEN stages + 1 ELSE 7 END), 0) AS expected_from_devices,
               coalesce(sum(stages + CASE WHEN scrapped THEN 1 ELSE 0 END), 0) AS received_distinct,
               coalesce(sum(raw_events), 0) AS received_raw
          FROM per_device"""),
            bid,
        )
        .mappings()
        .one()
    )
    reported = session.execute(
        text("""
        SELECT sum(reported_completed) FROM partner_production_reports r
         JOIN production_batches b ON b.work_order_id = r.work_order_id AND r.production_date = b.production_date
         JOIN production_lines l ON l.id = b.production_line_id AND l.line_code = r.line_code
        WHERE b.id = :bid"""),
        bid,
    ).scalar()
    expected = max(int(completeness["expected_from_devices"]), int(reported or 0) * 7)
    batch.update(
        {
            "stages": stages,
            "device_status": statuses,
            "shipments": shipments,
            "devices": devices,
            "partner_reported_units": reported,
            "expected_events": expected,
            "events_received": int(completeness["received_distinct"]),
            "duplicate_events": int(completeness["received_raw"]) - int(completeness["received_distinct"]),
            "missing_events": max(0, expected - int(completeness["received_distinct"])),
            "stage_order": [s.value for s in PRODUCTION_STAGES],
        }
    )
    return batch


def device_trace(session: Session, principal: Principal, serial_number: str) -> dict[str, Any]:
    params: dict[str, Any] = {"serial": serial_number.strip().upper()}
    rows = _rows(
        session,
        f"""
        SELECT d.id, d.serial_number, d.status, d.firmware_version, d.registered_at, d.completed_at, pm.sku,
               pm.name AS product, b.batch_number, b.production_date, wo.work_order_number, l.line_code,
               f.facility_code, p.partner_code, s.shipment_number, s.destination_code, s.dispatched_at,
               fr.status AS firmware_status
          FROM devices d
          JOIN product_models pm ON pm.id = d.product_model_id
          JOIN production_batches b ON b.id = d.batch_id
          JOIN work_orders wo ON wo.id = b.work_order_id
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          JOIN manufacturing_partners p ON p.id = f.partner_id
          LEFT JOIN shipments s ON s.id = d.shipment_id
          LEFT JOIN firmware_releases fr ON fr.product_model_id = d.product_model_id AND fr.version = d.firmware_version
         WHERE d.serial_number = :serial {_scope(principal, params)}""",
        params,
    )
    if not rows:
        raise NotFoundError(f"Serial number {serial_number} is not registered")
    device = rows[0]
    did = {"did": device.pop("id")}
    device["events"] = _rows(
        session,
        """
        SELECT event_type, stage_sequence, result, station_code, firmware_version, event_timestamp, received_at,
               round(extract(epoch FROM received_at - event_timestamp) / 60, 1) AS arrival_delay_min,
               source_channel, event_uid
          FROM production_events WHERE device_id = :did ORDER BY event_timestamp, id""",
        did,
    )
    device["components"] = _rows(
        session,
        """
        SELECT dc.component_type, cl.lot_number, cl.supplier_name, cl.status AS lot_status, dc.installed_at
          FROM device_components dc JOIN component_lots cl ON cl.id = dc.component_lot_id
         WHERE dc.device_id = :did ORDER BY dc.component_type""",
        did,
    )
    device["upstream_lots"] = _rows(
        session,
        """
        WITH RECURSIVE up AS (
            SELECT dc.component_lot_id AS lot_id, 0 AS depth FROM device_components dc WHERE dc.device_id = :did
            UNION ALL
            SELECT g.input_lot_id, up.depth + 1 FROM up JOIN component_lot_genealogy g ON g.output_lot_id = up.lot_id
             WHERE up.depth < 5)
        SELECT DISTINCT cl.lot_number, cl.component_type, cl.supplier_name, cl.status, up.depth
          FROM up JOIN component_lots cl ON cl.id = up.lot_id ORDER BY up.depth, cl.lot_number""",
        did,
    )
    device["sequence_ok"] = all(
        a["stage_sequence"] <= b["stage_sequence"]
        for a, b in zip(device["events"], device["events"][1:], strict=False)
        if b["event_type"] != "SCRAP"
    )
    return device


def events(
    session: Session,
    principal: Principal,
    *,
    facility_code: str | None = None,
    line_code: str | None = None,
    batch_number: str | None = None,
    serial_number: str | None = None,
    event_type: str | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "facility": facility_code,
        "line": line_code,
        "batch": batch_number,
        "serial": serial_number,
        "etype": event_type,
        "start": day_start(start) if start else None,
        "end": day_end(end) if end else None,
        "limit": min(limit, 5000),
    }
    return _rows(
        session,
        f"""
        SELECT pe.event_uid, pe.event_type, pe.result, pe.event_timestamp, pe.received_at, d.serial_number,
               b.batch_number, l.line_code, f.facility_code, pe.station_code, pe.firmware_version, pe.source_channel
          FROM production_events pe
          JOIN production_lines l ON l.id = pe.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          JOIN production_batches b ON b.id = pe.batch_id
          LEFT JOIN devices d ON d.id = pe.device_id
         WHERE (CAST(:facility AS text) IS NULL OR f.facility_code = :facility)
           AND (CAST(:line AS text) IS NULL OR l.line_code = :line)
           AND (CAST(:batch AS text) IS NULL OR b.batch_number = :batch)
           AND (CAST(:serial AS text) IS NULL OR d.serial_number = :serial)
           AND (CAST(:etype AS text) IS NULL OR pe.event_type = :etype)
           AND (CAST(:start AS timestamptz) IS NULL OR pe.event_timestamp >= :start)
           AND (CAST(:end AS timestamptz) IS NULL OR pe.event_timestamp < :end) {_scope(principal, params)}
         ORDER BY pe.event_timestamp DESC LIMIT :limit""",
        params,
    )


def shipments(
    session: Session, principal: Principal, *, facility_code: str | None = None, limit: int = 200
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"facility": facility_code, "limit": min(limit, 1000)}
    return _rows(
        session,
        f"""
        SELECT s.shipment_number, f.facility_code, p.partner_code, s.destination_code, s.carrier, s.status,
               s.dispatched_at, s.source_channel, coalesce(sum(sl.quantity_shipped), 0) AS units,
               count(sl.id) AS lines,
               (SELECT count(*) FROM devices d WHERE d.shipment_id = s.id) AS devices_linked
          FROM shipments s
          JOIN facilities f ON f.id = s.facility_id
          JOIN manufacturing_partners p ON p.id = f.partner_id
          LEFT JOIN shipment_lines sl ON sl.shipment_id = s.id
         WHERE (CAST(:facility AS text) IS NULL OR f.facility_code = :facility) {_scope(principal, params)}
         GROUP BY s.id, f.facility_code, p.partner_code ORDER BY s.dispatched_at DESC NULLS LAST LIMIT :limit""",
        params,
    )


def lot_trace(session: Session, principal: Principal, lot_number: str) -> dict[str, Any]:
    params: dict[str, Any] = {"lot": lot_number}
    lot = _rows(
        session,
        f"""
        SELECT cl.lot_number, cl.component_type, cl.supplier_name, cl.status, cl.manufactured_on, cl.received_at,
               cl.quantity_received, f.facility_code
          FROM component_lots cl JOIN facilities f ON f.id = cl.facility_id
         WHERE cl.lot_number = :lot {_scope(principal, params)}""",
        params,
    )
    if not lot:
        raise NotFoundError(f"Lot {lot_number} not found")
    from forgeops.sqllab.catalog import load_sql

    impact = [dict(r) for r in session.execute(text(load_sql("SQL-04")), {"lot_number": lot_number}).mappings()]
    return {**lot[0], "downstream_impact": impact, "query_id": "SQL-04"}
