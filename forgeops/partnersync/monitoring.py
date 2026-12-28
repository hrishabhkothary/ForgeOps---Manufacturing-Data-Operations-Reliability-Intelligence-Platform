"""Integration monitoring: request metrics, processing delays, backlog and health status.

Health classification (``classify_health`` is pure and unit-tested):

    DOWN      >= 50 % of requests failed in the last hour (min. 5 requests)
    STALE     no successful traffic for max(3 x expected frequency, 60 min)
    DEGRADED  window error rate >= 10 %, p95 latency > 2 s, p95 data-arrival lag above the
              integration's latency SLA, open schema drift, or new dead-letter entries
    HEALTHY   none of the above
    UNKNOWN   no traffic recorded at all
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from forgeops.common.timeutils import utcnow

RANK = {"HEALTHY": 0, "UNKNOWN": 0, "STALE": 1, "DEGRADED": 2, "DOWN": 3}


@dataclass
class HealthInputs:
    requests_1h: int = 0
    errors_1h: int = 0
    requests_window: int = 0
    errors_window: int = 0
    p95_latency_ms: float | None = None
    minutes_since_success: float | None = None
    expected_frequency_minutes: int = 60
    lag_p95_minutes: float | None = None
    expected_latency_minutes: int = 60
    open_drift: int = 0
    new_dlq: int = 0


@dataclass
class HealthStatus:
    status: str
    reasons: list[str] = field(default_factory=list)


def classify_health(h: HealthInputs) -> HealthStatus:
    if h.requests_window == 0 and h.minutes_since_success is None:
        return HealthStatus("UNKNOWN", ["No traffic recorded for this integration"])
    status, reasons = "HEALTHY", []

    def raise_to(level: str, reason: str) -> None:
        nonlocal status
        reasons.append(reason)
        if RANK[level] > RANK[status]:
            status = level

    if h.requests_1h >= 5 and h.errors_1h / h.requests_1h >= 0.5:
        raise_to("DOWN", f"{h.errors_1h}/{h.requests_1h} requests failed in the last hour")
    stale_after = max(3 * h.expected_frequency_minutes, 60)
    if h.minutes_since_success is None or h.minutes_since_success > stale_after:
        since = "never" if h.minutes_since_success is None else f"{h.minutes_since_success / 60:.1f} h ago"
        raise_to("STALE", f"Last successful exchange {since} (expected every {h.expected_frequency_minutes} min)")
    if h.requests_window and h.errors_window / h.requests_window >= 0.10:
        raise_to("DEGRADED", f"Error rate {100 * h.errors_window / h.requests_window:.1f}% in the window")
    if h.p95_latency_ms is not None and h.p95_latency_ms > 2000:
        raise_to("DEGRADED", f"p95 latency {h.p95_latency_ms:.0f} ms (> 2000 ms)")
    if h.lag_p95_minutes is not None and h.lag_p95_minutes > h.expected_latency_minutes:
        raise_to(
            "DEGRADED",
            f"p95 data-arrival delay {h.lag_p95_minutes:.0f} min exceeds the {h.expected_latency_minutes} min SLA",
        )
    if h.open_drift:
        raise_to("DEGRADED", f"{h.open_drift} open schema-drift issue(s)")
    if h.new_dlq:
        raise_to("DEGRADED", f"{h.new_dlq} new dead-letter entr{'y' if h.new_dlq == 1 else 'ies'} in the window")
    if not reasons:
        reasons.append("Operating within thresholds")
    return HealthStatus(status, reasons)


HEALTH_SQL = text("""
WITH req AS (
    SELECT integration_id,
           count(*) FILTER (WHERE requested_at >= :now - interval '1 hour')                       AS requests_1h,
           count(*) FILTER (WHERE requested_at >= :now - interval '1 hour' AND outcome <> 'SUCCESS') AS errors_1h,
           count(*) FILTER (WHERE requested_at >= :since)                                         AS requests_window,
           count(*) FILTER (WHERE requested_at >= :since AND outcome = 'SUCCESS')                 AS success_window,
           count(*) FILTER (WHERE requested_at >= :since AND outcome <> 'SUCCESS')                AS errors_window,
           count(*) FILTER (WHERE requested_at >= :since AND attempt > 1)                         AS retries_window,
           percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE requested_at >= :since) AS p50_ms,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE requested_at >= :since) AS p95_ms,
           max(requested_at) FILTER (WHERE outcome = 'SUCCESS')                                   AS last_success_at,
           max(requested_at)                                                                      AS last_request_at
      FROM api_request_logs
     GROUP BY integration_id
), runs AS (
    SELECT integration_id, count(*) AS runs, sum(records_received) AS received, sum(records_accepted) AS accepted,
           sum(records_rejected) AS rejected, sum(records_duplicate) AS duplicates,
           max(started_at) AS last_run_at
      FROM ingestion_runs WHERE started_at >= :since GROUP BY integration_id
), last_ok_run AS (
    SELECT integration_id, max(finished_at) AS last_success_run_at
      FROM ingestion_runs WHERE status IN ('COMPLETED', 'COMPLETED_WITH_ERRORS') GROUP BY integration_id
), dlq AS (
    SELECT integration_id,
           count(*) FILTER (WHERE status IN ('OPEN', 'RETRY_SCHEDULED'))                          AS open_dlq,
           count(*) FILTER (WHERE status IN ('OPEN', 'RETRY_SCHEDULED') AND created_at >= :since) AS new_dlq
      FROM dead_letter_events GROUP BY integration_id
), drift AS (
    SELECT integration_id, count(*) AS open_drift FROM schema_drift_events WHERE status = 'OPEN' GROUP BY integration_id
), queue AS (
    SELECT r.integration_id, count(*) AS unprocessed
      FROM ingestion_records ir JOIN ingestion_runs r ON r.id = ir.run_id
     WHERE ir.status = 'RECEIVED' GROUP BY r.integration_id
), lag AS (
    SELECT f.partner_id, pe.source_channel,
           percentile_cont(0.50) WITHIN GROUP (ORDER BY extract(epoch FROM pe.received_at - pe.event_timestamp) / 60)
               AS lag_p50_min,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM pe.received_at - pe.event_timestamp) / 60)
               AS lag_p95_min
      FROM production_events pe
      JOIN production_lines l ON l.id = pe.production_line_id
      JOIN facilities f ON f.id = l.facility_id
     WHERE pe.received_at >= :since
     GROUP BY f.partner_id, pe.source_channel
)
SELECT i.id, i.integration_code, i.name, i.method, i.direction, i.status AS config_status, i.endpoint_url,
       i.expected_latency_minutes, i.expected_frequency_minutes, p.partner_code, p.name AS partner_name,
       coalesce(req.requests_1h, 0) AS requests_1h, coalesce(req.errors_1h, 0) AS errors_1h,
       coalesce(req.requests_window, 0) AS requests_window, coalesce(req.success_window, 0) AS success_window,
       coalesce(req.errors_window, 0) AS errors_window, coalesce(req.retries_window, 0) AS retries_window,
       req.p50_ms, req.p95_ms, req.last_success_at, req.last_request_at,
       coalesce(runs.runs, 0) AS runs, coalesce(runs.received, 0) AS records_received,
       coalesce(runs.accepted, 0) AS records_accepted, coalesce(runs.rejected, 0) AS records_rejected,
       coalesce(runs.duplicates, 0) AS records_duplicate, runs.last_run_at, last_ok_run.last_success_run_at,
       coalesce(dlq.open_dlq, 0) AS open_dlq, coalesce(dlq.new_dlq, 0) AS new_dlq,
       coalesce(drift.open_drift, 0) AS open_drift, coalesce(queue.unprocessed, 0) AS unprocessed,
       lag.lag_p50_min, lag.lag_p95_min
  FROM partner_integrations i
  JOIN manufacturing_partners p ON p.id = i.partner_id
  LEFT JOIN req ON req.integration_id = i.id
  LEFT JOIN runs ON runs.integration_id = i.id
  LEFT JOIN last_ok_run ON last_ok_run.integration_id = i.id
  LEFT JOIN dlq ON dlq.integration_id = i.id
  LEFT JOIN drift ON drift.integration_id = i.id
  LEFT JOIN queue ON queue.integration_id = i.id
  LEFT JOIN lag ON lag.partner_id = i.partner_id AND lag.source_channel = i.method
 WHERE (CAST(:partner_id AS integer) IS NULL OR i.partner_id = :partner_id)
 ORDER BY p.partner_code, i.integration_code
""").bindparams()


def integration_health(
    session: Session, *, window_hours: int = 72, partner_id: int | None = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    now = now or utcnow()
    since = now - timedelta(hours=window_hours)
    rows = session.execute(HEALTH_SQL.bindparams(), {"now": now, "since": since, "partner_id": partner_id}).mappings()
    out = []
    for r in rows:
        last_ok = max((t for t in (r["last_success_at"], r["last_success_run_at"]) if t is not None), default=None)
        inputs = HealthInputs(
            requests_1h=r["requests_1h"],
            errors_1h=r["errors_1h"],
            requests_window=r["requests_window"],
            errors_window=r["errors_window"],
            p95_latency_ms=r["p95_ms"],
            minutes_since_success=(now - last_ok).total_seconds() / 60 if last_ok else None,
            expected_frequency_minutes=r["expected_frequency_minutes"],
            lag_p95_minutes=float(r["lag_p95_min"]) if r["lag_p95_min"] is not None else None,
            expected_latency_minutes=r["expected_latency_minutes"],
            open_drift=r["open_drift"],
            new_dlq=r["new_dlq"],
        )
        health = classify_health(inputs)
        item = dict(r)
        item.update(
            {
                "health": health.status,
                "health_reasons": health.reasons,
                "window_hours": window_hours,
                "error_rate_pct": round(100 * r["errors_window"] / r["requests_window"], 2)
                if r["requests_window"]
                else None,
                "availability_pct": round(100 * r["success_window"] / r["requests_window"], 2)
                if r["requests_window"]
                else None,
                "last_success": last_ok,
            }
        )
        out.append(item)
    return out


def request_timeseries(
    session: Session, integration_id: int, *, hours: int = 72, bucket_minutes: int = 60, now: datetime | None = None
) -> list[dict[str, Any]]:
    now = now or utcnow()
    sql = text("""
        SELECT date_bin(make_interval(mins => :bucket), requested_at, timestamptz '2000-01-01') AS bucket,
               count(*) AS requests,
               count(*) FILTER (WHERE outcome = 'SUCCESS') AS successes,
               count(*) FILTER (WHERE outcome <> 'SUCCESS') AS failures,
               count(*) FILTER (WHERE attempt > 1) AS retries,
               round(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)::numeric, 0) AS p95_latency_ms,
               round(avg(latency_ms)::numeric, 0) AS avg_latency_ms,
               sum(records_in_payload) AS records
          FROM api_request_logs
         WHERE integration_id = :iid AND requested_at >= :since
         GROUP BY 1 ORDER BY 1""")
    return [
        dict(r)
        for r in session.execute(
            sql, {"bucket": bucket_minutes, "iid": integration_id, "since": now - timedelta(hours=hours)}
        ).mappings()
    ]


def status_code_breakdown(
    session: Session, integration_id: int | None, *, hours: int = 72, now: datetime | None = None
) -> list[dict[str, Any]]:
    now = now or utcnow()
    sql = text("""
        SELECT coalesce(status_code::text, 'no response') AS status_code, outcome, count(*) AS requests
          FROM api_request_logs
         WHERE requested_at >= :since AND (CAST(:iid AS integer) IS NULL OR integration_id = :iid)
         GROUP BY 1, 2 ORDER BY 3 DESC""")
    return [
        dict(r) for r in session.execute(sql, {"iid": integration_id, "since": now - timedelta(hours=hours)}).mappings()
    ]


def recent_runs(
    session: Session, *, partner_id: int | None = None, limit: int = 100, status: str | None = None
) -> list[dict[str, Any]]:
    sql = text("""
        SELECT r.run_uid, p.partner_code, i.integration_code, r.channel, r.record_type, r.source_name, r.status,
               r.schema_version, r.records_received, r.records_accepted, r.records_rejected, r.records_duplicate,
               r.started_at, r.finished_at,
               round(extract(epoch FROM (r.finished_at - r.started_at)) * 1000) AS duration_ms,
               r.triggered_by, r.error_summary
          FROM ingestion_runs r
          JOIN manufacturing_partners p ON p.id = r.partner_id
          JOIN partner_integrations i ON i.id = r.integration_id
         WHERE (CAST(:pid AS integer) IS NULL OR r.partner_id = :pid) AND (CAST(:status AS text) IS NULL OR r.status = :status)
         ORDER BY r.started_at DESC, r.id DESC
         LIMIT :limit""")
    return [dict(r) for r in session.execute(sql, {"pid": partner_id, "limit": limit, "status": status}).mappings()]
