"""Data-quality rule catalog and detectors.

Every detector is a read-only function ``(session, params, now) -> list[Violation]``.
Detectors only SELECT, so they can run on the read-only role (ResolveIQ "dry run")
or inside the engine, which persists the violations as findings.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from forgeops.db.enums import DqSeverity, ReconOutcome, ReconType


@dataclass
class Violation:
    entity_type: str
    entity_ref: str
    summary: str
    fingerprint_key: str
    affected_refs: list[str] = field(default_factory=list)
    affected_count: int = 1
    partner_id: int | None = None
    facility_id: int | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    severity: DqSeverity | None = None


@dataclass(frozen=True)
class RuleDefinition:
    code: str
    name: str
    description: str
    entity_type: str
    severity: DqSeverity
    parameters: dict[str, Any]
    auto_create_incident: bool
    detector: Callable[[Session, dict[str, Any], datetime], list[Violation]]


def _rows(session: Session, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(r) for r in session.execute(text(sql), params).mappings()]


def _since(params: dict[str, Any], now: datetime) -> datetime:
    return now - timedelta(days=int(params.get("lookback_days", 30)))


# ----------------------------------------------------------------------------- detectors
def dq001_duplicate_serials(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        WITH manifest_conflicts AS (
            SELECT m.partner_id, ml.facility_id, m.batch_number AS incoming_batch,
                   b.batch_number AS registered_batch, rf.facility_code AS registered_facility, m.serial_number
              FROM partner_serial_manifests m
              JOIN devices d ON d.serial_number = m.serial_number
              JOIN production_batches b ON b.id = d.batch_id
              JOIN production_lines rl ON rl.id = b.production_line_id
              JOIN facilities rf ON rf.id = rl.facility_id
              LEFT JOIN production_batches mb ON mb.batch_number = m.batch_number
              LEFT JOIN production_lines ml ON ml.id = mb.production_line_id
             WHERE b.batch_number <> m.batch_number AND m.reported_at <= :now AND d.registered_at <= :now
        ), rejected AS (
            SELECT ir.partner_id, ml.facility_id, ir.canonical ->> 'batch_number' AS incoming_batch,
                   ir.error_details ->> 'registered_batch' AS registered_batch, rf.facility_code AS registered_facility,
                   ir.canonical ->> 'serial_number' AS serial_number
              FROM dead_letter_events dl
              JOIN ingestion_records ir ON ir.id = dl.ingestion_record_id
              LEFT JOIN production_batches mb ON mb.batch_number = ir.canonical ->> 'batch_number'
              LEFT JOIN production_lines ml ON ml.id = mb.production_line_id
              LEFT JOIN production_batches rb ON rb.batch_number = ir.error_details ->> 'registered_batch'
              LEFT JOIN production_lines rl ON rl.id = rb.production_line_id
              LEFT JOIN facilities rf ON rf.id = rl.facility_id
             WHERE dl.error_code = 'SERIAL_ALREADY_REGISTERED' AND dl.status IN ('OPEN', 'RETRY_SCHEDULED')
               AND dl.created_at <= :now
        ), combined AS (
            SELECT * FROM manifest_conflicts UNION SELECT * FROM rejected
        )
        SELECT partner_id, facility_id, incoming_batch, registered_batch, registered_facility,
               array_agg(DISTINCT serial_number ORDER BY serial_number) AS serials
          FROM combined GROUP BY 1, 2, 3, 4, 5""",
        {"now": now},
    )
    out = []
    for r in rows:
        serials = [s for s in r["serials"] if s]
        out.append(
            Violation(
                entity_type="production_batch",
                entity_ref=r["incoming_batch"] or "-",
                summary=(
                    f"{len(serials)} serial(s) submitted for batch {r['incoming_batch']} are already registered to "
                    f"batch {r['registered_batch']} ({r['registered_facility']})"
                ),
                fingerprint_key=f"{r['incoming_batch']}|{r['registered_batch']}",
                affected_refs=serials,
                affected_count=len(serials),
                partner_id=r["partner_id"],
                facility_id=r["facility_id"],
                evidence={
                    "incoming_batch": r["incoming_batch"],
                    "registered_batch": r["registered_batch"],
                    "registered_facility": r["registered_facility"],
                    "serials": serials[:50],
                },
            )
        )
    return out


def dq002_missing_records(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    from forgeops.partnersync.reconciliation import compute

    end = now.date()
    start = end - timedelta(days=int(params.get("lookback_days", 14)))
    facility_ids = {
        code: (fid, pid)
        for fid, code, pid in session.execute(text("SELECT id, facility_code, partner_id FROM facilities"))
    }
    out: list[Violation] = []
    partner_side = compute(session, ReconType.PARTNER_VS_INTERNAL_PRODUCTION, start, end)
    for item in partner_side["exceptions"]:
        pv, iv = item["partner_value"] or 0, item["internal_value"] or 0
        if pv <= iv:
            continue
        fid, pid = facility_ids.get(item["facility_code"], (None, None))
        out.append(
            Violation(
                entity_type="production_day",
                entity_ref=item["key"],
                summary=(
                    f"Partner reported {pv:.0f} completed units for {item['key'].replace('|', ' / ')} but ForgeOps "
                    f"recorded {iv:.0f} ({pv - iv:.0f} missing)"
                ),
                fingerprint_key=f"day|{item['key']}",
                affected_refs=[item["key"]],
                affected_count=int(pv - iv),
                partner_id=pid,
                facility_id=fid,
                evidence={"partner_reported": pv, "forgeops_recorded": iv, "gap": pv - iv, **item["details"]},
            )
        )
    events = compute(session, ReconType.EXPECTED_VS_RECEIVED_EVENTS, start, end)
    min_missing = int(params.get("min_missing_events", 1))
    for item in events["exceptions"]:
        missing = item["details"].get("missing_events", 0)
        if item["outcome"] != ReconOutcome.MISSING_INTERNAL.value or missing < min_missing:
            continue
        fid, pid = facility_ids.get(item["facility_code"], (None, None))
        out.append(
            Violation(
                entity_type="production_batch",
                entity_ref=item["key"],
                summary=(
                    f"Batch {item['key']} is missing {missing} of {item['partner_value']:.0f} expected production "
                    f"events ({item['details']['devices_seen']} devices seen)"
                ),
                fingerprint_key=f"batch|{item['key']}",
                affected_refs=[item["key"]],
                affected_count=missing,
                partner_id=pid,
                facility_id=fid,
                evidence={
                    "expected_events": item["partner_value"],
                    "received_events": item["internal_value"],
                    **item["details"],
                },
            )
        )
    return out


def dq003_invalid_timestamps(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    tolerance = int(params.get("future_tolerance_minutes", 5))
    rows = _rows(
        session,
        """
        SELECT f.partner_id, f.id AS facility_id, l.line_code, pe.station_code,
               (pe.received_at AT TIME ZONE 'UTC')::date AS received_day, count(*) AS events,
               round(max(extract(epoch FROM pe.event_timestamp - pe.received_at) / 60)::numeric, 1) AS max_ahead_min,
               (array_agg(pe.event_uid ORDER BY pe.id))[1:20] AS sample_events
          FROM production_events pe
          JOIN production_lines l ON l.id = pe.production_line_id
          JOIN facilities f ON f.id = l.facility_id
         WHERE pe.received_at >= :since AND pe.received_at <= :now
           AND pe.event_timestamp > pe.received_at + make_interval(mins => :tol)
         GROUP BY 1, 2, 3, 4, 5""",
        {"since": _since(params, now), "tol": tolerance, "now": now},
    )
    out = [
        Violation(
            entity_type="station",
            entity_ref=f"{r['station_code']}@{r['received_day']}",
            summary=(
                f"{r['events']} event(s) from station {r['station_code']} are timestamped up to "
                f"{r['max_ahead_min']} min after they were received (clock ahead)"
            ),
            fingerprint_key=f"ahead|{r['station_code']}|{r['received_day']}",
            affected_refs=list(r["sample_events"]),
            affected_count=r["events"],
            partner_id=r["partner_id"],
            facility_id=r["facility_id"],
            evidence={
                "line": r["line_code"],
                "station": r["station_code"],
                "max_minutes_ahead": float(r["max_ahead_min"]),
            },
        )
        for r in rows
    ]
    rejected = _rows(
        session,
        """
        SELECT dl.partner_id, r.run_uid, count(*) AS records, (array_agg(dl.dlq_uid ORDER BY dl.id))[1:20] AS dlq
          FROM dead_letter_events dl LEFT JOIN ingestion_runs r ON r.id = dl.run_id
         WHERE dl.error_code = 'INVALID_TIMESTAMP' AND dl.status IN ('OPEN', 'RETRY_SCHEDULED')
           AND dl.created_at <= :now
         GROUP BY 1, 2""",
        {"now": now},
    )
    out += [
        Violation(
            entity_type="ingestion_run",
            entity_ref=r["run_uid"] or "-",
            summary=f"{r['records']} record(s) rejected in {r['run_uid']} for impossible timestamps (future or too old)",
            fingerprint_key=f"rejected|{r['run_uid']}",
            affected_refs=list(r["dlq"]),
            affected_count=r["records"],
            partner_id=r["partner_id"],
            evidence={"dead_letter_entries": list(r["dlq"])},
        )
        for r in rejected
    ]
    return out


def dq004_missing_partner_ids(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        SELECT dl.partner_id, dl.error_code, r.run_uid, count(*) AS records,
               (array_agg(dl.dlq_uid ORDER BY dl.id))[1:20] AS dlq
          FROM dead_letter_events dl LEFT JOIN ingestion_runs r ON r.id = dl.run_id
         WHERE dl.error_code IN ('MISSING_PARTNER_IDENTIFIER', 'PARTNER_MISMATCH')
           AND dl.status IN ('OPEN', 'RETRY_SCHEDULED') AND dl.created_at <= :now
         GROUP BY 1, 2, 3""",
        {"now": now},
    )
    return [
        Violation(
            entity_type="ingestion_run",
            entity_ref=r["run_uid"] or "-",
            summary=(
                f"{r['records']} record(s) in {r['run_uid']} "
                + (
                    "had no partner identifier"
                    if r["error_code"] == "MISSING_PARTNER_IDENTIFIER"
                    else "claimed a different partner than the integration they arrived on"
                )
            ),
            fingerprint_key=f"{r['error_code']}|{r['run_uid']}",
            affected_refs=list(r["dlq"]),
            affected_count=r["records"],
            partner_id=r["partner_id"],
            evidence={"error_code": r["error_code"], "dead_letter_entries": list(r["dlq"])},
            severity=DqSeverity.CRITICAL if r["error_code"] == "PARTNER_MISMATCH" else None,
        )
        for r in rows
    ]


def dq005_event_sequence(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        WITH ordered AS (
            SELECT pe.id, pe.event_uid, pe.device_id, pe.batch_id, pe.production_line_id, pe.station_code,
                   pe.event_type, pe.event_timestamp,
                   max(pe.event_timestamp) OVER (PARTITION BY pe.device_id ORDER BY pe.stage_sequence
                       ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS latest_previous_stage_ts
              FROM production_events pe
             WHERE pe.event_type <> 'SCRAP' AND pe.received_at >= :since AND pe.received_at <= :now
        )
        SELECT o.batch_id, b.batch_number, l.line_code, l.facility_id, f.partner_id, o.station_code, o.event_type,
               count(DISTINCT o.device_id) AS devices,
               round(avg(extract(epoch FROM o.latest_previous_stage_ts - o.event_timestamp) / 60)::numeric, 1)
                   AS avg_minutes_early,
               (array_agg(o.event_uid ORDER BY o.id))[1:20] AS sample_events
          FROM ordered o
          JOIN production_batches b ON b.id = o.batch_id
          JOIN production_lines l ON l.id = o.production_line_id
          JOIN facilities f ON f.id = l.facility_id
         WHERE o.latest_previous_stage_ts > o.event_timestamp
         GROUP BY 1, 2, 3, 4, 5, 6, 7""",
        {"since": _since(params, now), "now": now},
    )
    out = [
        Violation(
            entity_type="production_batch",
            entity_ref=r["batch_number"],
            summary=(
                f"{r['devices']} device(s) in batch {r['batch_number']} have {r['event_type']} events from station "
                f"{r['station_code']} timestamped before an earlier stage (avg {r['avg_minutes_early']} min early)"
            ),
            fingerprint_key=f"order|{r['batch_number']}|{r['station_code']}|{r['event_type']}",
            affected_refs=list(r["sample_events"]),
            affected_count=r["devices"],
            partner_id=r["partner_id"],
            facility_id=r["facility_id"],
            evidence={
                "station": r["station_code"],
                "stage": r["event_type"],
                "line": r["line_code"],
                "avg_minutes_early": float(r["avg_minutes_early"]),
            },
        )
        for r in rows
    ]
    skipped = _rows(
        session,
        """
        SELECT b.batch_number, l.facility_id, f.partner_id, count(*) AS devices,
               (array_agg(d.serial_number ORDER BY d.id))[1:20] AS serials
          FROM devices d
          JOIN production_batches b ON b.id = d.batch_id
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
         WHERE d.registered_at >= :since AND d.registered_at <= :now AND d.status <> 'SCRAPPED'
           AND EXISTS (SELECT 1 FROM production_events p WHERE p.device_id = d.id AND p.event_type = 'PACKAGING'
                        AND p.received_at <= :now)
           AND (SELECT count(DISTINCT p.event_type) FROM production_events p
                 WHERE p.device_id = d.id AND p.event_type <> 'SCRAP' AND p.received_at <= :now) < 7
         GROUP BY 1, 2, 3""",
        {"since": _since(params, now), "now": now},
    )
    out += [
        Violation(
            entity_type="production_batch",
            entity_ref=r["batch_number"],
            summary=f"{r['devices']} device(s) in batch {r['batch_number']} were packaged with a production stage missing",
            fingerprint_key=f"skipped|{r['batch_number']}",
            affected_refs=list(r["serials"]),
            affected_count=r["devices"],
            partner_id=r["partner_id"],
            facility_id=r["facility_id"],
            severity=DqSeverity.CRITICAL,
            evidence={"serials": list(r["serials"])},
        )
        for r in skipped
    ]
    return out


def dq006_invalid_references(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        SELECT dl.partner_id, dl.error_code, ir.error_details -> 'errors' -> 0 ->> 'field' AS field,
               ir.error_details -> 'errors' -> 0 ->> 'observed' AS observed, count(*) AS records,
               (array_agg(dl.dlq_uid ORDER BY dl.id))[1:20] AS dlq
          FROM dead_letter_events dl
          JOIN ingestion_records ir ON ir.id = dl.ingestion_record_id
         WHERE dl.failure_category = 'REFERENTIAL_INTEGRITY' AND dl.status IN ('OPEN', 'RETRY_SCHEDULED')
           AND dl.created_at <= :now
         GROUP BY 1, 2, 3, 4""",
        {"now": now},
    )
    return [
        Violation(
            entity_type="reference",
            entity_ref=f"{r['field']}={r['observed']}",
            summary=(
                f"{r['records']} record(s) reference {r['field']} '{r['observed']}' "
                f"({r['error_code'].replace('_', ' ').lower()})"
            ),
            fingerprint_key=f"{r['partner_id']}|{r['field']}|{r['observed']}|{r['error_code']}",
            affected_refs=list(r["dlq"]),
            affected_count=r["records"],
            partner_id=r["partner_id"],
            evidence={"field": r["field"], "value": r["observed"], "error_code": r["error_code"]},
        )
        for r in rows
    ]


def dq007_impossible_quantities(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    tolerance = float(params.get("overproduction_tolerance_pct", 5)) / 100.0
    out: list[Violation] = []
    for r in _rows(
        session,
        """
        SELECT b.batch_number, l.facility_id, f.partner_id, b.planned_quantity, b.completed_quantity, b.scrap_quantity
          FROM production_batches b
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
         WHERE b.completed_quantity + b.scrap_quantity > b.planned_quantity * (1 + :tol)
           AND b.completed_at <= :now""",
        {"tol": tolerance, "now": now},
    ):
        out.append(
            Violation(
                entity_type="production_batch",
                entity_ref=r["batch_number"],
                summary=(
                    f"Batch {r['batch_number']} produced {r['completed_quantity']} good + {r['scrap_quantity']} scrap "
                    f"units against a plan of {r['planned_quantity']} (beyond the {tolerance:.0%} tolerance)"
                ),
                fingerprint_key=f"overrun|{r['batch_number']}",
                affected_refs=[r["batch_number"]],
                affected_count=r["completed_quantity"] + r["scrap_quantity"] - r["planned_quantity"],
                partner_id=r["partner_id"],
                facility_id=r["facility_id"],
                evidence={k: r[k] for k in ("planned_quantity", "completed_quantity", "scrap_quantity")},
            )
        )
    for r in _rows(
        session,
        """
        SELECT pr.partner_id, pr.facility_id, pr.line_code, pr.production_date, pr.reported_completed,
               l.design_capacity_per_hour * 24 AS max_daily
          FROM partner_production_reports pr
          JOIN production_lines l ON l.id = pr.production_line_id
         WHERE pr.reported_completed > l.design_capacity_per_hour * 24 AND pr.received_at <= :now""",
        {"now": now},
    ):
        out.append(
            Violation(
                entity_type="partner_report",
                entity_ref=f"{r['line_code']}|{r['production_date']}",
                summary=(
                    f"{r['line_code']} reported {r['reported_completed']} units on {r['production_date']} - more than "
                    f"the line can physically produce in 24 h ({r['max_daily']})"
                ),
                fingerprint_key=f"capacity|{r['line_code']}|{r['production_date']}",
                partner_id=r["partner_id"],
                facility_id=r["facility_id"],
                evidence={"reported": r["reported_completed"], "max_daily": r["max_daily"]},
            )
        )
    for r in _rows(
        session,
        """
        SELECT dl.partner_id, r.run_uid, count(*) AS records, (array_agg(dl.dlq_uid ORDER BY dl.id))[1:20] AS dlq
          FROM dead_letter_events dl LEFT JOIN ingestion_runs r ON r.id = dl.run_id
         WHERE dl.error_code IN ('NEGATIVE_QUANTITY', 'VALUE_OUT_OF_RANGE') AND dl.status IN ('OPEN', 'RETRY_SCHEDULED')
           AND dl.created_at <= :now
         GROUP BY 1, 2""",
        {"now": now},
    ):
        out.append(
            Violation(
                entity_type="ingestion_run",
                entity_ref=r["run_uid"] or "-",
                summary=f"{r['records']} record(s) in {r['run_uid']} were rejected for negative/out-of-range quantities",
                fingerprint_key=f"negative|{r['run_uid']}",
                affected_refs=list(r["dlq"]),
                affected_count=r["records"],
                partner_id=r["partner_id"],
                evidence={"dead_letter_entries": list(r["dlq"])},
            )
        )
    return out


def dq008_duplicate_events(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        WITH dups AS (
            SELECT pe.batch_id, pe.device_id, pe.event_type, pe.event_timestamp, count(*) AS copies,
                   array_agg(pe.event_uid ORDER BY pe.id) AS uids
              FROM production_events pe
             WHERE pe.received_at >= :since AND pe.received_at <= :now
             GROUP BY 1, 2, 3, 4 HAVING count(*) > 1
        )
        SELECT b.batch_number, l.facility_id, f.partner_id, count(*) AS duplicate_groups,
               sum(d.copies - 1) AS extra_events, (array_agg(d.uids[2] ORDER BY d.uids[2]))[1:20] AS extra_uids
          FROM dups d
          JOIN production_batches b ON b.id = d.batch_id
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
         GROUP BY 1, 2, 3""",
        {"since": _since(params, now), "now": now},
    )
    return [
        Violation(
            entity_type="production_batch",
            entity_ref=r["batch_number"],
            summary=(
                f"Batch {r['batch_number']} has {r['extra_events']} duplicate event(s): same device, stage and "
                f"timestamp received under different event ids"
            ),
            fingerprint_key=f"dup|{r['batch_number']}",
            affected_refs=list(r["extra_uids"]),
            affected_count=int(r["extra_events"]),
            partner_id=r["partner_id"],
            facility_id=r["facility_id"],
            evidence={"duplicate_groups": r["duplicate_groups"], "extra_event_ids": list(r["extra_uids"])},
        )
        for r in rows
    ]


def dq009_shipment_mismatch(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    from forgeops.partnersync.reconciliation import compute

    end = now.date()
    start = end - timedelta(days=int(params.get("lookback_days", 30)))
    result = compute(session, ReconType.PRODUCTION_VS_SHIPMENT, start, end)
    facility_ids = {
        code: (fid, pid)
        for fid, code, pid in session.execute(text("SELECT id, facility_code, partner_id FROM facilities"))
    }
    out = []
    for item in result["exceptions"]:
        shipped, completed = item["partner_value"], item["internal_value"]
        fid, pid = facility_ids.get(item["facility_code"], (None, None))
        over = shipped > completed
        out.append(
            Violation(
                entity_type="production_batch",
                entity_ref=item["key"],
                summary=(
                    f"Batch {item['key']}: {shipped:.0f} units dispatched ({item['details']['shipments']}) vs "
                    f"{completed:.0f} completed in production ({'over' if over else 'under'}-shipment of "
                    f"{abs(shipped - completed):.0f})"
                ),
                fingerprint_key=f"ship|{item['key']}",
                affected_refs=[item["key"]],
                affected_count=int(abs(shipped - completed)),
                partner_id=pid,
                facility_id=fid,
                severity=DqSeverity.CRITICAL if over else DqSeverity.HIGH,
                evidence={"shipped": shipped, "completed": completed, **item["details"]},
            )
        )
    return out


def dq010_delayed_arrival(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        SELECT f.partner_id, f.id AS facility_id, f.facility_code, l.line_code, i.integration_code,
               i.expected_latency_minutes AS sla_min,
               (pe.event_timestamp AT TIME ZONE f.timezone)::date AS production_date,
               count(*) AS events,
               count(*) FILTER (WHERE pe.received_at - pe.event_timestamp
                                 > make_interval(mins => i.expected_latency_minutes)) AS late_events,
               round(max(extract(epoch FROM pe.received_at - pe.event_timestamp) / 60)::numeric, 0) AS max_delay_min,
               round((percentile_cont(0.95) WITHIN GROUP (
                   ORDER BY extract(epoch FROM pe.received_at - pe.event_timestamp) / 60))::numeric, 0) AS p95_delay_min
          FROM production_events pe
          JOIN production_lines l ON l.id = pe.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          JOIN partner_integrations i ON i.partner_id = f.partner_id AND i.method = pe.source_channel
         WHERE pe.received_at >= :since AND pe.received_at <= :now
         GROUP BY 1, 2, 3, 4, 5, 6, 7
        HAVING count(*) FILTER (WHERE pe.received_at - pe.event_timestamp
                                 > make_interval(mins => i.expected_latency_minutes)) >= :min_late""",
        {"since": _since(params, now), "now": now, "min_late": int(params.get("min_late_events", 10))},
    )
    return [
        Violation(
            entity_type="production_line_day",
            entity_ref=f"{r['line_code']}|{r['production_date']}",
            summary=(
                f"{r['late_events']}/{r['events']} events from {r['line_code']} on {r['production_date']} arrived later "
                f"than the {r['sla_min']} min SLA of {r['integration_code']} (max delay {r['max_delay_min']} min)"
            ),
            fingerprint_key=f"late|{r['line_code']}|{r['production_date']}",
            affected_refs=[f"{r['line_code']}|{r['production_date']}"],
            affected_count=r["late_events"],
            partner_id=r["partner_id"],
            facility_id=r["facility_id"],
            evidence={
                "integration": r["integration_code"],
                "sla_minutes": r["sla_min"],
                "events": r["events"],
                "late_events": r["late_events"],
                "max_delay_minutes": float(r["max_delay_min"]),
                "p95_delay_minutes": float(r["p95_delay_min"]),
            },
        )
        for r in rows
    ]


def dq011_inconsistent_records(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        WITH flash AS (
            SELECT DISTINCT ON (pe.device_id) pe.device_id, pe.firmware_version
              FROM production_events pe WHERE pe.event_type = 'FIRMWARE_FLASH' AND pe.received_at <= :now
             ORDER BY pe.device_id, pe.event_timestamp DESC
        ), issues AS (
            SELECT d.id, d.serial_number, d.batch_id, 'FIRMWARE_MISMATCH' AS issue,
                   'device registry ' || coalesce(d.firmware_version, 'NULL') || ' vs flash event ' ||
                   coalesce(fl.firmware_version, 'NULL') AS detail
              FROM devices d JOIN flash fl ON fl.device_id = d.id
             WHERE d.firmware_version IS DISTINCT FROM fl.firmware_version AND d.registered_at <= :now
            UNION ALL
            SELECT d.id, d.serial_number, d.batch_id, 'SHIPMENT_LINK',
                   'status ' || d.status || ' but shipment link ' || coalesce(d.shipment_id::text, 'missing')
              FROM devices d
             WHERE (d.status = 'SHIPPED') <> (d.shipment_id IS NOT NULL) AND d.registered_at <= :now
            UNION ALL
            SELECT d.id, d.serial_number, d.batch_id, 'PRODUCT_MISMATCH', 'device product differs from work order'
              FROM devices d JOIN production_batches b ON b.id = d.batch_id JOIN work_orders wo ON wo.id = b.work_order_id
             WHERE d.product_model_id <> wo.product_model_id AND d.registered_at <= :now
        )
        SELECT b.batch_number, l.facility_id, f.partner_id, i.issue, count(*) AS devices,
               (array_agg(i.serial_number ORDER BY i.serial_number))[1:20] AS serials,
               (array_agg(i.detail ORDER BY i.serial_number))[1:3] AS examples
          FROM issues i
          JOIN production_batches b ON b.id = i.batch_id
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
         GROUP BY 1, 2, 3, 4""",
        {"now": now},
    )
    return [
        Violation(
            entity_type="production_batch",
            entity_ref=r["batch_number"],
            summary=(
                f"{r['devices']} device(s) in batch {r['batch_number']} are inconsistent across systems "
                f"({r['issue'].replace('_', ' ').lower()}: {r['examples'][0]})"
            ),
            fingerprint_key=f"{r['issue']}|{r['batch_number']}",
            affected_refs=list(r["serials"]),
            affected_count=r["devices"],
            partner_id=r["partner_id"],
            facility_id=r["facility_id"],
            evidence={"issue": r["issue"], "examples": list(r["examples"])},
        )
        for r in rows
    ]


def dq012_unapproved_firmware(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        SELECT pm.sku, d.firmware_version, coalesce(fr.status, 'UNKNOWN') AS fw_status, l.facility_id, f.partner_id,
               f.facility_code, count(*) AS devices, (array_agg(d.serial_number ORDER BY d.serial_number))[1:20] AS serials
          FROM devices d
          JOIN product_models pm ON pm.id = d.product_model_id
          JOIN production_batches b ON b.id = d.batch_id
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          LEFT JOIN firmware_releases fr ON fr.product_model_id = d.product_model_id AND fr.version = d.firmware_version
         WHERE d.firmware_version IS NOT NULL AND coalesce(fr.status, 'UNKNOWN') <> 'APPROVED'
           AND d.registered_at <= :now
         GROUP BY 1, 2, 3, 4, 5, 6""",
        {"now": now},
    )
    return [
        Violation(
            entity_type="firmware",
            entity_ref=f"{r['sku']}@{r['firmware_version']}|{r['facility_code']}",
            summary=(
                f"{r['devices']} {r['sku']} device(s) at {r['facility_code']} carry firmware {r['firmware_version']} "
                f"which is {r['fw_status']} (not approved for release)"
            ),
            fingerprint_key=f"{r['sku']}|{r['firmware_version']}|{r['facility_code']}",
            affected_refs=list(r["serials"]),
            affected_count=r["devices"],
            partner_id=r["partner_id"],
            facility_id=r["facility_id"],
            evidence={"sku": r["sku"], "firmware_version": r["firmware_version"], "status": r["fw_status"]},
        )
        for r in rows
    ]


def dq013_overlapping_allocations(session: Session, params: dict[str, Any], now: datetime) -> list[Violation]:
    rows = _rows(
        session,
        """
        SELECT a.allocation_code AS a_code, b.allocation_code AS b_code, pm.sku, pm.serial_prefix,
               a.partner_id AS a_partner, b.partner_id AS b_partner, a.facility_id AS a_facility,
               lower(int8range(a.range_start, a.range_end, '[]') * int8range(b.range_start, b.range_end, '[]'))
                   AS overlap_start,
               upper(int8range(a.range_start, a.range_end, '[]') * int8range(b.range_start, b.range_end, '[]')) - 1
                   AS overlap_end
          FROM serial_allocations a
          JOIN serial_allocations b ON b.product_model_id = a.product_model_id AND a.id < b.id
          JOIN product_models pm ON pm.id = a.product_model_id
         WHERE a.status <> 'REVOKED' AND b.status <> 'REVOKED' AND a.allocated_at <= :now AND b.allocated_at <= :now
           AND int8range(a.range_start, a.range_end, '[]') && int8range(b.range_start, b.range_end, '[]')""",
        {"now": now},
    )
    return [
        Violation(
            entity_type="serial_allocation",
            entity_ref=f"{r['a_code']}~{r['b_code']}",
            summary=(
                f"Serial allocations {r['a_code']} and {r['b_code']} ({r['sku']}) overlap on "
                f"{r['overlap_end'] - r['overlap_start'] + 1} serials "
                f"({r['serial_prefix']}-{r['overlap_start']:09d} .. {r['serial_prefix']}-{r['overlap_end']:09d})"
            ),
            fingerprint_key=f"{r['a_code']}|{r['b_code']}",
            affected_refs=[r["a_code"], r["b_code"]],
            affected_count=r["overlap_end"] - r["overlap_start"] + 1,
            partner_id=r["b_partner"],
            facility_id=r["a_facility"],
            evidence={
                "allocation_a": r["a_code"],
                "allocation_b": r["b_code"],
                "overlap_start": r["overlap_start"],
                "overlap_end": r["overlap_end"],
                "cross_partner": r["a_partner"] != r["b_partner"],
            },
        )
        for r in rows
    ]


RULES: list[RuleDefinition] = [
    RuleDefinition(
        "DQ-001",
        "Duplicate serial number",
        "A serial submitted by a partner (event or manifest) is already registered to a different batch.",
        "device",
        DqSeverity.CRITICAL,
        {},
        True,
        dq001_duplicate_serials,
    ),
    RuleDefinition(
        "DQ-002",
        "Missing production records",
        "Partner-reported completions exceed ForgeOps records, or a batch is missing expected stage events.",
        "production_batch",
        DqSeverity.HIGH,
        {"lookback_days": 14, "min_missing_events": 1},
        False,
        dq002_missing_records,
    ),
    RuleDefinition(
        "DQ-003",
        "Invalid production timestamps",
        "Event timestamps later than their receipt time (clock ahead) or rejected as future/too old.",
        "production_event",
        DqSeverity.MEDIUM,
        {"lookback_days": 30, "future_tolerance_minutes": 5},
        False,
        dq003_invalid_timestamps,
    ),
    RuleDefinition(
        "DQ-004",
        "Missing partner identifiers",
        "Records rejected because the partner identifier was missing or did not match the integration.",
        "ingestion_record",
        DqSeverity.HIGH,
        {},
        False,
        dq004_missing_partner_ids,
    ),
    RuleDefinition(
        "DQ-005",
        "Unexpected production-event sequence",
        "A stage event is timestamped before an earlier stage of the same device, or a stage was skipped.",
        "production_event",
        DqSeverity.HIGH,
        {"lookback_days": 30},
        False,
        dq005_event_sequence,
    ),
    RuleDefinition(
        "DQ-006",
        "Invalid references",
        "Partner records referencing unknown or mismatched facilities, lines, work orders, batches or SKUs.",
        "ingestion_record",
        DqSeverity.HIGH,
        {},
        False,
        dq006_invalid_references,
    ),
    RuleDefinition(
        "DQ-007",
        "Negative or impossible quantities",
        "Negative quantities, batch output beyond plan tolerance, or daily output beyond line capacity.",
        "production_batch",
        DqSeverity.HIGH,
        {"overproduction_tolerance_pct": 5},
        False,
        dq007_impossible_quantities,
    ),
    RuleDefinition(
        "DQ-008",
        "Duplicate production events",
        "Same device, stage and timestamp received more than once under different event identifiers.",
        "production_event",
        DqSeverity.MEDIUM,
        {"lookback_days": 30},
        False,
        dq008_duplicate_events,
    ),
    RuleDefinition(
        "DQ-009",
        "Shipment and production quantity mismatch",
        "Units dispatched for a batch differ from units completed in production.",
        "production_batch",
        DqSeverity.HIGH,
        {"lookback_days": 30},
        True,
        dq009_shipment_mismatch,
    ),
    RuleDefinition(
        "DQ-010",
        "Delayed data arrival",
        "Events arriving later than the integration's latency SLA (per line and production day).",
        "production_event",
        DqSeverity.MEDIUM,
        {"lookback_days": 30, "min_late_events": 10},
        False,
        dq010_delayed_arrival,
    ),
    RuleDefinition(
        "DQ-011",
        "Inconsistent records across systems",
        "Device registry disagrees with event history, shipment links or work-order product.",
        "device",
        DqSeverity.MEDIUM,
        {},
        False,
        dq011_inconsistent_records,
    ),
    RuleDefinition(
        "DQ-012",
        "Unapproved firmware version",
        "Devices carry firmware that is revoked, pending or unknown for their product.",
        "device",
        DqSeverity.HIGH,
        {},
        False,
        dq012_unapproved_firmware,
    ),
    RuleDefinition(
        "DQ-013",
        "Overlapping serial allocations",
        "Two active serial-number allocations for the same product overlap (root cause of duplicates).",
        "serial_allocation",
        DqSeverity.CRITICAL,
        {},
        False,
        dq013_overlapping_allocations,
    ),
]
RULES_BY_CODE = {r.code: r for r in RULES}
