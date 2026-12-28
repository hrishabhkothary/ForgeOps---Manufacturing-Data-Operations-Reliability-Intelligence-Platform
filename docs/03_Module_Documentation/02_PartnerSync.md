# Module 2 — PartnerSync

## 1. Purpose

The integration layer between manufacturing partners and ForgeOps: receive partner data over every supported
channel, validate it, apply it exactly once, quarantine what fails, detect partner-side changes, monitor each
integration and prove completeness by reconciliation.

## 2. Problem it solves

Partners differ in transport (API, files, webhooks, streams), format (camelCase JSON, local-time CSV, envelopes) and
reliability. Without a disciplined pipeline, bad records either break ingestion or disappear silently, schema changes
cause outages, retries create duplicates, and nobody can say whether the data is complete.

## 3. How it works

Every channel creates an **ingestion run** and stores **every raw record** before validation. Each record is then
processed in its own savepoint through: schema-version selection (ACTIVE first, then DEPRECATED) → mapping and type /
format / enum / time-zone conversion to the canonical model → reference checks → business rules → idempotency →
insert-only application. Any failure sends the record to the **dead-letter queue** with its raw payload, error code
and category. At the end of the run, **drift detection** compares the batch with the expected schema, the run status
is computed, and an **incident** is raised when at least 10 records arrived and at least half were rejected.
Reprocessing replays a DLQ entry through the same pipeline. Full walkthrough:
[08 — PartnerSync Integration Handbook](../08_PartnerSync_Integration_Handbook.md).

## 4. Internal components

| Component | File | Responsibility |
|---|---|---|
| Parsers | `partnersync/parsers.py` | CSV (malformed rows flagged), JSON (list / object / `{"records": [...]}`), hashes |
| Schema registry | `partnersync/schema_registry.py` | Field specs, canonical fields, version selection, conversion, mapping, drift detection |
| Partner formats | `partnersync/partner_formats.py` | Registered schemas per partner and record type; format writers used by simulator/seeder |
| Pipeline | `partnersync/pipeline.py` | Runs, per-record processing, DLQ creation, drift events, run outcome, auto incidents |
| Apply | `partnersync/apply.py` | Reference/business checks and insert-only application per record type |
| Connectors | `partnersync/connectors.py` | REST polling with retries, webhooks, file ingestion, stream queue and processor |
| Retry policy | `partnersync/retry.py` | Exponential backoff with jitter, `Retry-After`, DLQ retry schedule |
| Credentials | `partnersync/credentials.py` | Derived webhook secrets and API keys, signature creation/verification |
| DLQ | `partnersync/dlq.py` | List, reprocess (corrected payload), bulk reprocess, discard, scheduled retries |
| Schema admin | `partnersync/schema_admin.py` | Propose (manual or from drift), approve, reject |
| Monitoring | `partnersync/monitoring.py` | Health classification, traffic time series, status codes, recent runs |
| Reconciliation | `partnersync/reconciliation.py` | Four comparisons, stored runs and exception items |
| Scheduler | `partnersync/scheduler.py` | Drop-folder scanning (files moved, never deleted) and due DLQ retries |
| Simulator | `partnersync/simulator.py` | Simulated partner REST API with failure injection; live device generation |

## 5. Input and output

- **Input:** partner payloads (KAG JSON pages, ACW CSV, NDS webhook envelopes with events / serial manifests /
  shipping notices, SPA stream messages and JSON files), analyst actions (uploads, reprocess, schema decisions,
  reconciliation runs).
- **Output:** canonical rows (`production_events`, `devices`, `partner_production_reports`,
  `partner_serial_manifests`, `shipments`), run and record history, DLQ entries, drift events, schema proposals,
  API request logs, health metrics, reconciliation runs, incidents, audit entries.

## 6. Database dependencies

`partner_integrations`, `integration_schemas`, `ingestion_runs`, `ingestion_records`, `api_request_logs`,
`dead_letter_events`, `schema_drift_events`, `partner_production_reports`, `partner_serial_manifests`,
`reconciliation_runs`, `reconciliation_items`, plus the production tables it writes to; sequences
`dlq_number_seq`, `business_run_number_seq`.

## 7. API dependencies

`/api/v1/partnersync/*` (integrations, timeseries, runs, schema-drift, schemas, uploads, partner push
`partners/{code}/records`, `webhooks/{code}`, `pull/{code}`, stream simulate/process, webhook test, batch run, DLQ,
simulator) and `/api/v1/reconciliation/*`.

## 8. Interaction with other modules

Creates incidents in **Core**; its failures feed **data-quality** rules (DQ-004, DQ-006, DQ-007, DQ-010, …); its
runs, DLQ and drift are read by **ResolveIQ** (`query_integration_logs`, `get_partner_health`,
`get_reconciliation_summary`) and the **SQL Lab** (SQL-19, SQL-20); every action is **audited**.

## 9. Important business rules

| Rule | Detail |
|---|---|
| No silent loss | Every received record is stored; invalid records go to the DLQ with the reason |
| Insert-only | Valid existing records are never overwritten; conflicting duplicates are rejected (`DUPLICATE_CONFLICT`) |
| Idempotency | File/body hash → `DUPLICATE` run; event id / record hash → duplicate record ignored |
| Schema acceptance | ACTIVE and DEPRECATED versions are accepted; PROPOSED and REJECTED are not |
| Approval | Drafting a version needs `partnersync:ingest`; approving/rejecting needs `partnersync:schema_manage` (admins) |
| Retries | Retryable HTTP statuses 408, 425, 429, 500, 502, 503, 504 and timeouts; `Retry-After` honoured; exhausted pages → `FETCH_FAILURE` DLQ entry, cursor not advanced |
| DLQ retries | Retryable entries scheduled 1, 2, 4 … minutes apart, capped at 1 hour, up to the max attempts |
| Discard | Requires a reason of at least 5 characters; entry kept as DISCARDED |
| Corrected payloads | Allowed on reprocess; before/after hashes written to the audit log |
| Webhooks | `X-ForgeOps-Signature: t=<unix>,v1=<HMAC-SHA256(secret, "<t>.<body>")>`; 5-minute tolerance |
| Partner push | `X-Partner-Api-Key` must match the partner; only for partners with a REST integration |
| Partner identity | Implicit from the integration, or explicit in the record and then verified (`PARTNER_MISMATCH`, `MISSING_PARTNER_IDENTIFIER`) |
| Auto incident | ≥ 10 records and ≥ 50 % rejected; recurrence key `INGESTION|partner|facility|record_type` |
| Health | DOWN ≥ 50 % failures in the last hour (≥ 5 requests); STALE no success for max(3 × frequency, 60 min); DEGRADED error rate ≥ 10 %, p95 > 2 s, arrival lag > SLA, open drift or new DLQ entries |
| Reconciliation | Period ≤ 92 days; percentage = matched keys / keys checked; only exceptions stored (max 5,000) |

## 10. How to use it

**Partner Integrations** page tabs: *Health & traffic* (status, reasons, traffic chart, status codes),
*Ingestion runs* (records, errors), *Dead-letter queue* (filters, payload, reprocess, corrected payload, discard,
bulk reprocess), *Schema drift & registry* (observations, *Draft schema*, approve/reject, versions), *Ingest data*
(upload a file, poll Kestrel, stream Sundara, send a signed Nordhavn webhook, run the batch job, simulator failure
injection). **Data Reconciliation** page: choose type, period, partner/facility → *Run reconciliation* → exceptions.

## 11. Example workflows

1. *Partner schema change* (scenario S3): rejected run + drift → draft schema → admin approval → bulk reprocess →
   reconciliation 100 % (see [scenarios](../scenarios/Demonstration_Scenarios_and_Sample_RCAs.md)).
2. *API outage* (S5): simulator failure rate 0.5 → poll → retries and dead-lettered pages → restore → reprocess the
   `FETCH_FAILURE` entries → no gap in the data.
3. *Partner replay* (S2): partner sends a replay CSV for a window with lost events → upload → only the missing events
   are added (the rest are duplicates and ignored).

## 12. Relevant implementation files

`forgeops/partnersync/*.py`, `forgeops/api/routers/{partnersync,reconciliation}.py`,
`forgeops/ui/views/{integrations,reconciliation}.py`, models in `forgeops/db/models/partnersync.py`.
Tests: `tests/unit/test_schema_registry.py`, `tests/unit/test_partner_security_and_retry.py`,
`tests/integration/test_partnersync_flows.py`, `tests/integration/test_operations_tooling.py`, e2e journey.
