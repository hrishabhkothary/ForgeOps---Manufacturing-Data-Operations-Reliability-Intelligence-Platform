"""Partner dialects: schema definitions (seeded into the registry) and payload formatters.

All four partners are fictional. Each one uses a different integration style so the
platform demonstrates REST pull, CSV batch files, signed webhooks, JSON uploads and an
event stream:

    KAG  Kestrel Assembly Group      REST API pull (JSON pages)
    ACW  Altamira Circuit Works      CSV daily files (scheduled batch / upload)
    NDS  Nordhavn Device Systems     HMAC-signed webhooks
    SPA  Sundara Precision Assembly  JSON upload + simulated event stream
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from forgeops.db.enums import RecordType


def _f(name: str, ftype: str, maps_to: str, *, required: bool = True, **extra: Any) -> dict[str, Any]:
    return {"name": name, "type": ftype, "maps_to": maps_to, "required": required, **extra}


# ----------------------------------------------------------------------------- registry definitions
SCHEMAS: dict[tuple[str, RecordType, str], dict[str, Any]] = {
    ("KAG", RecordType.PRODUCTION_EVENT, "2.1"): {
        "notes": "Kestrel production-events API v2.1 (camelCase JSON, ISO-8601 UTC timestamps).",
        "fields": [
            _f("eventId", "string", "event_uid"),
            _f("site", "string", "facility_code"),
            _f("line", "string", "line_code"),
            _f("workOrder", "string", "work_order_number"),
            _f("lot", "string", "batch_number"),
            _f("serialNo", "string", "serial_number"),
            _f("model", "string", "sku"),
            _f("operation", "enum", "stage"),
            _f("outcome", "enum", "result"),
            _f("occurredAt", "datetime", "event_timestamp"),
            _f("stationId", "string", "station_code"),
            _f("fw", "string", "firmware_version", required=False),
        ],
    },
    ("ACW", RecordType.PRODUCTION_EVENT, "2.0"): {
        "notes": "Altamira MES export v2 - one CSV row per production event, ISO-8601 timestamps with offset.",
        "fields": [
            _f("record_id", "string", "event_uid"),
            _f("facility", "string", "facility_code"),
            _f("line", "string", "line_code"),
            _f("work_order", "string", "work_order_number"),
            _f("batch", "string", "batch_number"),
            _f("serial", "string", "serial_number"),
            _f("sku", "string", "sku"),
            _f("stage", "enum", "stage"),
            _f("result", "enum", "result"),
            _f("event_time", "datetime", "event_timestamp"),
            _f("station", "string", "station_code"),
            _f("firmware", "string", "firmware_version", required=False),
        ],
    },
    ("ACW", RecordType.PRODUCTION_SUMMARY, "2.0"): {
        "notes": "Altamira daily production summary v2 (one row per line / work order / shift).",
        "fields": [
            _f("report_date", "date", "production_date"),
            _f("facility", "string", "facility_code"),
            _f("line", "string", "line_code"),
            _f("work_order", "string", "work_order_number"),
            _f("shift", "string", "shift", required=False),
            _f("qty_completed", "integer", "completed_qty", min=0),
            _f("qty_scrap", "integer", "scrap_qty", required=False, min=0),
        ],
    },
    ("NDS", RecordType.PRODUCTION_EVENT, "1.3"): {
        "notes": "Nordhavn webhook 'production.event' data object v1.3.",
        "fields": [
            _f("id", "string", "event_uid"),
            _f("plant", "string", "facility_code"),
            _f("line_code", "string", "line_code"),
            _f("wo", "string", "work_order_number"),
            _f("batch_no", "string", "batch_number"),
            _f("serial", "string", "serial_number"),
            _f("sku", "string", "sku"),
            _f("step", "enum", "stage"),
            _f("status", "enum", "result"),
            _f("timestamp", "datetime", "event_timestamp"),
            _f("station", "string", "station_code"),
            _f("firmware", "string", "firmware_version", required=False),
        ],
    },
    ("NDS", RecordType.SERIAL_MANIFEST, "1.0"): {
        "notes": "Nordhavn webhook 'serial.manifest' (one record per serial after envelope expansion).",
        "fields": [
            _f("wo", "string", "work_order_number"),
            _f("batch_no", "string", "batch_number"),
            _f("serial", "string", "serial_number"),
            _f("reported_at", "datetime", "reported_at"),
        ],
    },
    ("NDS", RecordType.SHIPMENT_NOTICE, "1.0"): {
        "notes": "Nordhavn webhook 'shipment.dispatched' advance shipping notice.",
        "fields": [
            _f("asn", "string", "shipment_number"),
            _f("plant", "string", "facility_code"),
            _f("destination", "string", "destination_code"),
            _f("carrier", "string", "carrier"),
            _f("dispatched", "datetime", "dispatched_at"),
            _f(
                "lines",
                "list",
                "lines",
                item_map={"wo": "work_order_number", "batch_no": "batch_number", "sku": "sku", "qty": "quantity"},
            ),
        ],
    },
    ("SPA", RecordType.PRODUCTION_EVENT, "1.0"): {
        "notes": "Sundara event stream / JSON export v1 (explicit partner identifier in every record).",
        "fields": [
            _f("partner", "string", "partner_code"),
            _f("event_ref", "string", "event_uid"),
            _f("facility_code", "string", "facility_code"),
            _f("line_code", "string", "line_code"),
            _f("work_order", "string", "work_order_number"),
            _f("batch", "string", "batch_number"),
            _f("serial", "string", "serial_number"),
            _f("sku", "string", "sku"),
            _f("stage", "enum", "stage"),
            _f("result", "enum", "result"),
            _f("ts", "datetime", "event_timestamp"),
            _f("station", "string", "station_code"),
            _f("firmware_version", "string", "firmware_version", required=False),
        ],
    },
    ("SPA", RecordType.PRODUCTION_SUMMARY, "1.0"): {
        "notes": "Sundara daily production summary JSON v1.",
        "fields": [
            _f("partner", "string", "partner_code"),
            _f("facility_code", "string", "facility_code"),
            _f("line_code", "string", "line_code"),
            _f("work_order", "string", "work_order_number"),
            _f("date", "date", "production_date"),
            _f("shift", "string", "shift", required=False),
            _f("completed", "integer", "completed_qty", min=0),
            _f("scrap", "integer", "scrap_qty", required=False, min=0),
        ],
    },
}

ACW_EVENT_V2_HEADER = [
    "record_id",
    "facility",
    "line",
    "work_order",
    "batch",
    "serial",
    "sku",
    "stage",
    "result",
    "event_time",
    "station",
    "firmware",
]
# Altamira's undocumented MES v3 export (Scenario 3): renamed columns, day-first local timestamps
# with a separate UTC-offset column, and an extra operator column.
ACW_EVENT_V3_HEADER = [
    "record_id",
    "facility",
    "line",
    "work_order",
    "batch",
    "serial_number",
    "sku",
    "stage",
    "result",
    "event_timestamp",
    "tz_offset",
    "station_id",
    "firmware",
    "operator_badge",
]
ACW_SUMMARY_V2_HEADER = ["report_date", "facility", "line", "work_order", "shift", "qty_completed", "qty_scrap"]


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _local_iso(dt: datetime, offset_minutes: int) -> str:
    return dt.astimezone(timezone(timedelta(minutes=offset_minutes))).isoformat(timespec="seconds")


def _offset_str(offset_minutes: int) -> str:
    sign = "+" if offset_minutes >= 0 else "-"
    m = abs(offset_minutes)
    return f"{sign}{m // 60:02d}:{m % 60:02d}"


# ----------------------------------------------------------------------------- formatters
# A canonical event is a dict with keys of schema_registry.CANONICAL_FIELDS[PRODUCTION_EVENT].
def kag_event(c: dict[str, Any]) -> dict[str, Any]:
    out = {
        "eventId": c["event_uid"],
        "site": c["facility_code"],
        "line": c["line_code"],
        "workOrder": c["work_order_number"],
        "lot": c["batch_number"],
        "serialNo": c["serial_number"],
        "model": c["sku"],
        "operation": c["stage"],
        "outcome": c["result"],
        "occurredAt": _iso(c["event_timestamp"]),
        "stationId": c["station_code"],
    }
    if c.get("firmware_version"):
        out["fw"] = c["firmware_version"]
    return out


def acw_event_v2(c: dict[str, Any], offset_minutes: int) -> dict[str, Any]:
    return {
        "record_id": c["event_uid"],
        "facility": c["facility_code"],
        "line": c["line_code"],
        "work_order": c["work_order_number"],
        "batch": c["batch_number"],
        "serial": c["serial_number"],
        "sku": c["sku"],
        "stage": c["stage"],
        "result": c["result"],
        "event_time": _local_iso(c["event_timestamp"], offset_minutes),
        "station": c["station_code"],
        "firmware": c.get("firmware_version") or "",
    }


def acw_event_v3(c: dict[str, Any], offset_minutes: int, operator_badge: str) -> dict[str, Any]:
    local = c["event_timestamp"].astimezone(timezone(timedelta(minutes=offset_minutes)))
    return {
        "record_id": c["event_uid"],
        "facility": c["facility_code"],
        "line": c["line_code"],
        "work_order": c["work_order_number"],
        "batch": c["batch_number"],
        "serial_number": c["serial_number"],
        "sku": c["sku"],
        "stage": c["stage"],
        "result": c["result"],
        "event_timestamp": local.strftime("%d/%m/%Y %H:%M:%S"),
        "tz_offset": _offset_str(offset_minutes),
        "station_id": c["station_code"],
        "firmware": c.get("firmware_version") or "",
        "operator_badge": operator_badge,
    }


def acw_summary_v2(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "report_date": s["production_date"].isoformat(),
        "facility": s["facility_code"],
        "line": s["line_code"],
        "work_order": s["work_order_number"],
        "shift": s.get("shift") or "",
        "qty_completed": str(s["completed_qty"]),
        "qty_scrap": str(s.get("scrap_qty", 0)),
    }


def nds_event(c: dict[str, Any]) -> dict[str, Any]:
    out = {
        "id": c["event_uid"],
        "plant": c["facility_code"],
        "line_code": c["line_code"],
        "wo": c["work_order_number"],
        "batch_no": c["batch_number"],
        "serial": c["serial_number"],
        "sku": c["sku"],
        "step": c["stage"],
        "status": c["result"],
        "timestamp": _iso(c["event_timestamp"]),
        "station": c["station_code"],
    }
    if c.get("firmware_version"):
        out["firmware"] = c["firmware_version"]
    return out


def nds_envelope(webhook_id: str, event_type: str, data: dict[str, Any], sent_at: datetime) -> dict[str, Any]:
    return {"webhook_id": webhook_id, "event_type": event_type, "sent_at": _iso(sent_at), "data": data}


def nds_manifest_data(work_order: str, batch: str, serials: list[str], reported_at: datetime) -> dict[str, Any]:
    return {"wo": work_order, "batch_no": batch, "serials": serials, "reported_at": _iso(reported_at)}


def nds_asn_data(
    asn: str, plant: str, destination: str, carrier: str, dispatched: datetime, lines: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "asn": asn,
        "plant": plant,
        "destination": destination,
        "carrier": carrier,
        "dispatched": _iso(dispatched),
        "lines": [
            {"wo": ln["work_order_number"], "batch_no": ln["batch_number"], "sku": ln["sku"], "qty": ln["quantity"]}
            for ln in lines
        ],
    }


def spa_event(c: dict[str, Any]) -> dict[str, Any]:
    out = {
        "partner": "SPA",
        "event_ref": c["event_uid"],
        "facility_code": c["facility_code"],
        "line_code": c["line_code"],
        "work_order": c["work_order_number"],
        "batch": c["batch_number"],
        "serial": c["serial_number"],
        "sku": c["sku"],
        "stage": c["stage"],
        "result": c["result"],
        "ts": _iso(c["event_timestamp"]),
        "station": c["station_code"],
    }
    if c.get("firmware_version"):
        out["firmware_version"] = c["firmware_version"]
    return out


def spa_summary(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "partner": "SPA",
        "facility_code": s["facility_code"],
        "line_code": s["line_code"],
        "work_order": s["work_order_number"],
        "date": s["production_date"].isoformat(),
        "shift": s.get("shift") or "ALL",
        "completed": s["completed_qty"],
        "scrap": s.get("scrap_qty", 0),
    }


def to_csv(rows: list[dict[str, Any]], header: list[str]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({h: r.get(h, "") for h in header})
    return buf.getvalue().encode("utf-8")
