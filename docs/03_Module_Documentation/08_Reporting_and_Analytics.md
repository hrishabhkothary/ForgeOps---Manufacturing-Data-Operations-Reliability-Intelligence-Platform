# Module 8 — Reporting and Analytics

## 1. Purpose

Turn the operational data into decisions: production output and yield, data quality, integration reliability and
support performance — each metric defined precisely and traceable to its source.

## 2. Problem it solves

Dashboards are often trusted less than they should be because nobody knows exactly how a number is computed. Every
ForgeOps metric has a published definition and source, every chart has a table view, and the deeper questions are
answered by documented SQL.

## 3. How it works

- `core/dashboard.py` computes the Overview in a handful of set-based queries on the read-only role, filtered by a
  period (default: the 14 days up to the data reference date), partner and facility (partner viewers are scoped to
  their own partner automatically).
- Metric definitions are part of the API (`/api/v1/dashboard/metric-definitions`) and are shown in the UI.
- Support analytics (SLA compliance, MTTR, first response, recurring incidents) are computed from the ticket tables
  with the same SLA rules as the ticket screens (time waiting for the partner excluded).
- Charts follow one validated colour system: each facility and partner keeps its colour on every page; status colours
  always come with an icon and a label; no dual axes; every chart has a *table view* with CSV download.

## 4. Internal components

`core/dashboard.py`, `core/incidents.py` (`support_metrics`), `partnersync/monitoring.py` (traffic, status codes),
`quality/engine.py` (`finding_trend`), SQL catalog analytics queries (SQL-01, 05, 07, 08, 10, 21, 22, 23),
`ui/views/overview.py`, `ui/views/manufacturing.py`, `ui/theme.py`, `ui/components.py` (charts and tables).

## 5. Input and output

Input: filters (period, partner, facility). Output: KPI tiles, charts, tables (CSV), RCA reports (Markdown),
reconciliation reports, SQL results (table, chart, CSV).

## 6. Database dependencies

Read-only access to production, partner, quality, support and integration tables.

## 7. API dependencies

`/api/v1/dashboard/overview`, `/dashboard/metric-definitions`, `/incidents/metrics`, `/incidents/sla-at-risk`,
`/data-quality/trends`, `/partnersync/integrations`, `/partnersync/integrations/{code}/timeseries`,
`/reconciliation/runs`, `/sqllab/queries/{id}/execute`, `/incidents/{n}/rca/report.md`.

## 8. Interaction with other modules

Consumes data from every module; ResolveIQ's stakeholder update and RCA draft reuse the same figures; SQL Lab
analytics queries extend the dashboard for ad-hoc questions.

## 9. Important business rules — metric definitions

| Metric | Definition | Source |
|---|---|---|
| Production events | Stage events whose factory timestamp falls in the period | `production_events.event_timestamp` |
| Completed units | Distinct devices with a PACKAGING event with result PASS in the period | `production_events` |
| Scrapped units | Distinct devices with a SCRAP event in the period | `production_events` |
| First-pass yield | Devices passing FUNCTIONAL_TEST at the first attempt / devices tested × 100 | `production_events` |
| Shipment reconciliation | Share of shipped batches whose dispatched quantity equals the completed quantity | `shipment_lines` vs `production_batches` |
| Open data-quality findings | Findings in OPEN, ACKNOWLEDGED or IN_PROGRESS | `dq_findings.status` |
| Integration failures | Non-success partner API/webhook/stream requests in the period, plus runs that rejected every record | `api_request_logs`, `ingestion_runs` |
| Open dead-letter entries | DLQ entries awaiting reprocessing (OPEN or RETRY_SCHEDULED) | `dead_letter_events.status` |
| Open incidents | Tickets in NEW, ASSIGNED, INVESTIGATING, WAITING_FOR_PARTNER or ESCALATED | `support_tickets.status` |
| Resolution SLA compliance | Tickets created in the period and resolved within their target (extended by partner-waiting time) / tickets resolved × 100 | `support_tickets` |
| Mean time to resolution | Average minutes from creation to RESOLVED, excluding partner-waiting time | `support_tickets` |
| First response time | Average minutes from creation to the first human acknowledgement | `support_tickets` |
| Recurring incidents | Recurrence fingerprints (category + partner + facility + signature) seen more than once | `support_tickets.recurrence_key` |
| Production day | The facility's local calendar day (IANA time zone), not UTC | `facilities.timezone` |

## 10. How to use it

**Overview**: set the period/partner/facility in the filter row; open *Metric definitions*; expand any chart's
*table view* to read or download the numbers. **Manufacturing Operations**: completed units by facility, first-pass
yield by line, line performance, shipment reconciliation, drill-down. **Incident Management → SLA & performance**:
compliance, MTTR, first response, recurring incidents. **SQL Lab** for deeper analytics (moving averages, rankings,
z-score anomalies, cycle times).

## 11. Example workflows

- Weekly operations review: Overview for the last 7 days → export tables → SQL-07 (yield ranking) and SQL-23
  (output anomalies) for the lines that stand out.
- Partner review: filter Overview by partner → integration health and DQ findings → reconciliation history → RCA
  Markdown reports of the period's incidents.

## 12. Relevant implementation files

`forgeops/core/dashboard.py`, `forgeops/core/incidents.py`, `forgeops/partnersync/monitoring.py`,
`forgeops/quality/engine.py`, `forgeops/ui/views/{overview,manufacturing}.py`, `forgeops/ui/theme.py`,
`forgeops/ui/components.py`. Tests: dashboard endpoints in `tests/integration/test_auth_rbac_audit.py` (partner
scoping) and the UI page tests in `tests/e2e/test_streamlit_ui.py`.
