"""Operational dashboard metrics. Every metric has a definition and a named data source."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from forgeops.common.timeutils import day_end, day_start, utcnow
from forgeops.core.incidents import support_metrics
from forgeops.security.rbac import Principal

METRIC_DEFINITIONS: dict[str, dict[str, str]] = {
    "production_events": {
        "label": "Production events",
        "definition": "Device-level stage events (kitting to packaging, plus scrap) whose factory timestamp falls in "
        "the selected period.",
        "source": "production_events.event_timestamp",
    },
    "completed_units": {
        "label": "Completed units",
        "definition": "Distinct devices with a PACKAGING event with result PASS in the period.",
        "source": "production_events (event_type = PACKAGING, result = PASS)",
    },
    "scrapped_units": {
        "label": "Scrapped units",
        "definition": "Distinct devices with a SCRAP event in the period.",
        "source": "production_events (event_type = SCRAP)",
    },
    "first_pass_yield_pct": {
        "label": "First-pass yield",
        "definition": "Devices passing FUNCTIONAL_TEST at the first attempt / devices tested x 100.",
        "source": "production_events (event_type = FUNCTIONAL_TEST)",
    },
    "facilities": {
        "label": "Facilities",
        "definition": "Manufacturing facilities with status ACTIVE.",
        "source": "facilities.status",
    },
    "active_partners": {
        "label": "Active partners",
        "definition": "Manufacturing partners with status ACTIVE.",
        "source": "manufacturing_partners.status",
    },
    "shipment_balanced_pct": {
        "label": "Shipment reconciliation",
        "definition": "Share of shipped batches whose dispatched quantity equals the completed quantity.",
        "source": "shipment_lines vs production_batches.completed_quantity",
    },
    "open_dq_findings": {
        "label": "Open data-quality findings",
        "definition": "Findings in OPEN, ACKNOWLEDGED or IN_PROGRESS status.",
        "source": "dq_findings.status",
    },
    "integration_failures": {
        "label": "Integration failures",
        "definition": "Partner API / webhook / stream requests with a non-success outcome in the period, plus "
        "ingestion runs that rejected every record.",
        "source": "api_request_logs.outcome, ingestion_runs.status",
    },
    "open_dead_letters": {
        "label": "Open dead-letter entries",
        "definition": "Dead-letter entries awaiting reprocessing (OPEN or RETRY_SCHEDULED).",
        "source": "dead_letter_events.status",
    },
    "open_incidents": {
        "label": "Open incidents",
        "definition": "Tickets in NEW, ASSIGNED, INVESTIGATING, WAITING_FOR_PARTNER or ESCALATED.",
        "source": "support_tickets.status",
    },
    "resolution_sla_compliance_pct": {
        "label": "Resolution SLA compliance",
        "definition": "Tickets created in the period and resolved within their resolution target (extended by time "
        "waiting for the partner) / tickets resolved x 100.",
        "source": "support_tickets (resolved_at, resolution_due_at, sla_paused_minutes)",
    },
    "mttr_minutes": {
        "label": "Mean time to resolution",
        "definition": "Average minutes from creation to RESOLVED, excluding time paused waiting for the "
        "partner, for tickets created and resolved in the period.",
        "source": "support_tickets (created_at, resolved_at, sla_paused_minutes)",
    },
    "first_response_minutes": {
        "label": "First response time",
        "definition": "Average minutes from creation to first human acknowledgement.",
        "source": "support_tickets (created_at, first_response_at)",
    },
    "recurring_incidents": {
        "label": "Recurring incidents",
        "definition": "Recurrence fingerprints (category + partner + facility + signature) that "
        "occurred more than once in the period.",
        "source": "support_tickets.recurrence_key",
    },
}


def _scope_sql(
    principal: Principal,
    partner_code: str | None,
    facility_code: str | None,
    params: dict[str, Any],
    p: str = "p",
    f: str = "f",
) -> str:
    sql = ""
    if principal.partner_scope is not None:
        sql += f" AND {p}.id = :scope_partner"
        params["scope_partner"] = principal.partner_scope
    if partner_code:
        sql += f" AND {p}.partner_code = :partner_code"
        params["partner_code"] = partner_code
    if facility_code:
        sql += f" AND {f}.facility_code = :facility_code"
        params["facility_code"] = facility_code
    return sql


def default_period(session: Session) -> tuple[date, date]:
    from forgeops.sqllab.executor import reference_date

    end = reference_date(session)
    return end - timedelta(days=13), end


def overview(
    session: Session,
    principal: Principal,
    start: date,
    end: date,
    *,
    partner_code: str | None = None,
    facility_code: str | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"start": day_start(start), "end": day_end(end)}
    scope = _scope_sql(principal, partner_code, facility_code, params)
    base = f"""
        FROM production_events pe
        JOIN production_lines l ON l.id = pe.production_line_id
        JOIN facilities f ON f.id = l.facility_id
        JOIN manufacturing_partners p ON p.id = f.partner_id
       WHERE pe.event_timestamp >= :start AND pe.event_timestamp < :end {scope}"""
    totals = (
        session.execute(
            text(f"""
        SELECT count(*) AS production_events,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS')
                   AS completed_units,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'SCRAP') AS scrapped_units,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'FUNCTIONAL_TEST') AS tested,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'FUNCTIONAL_TEST' AND pe.result = 'PASS')
                   AS tested_pass {base}"""),
            params,
        )
        .mappings()
        .one()
    )
    by_facility = [
        dict(r)
        for r in session.execute(
            text(f"""
        SELECT f.facility_code, f.city, p.partner_code,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS')
                   AS completed_units,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'SCRAP') AS scrapped_units,
               count(*) AS events {base}
         GROUP BY f.facility_code, f.city, p.partner_code ORDER BY f.facility_code"""),
            params,
        ).mappings()
    ]
    by_partner = [
        dict(r)
        for r in session.execute(
            text(f"""
        SELECT p.partner_code, p.name AS partner_name,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS')
                   AS completed_units, count(*) AS events {base}
         GROUP BY p.partner_code, p.name ORDER BY completed_units DESC"""),
            params,
        ).mappings()
    ]
    trend = [
        dict(r)
        for r in session.execute(
            text(f"""
        SELECT (pe.event_timestamp AT TIME ZONE f.timezone)::date AS production_date, f.facility_code,
               count(DISTINCT pe.device_id) AS completed_units {base}
           AND pe.event_type = 'PACKAGING' AND pe.result = 'PASS'
         GROUP BY 1, 2 ORDER BY 1, 2"""),
            params,
        ).mappings()
    ]
    lines = [
        dict(r)
        for r in session.execute(
            text(f"""
        SELECT f.facility_code, l.line_code,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'PACKAGING' AND pe.result = 'PASS')
                   AS completed_units,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'FUNCTIONAL_TEST') AS tested,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'FUNCTIONAL_TEST' AND pe.result = 'PASS')
                   AS passed_first,
               count(DISTINCT pe.device_id) FILTER (WHERE pe.event_type = 'SCRAP') AS scrapped_units,
               count(DISTINCT (pe.event_timestamp AT TIME ZONE f.timezone)::date) AS production_days {base}
         GROUP BY f.facility_code, l.line_code ORDER BY f.facility_code, l.line_code"""),
            params,
        ).mappings()
    ]
    for line in lines:
        line["first_pass_yield_pct"] = round(100 * line["passed_first"] / line["tested"], 2) if line["tested"] else None
        line["units_per_day"] = (
            round(line["completed_units"] / line["production_days"], 1) if line["production_days"] else None
        )

    sparams: dict[str, Any] = {"start": day_start(start), "end": day_end(end)}
    sscope = _scope_sql(principal, partner_code, facility_code, sparams)
    shipments = (
        session.execute(
            text(f"""
        WITH shipped AS (
            SELECT sl.batch_id, sum(sl.quantity_shipped) AS shipped
              FROM shipment_lines sl JOIN shipments s ON s.id = sl.shipment_id
             WHERE s.dispatched_at >= :start AND s.dispatched_at < :end AND sl.batch_id IS NOT NULL
             GROUP BY sl.batch_id)
        SELECT count(*) AS shipped_batches,
               count(*) FILTER (WHERE sh.shipped = b.completed_quantity) AS balanced,
               count(*) FILTER (WHERE sh.shipped > b.completed_quantity) AS over_shipped,
               count(*) FILTER (WHERE sh.shipped < b.completed_quantity) AS under_shipped,
               coalesce(sum(sh.shipped), 0) AS units_shipped
          FROM shipped sh
          JOIN production_batches b ON b.id = sh.batch_id
          JOIN production_lines l ON l.id = b.production_line_id
          JOIN facilities f ON f.id = l.facility_id
          JOIN manufacturing_partners p ON p.id = f.partner_id
         WHERE TRUE {sscope}"""),
            sparams,
        )
        .mappings()
        .one()
    )

    qparams: dict[str, Any] = {}
    qscope = ""
    if principal.partner_scope is not None:
        qscope = " AND df.partner_id = :scope_partner"
        qparams["scope_partner"] = principal.partner_scope
    dq_open = [
        dict(r)
        for r in session.execute(
            text(f"""
        SELECT df.severity, count(*) AS findings FROM dq_findings df
         WHERE df.status IN ('OPEN', 'ACKNOWLEDGED', 'IN_PROGRESS') {qscope}
         GROUP BY df.severity ORDER BY df.severity"""),
            qparams,
        ).mappings()
    ]
    dq_trend = [
        dict(r)
        for r in session.execute(
            text(f"""
        SELECT (df.detected_at AT TIME ZONE 'UTC')::date AS day, r.rule_code, count(*) AS findings
          FROM dq_findings df JOIN dq_rules r ON r.id = df.rule_id
         WHERE df.detected_at >= :start AND df.detected_at < :end {qscope}
         GROUP BY 1, 2 ORDER BY 1, 2"""),
            {**qparams, "start": day_start(start), "end": day_end(end)},
        ).mappings()
    ]

    iparams: dict[str, Any] = {"start": day_start(start), "end": day_end(end)}
    iscope = ""
    if principal.partner_scope is not None:
        iscope = " AND partner_id = :scope_partner"
        iparams["scope_partner"] = principal.partner_scope
    integ = (
        session.execute(
            text(f"""
        SELECT (SELECT count(*) FROM api_request_logs WHERE requested_at >= :start AND requested_at < :end
                  AND outcome <> 'SUCCESS' {iscope}) AS failed_requests,
               (SELECT count(*) FROM api_request_logs WHERE requested_at >= :start AND requested_at < :end
                  {iscope}) AS total_requests,
               (SELECT count(*) FROM ingestion_runs WHERE started_at >= :start AND started_at < :end
                  AND status = 'FAILED' {iscope}) AS failed_runs,
               (SELECT count(*) FROM dead_letter_events WHERE status IN ('OPEN', 'RETRY_SCHEDULED') {iscope})
                   AS open_dead_letters"""),
            iparams,
        )
        .mappings()
        .one()
    )
    failures_by_partner = [
        dict(r)
        for r in session.execute(
            text(f"""
        SELECT p.partner_code, count(*) FILTER (WHERE r.outcome <> 'SUCCESS') AS failed_requests,
               count(*) AS requests
          FROM api_request_logs r JOIN manufacturing_partners p ON p.id = r.partner_id
         WHERE r.requested_at >= :start AND r.requested_at < :end {iscope.replace("partner_id", "r.partner_id")}
         GROUP BY p.partner_code ORDER BY p.partner_code"""),
            iparams,
        ).mappings()
    ]

    support = support_metrics(session, principal, day_start(start), day_end(end))
    counts = (
        session.execute(
            text("""
        SELECT (SELECT count(*) FROM facilities WHERE status = 'ACTIVE') AS facilities,
               (SELECT count(*) FROM manufacturing_partners WHERE status = 'ACTIVE') AS active_partners,
               (SELECT count(*) FROM support_tickets
                 WHERE status IN ('NEW', 'ASSIGNED', 'INVESTIGATING', 'WAITING_FOR_PARTNER', 'ESCALATED')
                   AND (CAST(:scope AS integer) IS NULL OR partner_id = :scope)) AS open_incidents"""),
            {"scope": principal.partner_scope},
        )
        .mappings()
        .one()
    )
    tested = totals["tested"]
    kpis = {
        "production_events": totals["production_events"],
        "completed_units": totals["completed_units"],
        "scrapped_units": totals["scrapped_units"],
        "first_pass_yield_pct": round(100 * totals["tested_pass"] / tested, 2) if tested else None,
        "facilities": counts["facilities"],
        "active_partners": counts["active_partners"],
        "shipment_balanced_pct": round(100 * shipments["balanced"] / shipments["shipped_batches"], 2)
        if shipments["shipped_batches"]
        else None,
        "open_dq_findings": sum(r["findings"] for r in dq_open),
        "integration_failures": integ["failed_requests"] + integ["failed_runs"],
        "open_dead_letters": integ["open_dead_letters"],
        "open_incidents": counts["open_incidents"],
        "resolution_sla_compliance_pct": support["resolution_sla_compliance_pct"],
        "mttr_minutes": round(support["mttr_minutes"], 1) if support["mttr_minutes"] is not None else None,
        "first_response_minutes": round(support["first_response_minutes"], 1)
        if support["first_response_minutes"] is not None
        else None,
        "recurring_incidents": len(support["recurring_incidents"]),
    }
    return {
        "period": {
            "start": start,
            "end": end,
            "partner_code": partner_code,
            "facility_code": facility_code,
            "generated_at": utcnow(),
        },
        "kpis": kpis,
        "definitions": METRIC_DEFINITIONS,
        "production_by_facility": by_facility,
        "production_by_partner": by_partner,
        "production_trend": trend,
        "line_performance": lines,
        "shipment_reconciliation": dict(shipments),
        "data_quality": {"open_by_severity": dq_open, "trend": dq_trend},
        "integrations": {**dict(integ), "by_partner": failures_by_partner},
        "support": {k: v for k, v in support.items() if k not in ("window_start", "window_end")},
    }
