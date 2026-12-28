# 08 — PartnerSync Integration Handbook

How partner data enters ForgeOps, how it is validated, what happens when it fails, and how to recover. For the
module overview see [Module 2 — PartnerSync](03_Module_Documentation/02_PartnerSync.md); for operational procedures
see the runbooks in [11 — SOP and Operational Runbooks](11_SOP_and_Operational_Runbooks.md).

> The partner systems are **simulated** (fictional partners, synthetic data). The ForgeOps side — endpoints,
> validation, queues, retries, schema registry, reconciliation — is real and identical for real partners.

## 1. Integration catalogue

| Integration | Partner | Method / direction | Record types | Expected every | Latency SLA |
|---|---|---|---|---|---|
| `KAG-REST-PULL` | Kestrel (FAC-01 Penang, FAC-02 Ho Chi Minh City) | REST API, ForgeOps polls | production events | 5 min | 30 min |
| `ACW-CSV-BATCH` | Altamira (FAC-03 Guadalajara, FAC-04 Monterrey) | CSV files, drop folder or upload | events, daily summaries | 24 h | 27 h |
| `NDS-WEBHOOK` | Nordhavn (FAC-05 Wroclaw, FAC-06 Brno) | Signed webhooks pushed by the partner | events, serial manifests, shipping notices | 15 min | 15 min |
| `SPA-EVENT-STREAM` | Sundara (FAC-07 Chennai, FAC-08 Pune) | Event stream (queue + processor) | production events | 15 min | 30 min |
| `SPA-JSON-UPLOAD` | Sundara | JSON files (upload) | daily summaries, events | 24 h | 27 h |

## 2. The canonical model

Every partner format is mapped to four canonical record types:

| Record type | Canonical fields (required unless marked) |
|---|---|
| `PRODUCTION_EVENT` | event_uid, partner_code, facility_code, line_code, work_order_number, batch_number, serial_number, sku, stage (KITTING … PACKAGING, SCRAP), result (PASS/FAIL), event_timestamp (UTC), station_code, firmware_version (optional) |
| `PRODUCTION_SUMMARY` | partner_code, facility_code, line_code, work_order_number, production_date (local), shift (optional), completed_qty, scrap_qty (optional) |
| `SERIAL_MANIFEST` | partner_code, work_order_number, batch_number, serial_number, reported_at |
| `SHIPMENT_NOTICE` | partner_code, facility_code, shipment_number, destination_code, carrier, dispatched_at, lines (batch + quantity) |

## 3. Partner-specific workflows

### Kestrel (KAG) — REST polling
- **Endpoint:** `simulator://kag/v2/production-events` (in-process; the same API is browsable at
  `GET /simulator/KAG/v2/production-events?since=&page=&page_size=` with `Authorization: Bearer <partner api key>`).
- **Protocol:** ForgeOps sends `since=<cursor>` and pages through `page`/`page_size` (`has_more`). JSON, camelCase
  fields (`eventId`, `site`, `line`, `workOrder`, `lot`, `serialNo`, `model`, `operation`, `outcome`, `occurredAt`
  in UTC, `stationId`, optional `fw`) — schema **KAG v2.1**.
- **Reliability:** each page request is retried on 408/425/429/5xx and timeouts with exponential backoff and jitter
  (base 0.5 s, up to 5 attempts, capped at 4 s for interactive polls), honouring `Retry-After`. Every attempt is
  written to `api_request_logs`. A page that still fails becomes a `FETCH_FAILURE`-category DLQ entry (error code =
  the HTTP status, for example `HTTP_503`) and **the cursor is not advanced**, so nothing is skipped.
- **Run it:** *Partner Integrations → Ingest data → Poll Kestrel REST API now*, `POST /api/v1/partnersync/pull/KAG`,
  or `python -m forgeops.cli traffic`.
- **Failure injection** (demonstrations): *Ingest data → simulator settings* — failure rate, timeout rate, 429 every
  N requests, hard outage, devices per poll; `PUT /api/v1/partnersync/simulator`.

### Altamira (ACW) — CSV files
- **Format v2.0** (registered): one row per event — `record_id, facility, line, work_order, batch, serial, sku,
  stage, result, event_time (ISO-8601 with UTC offset), station, firmware`; daily summary files
  (`report_date, facility, line, work_order, shift, completed, scrap`).
- **Format v3.0** (the S3 scenario change): `serial → serial_number`, `event_time → event_timestamp` now
  `DD/MM/YYYY HH:MM:SS` local time with a separate `tz_offset`, `station → station_id`, new `operator_badge`.
- **Ingest:** drop files into `data\inbound\ACW\` and run the batch job (`python -m forgeops.cli batch-ingest --once`,
  the UI button, or the in-API scheduler), or upload in the UI / `POST /api/v1/partnersync/uploads`. The file name
  selects the record type (`summary`, `manifest`/`serial`, `asn`/`shipment`, otherwise events). Processed files are
  moved to `processed\` or `failed\` — never deleted.

### Nordhavn (NDS) — signed webhooks
- **Endpoint:** `POST /api/v1/partnersync/webhooks/NDS`.
- **Envelope:** `{"webhook_id", "event_type", "sent_at", "data"}` with event types `production.event` (list of
  events), `serial.manifest` (`wo`, `batch_no`, `serials[]`, `reported_at` — expanded into one record per serial) and
  `shipment.dispatched` (shipping notice with `lines`).
- **Signature:** `X-ForgeOps-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`; per-partner secret
  derived from `FORGEOPS_PARTNER_MASTER_SECRET` (`python -m forgeops.cli partner-credentials --partner NDS`); 5-minute
  tolerance; constant-time comparison. Missing/invalid/expired signatures → `401` (logged, not processed).
- **Idempotency:** a delivery whose body hash was already processed is acknowledged with 0 new records.
- **Try it:** *Ingest data → Send a signed Nordhavn webhook* or `POST /api/v1/partnersync/webhooks/NDS/test`.

### Sundara (SPA) — event stream and JSON files
- **Stream:** messages are written to `ingestion_records` with status RECEIVED (the queue) and consumed by the stream
  processor with `SELECT … FOR UPDATE SKIP LOCKED`, so several workers could consume safely without double
  processing. *Ingest data → Stream Sundara events*, `POST /api/v1/partnersync/stream/SPA/simulate`,
  `POST /api/v1/partnersync/stream/process`.
- **Format v1.0:** explicit `partner` field in every record (verified against the integration: `PARTNER_MISMATCH`,
  `MISSING_PARTNER_IDENTIFIER`), `event_ref`, `facility_code`, `line_code`, `work_order`, `batch`, `serial`, `sku`,
  `stage`, `result`, `ts`, `station`, optional `firmware_version`.

### Partner REST push (any partner with a REST integration)
`POST /api/v1/partnersync/partners/{code}/records` with `X-Partner-Api-Key` — for partners that push instead of being
polled. Body: `{"record_type", "records": [...], "source_name"}`.

## 4. Validation pipeline

For every record (each in its own savepoint):

| Step | Checks | Error codes (category) |
|---|---|---|
| 1. Parse | CSV row shape, JSON validity, object type | `MALFORMED_PAYLOAD` (SCHEMA_VALIDATION) |
| 2. Schema version | Required fields of an ACTIVE or DEPRECATED version present | `SCHEMA_MISMATCH` (SCHEMA_VALIDATION) |
| 3. Mapping | Required fields, types, formats (with time-zone companions), enums, minimums | `MISSING_REQUIRED_FIELD`, `TYPE_MISMATCH`, `FORMAT_MISMATCH`, `INVALID_ENUM`, `MISSING_PARTNER_IDENTIFIER` (SCHEMA_VALIDATION); `NEGATIVE_QUANTITY`, `VALUE_OUT_OF_RANGE`, `PARTNER_MISMATCH` (BUSINESS_RULE) |
| 4. References | Facility, line, work order, batch, SKU exist and belong together; serial format matches the product | `REFERENCE_NOT_FOUND`, `REFERENCE_MISMATCH`, `SERIAL_FORMAT_INVALID` (REFERENTIAL_INTEGRITY) |
| 5. Business rules | Plausible timestamps (event at most 10 min in the future and at most 45 days old; production date not in the future), non-negative quantities, positive shipment-line quantities, firmware version present on `FIRMWARE_FLASH` events | `INVALID_TIMESTAMP`, `NEGATIVE_QUANTITY` (BUSINESS_RULE); `MISSING_REQUIRED_FIELD` (SCHEMA_VALIDATION) |
| 6. Idempotency | Event id, serial ownership, summary key | identical → duplicate (ignored); conflicting → `EVENT_UID_CONFLICT`, `SERIAL_ALREADY_REGISTERED`, `SUMMARY_CONFLICT` (DUPLICATE_CONFLICT) |
| 7. Apply | Insert-only: events, devices (first event registers the serial), batch counters, reports, manifests, shipments (devices become SHIPPED) | unexpected errors → PROCESSING_ERROR (retryable) |

Run status: `COMPLETED` (all accepted or duplicates), `COMPLETED_WITH_ERRORS`, `FAILED` (nothing accepted),
`DUPLICATE` (same content already processed). The run's `error_summary` and `error_counts` say why.

## 5. Error handling and the dead-letter queue

- **Every** rejected record becomes a DLQ entry (`DLQ-NNNNNN`) with the raw payload, category, error code and message,
  attempts and (if retryable) the next retry time. Nothing is dropped.
- **Retryable** entries (`FETCH_FAILURE`, `PROCESSING_ERROR`) get a next-retry time on a schedule of 1, 2, 4 …
  minutes, capped at 1 hour, up to the maximum attempts. Due retries are executed whenever the scheduled batch job
  runs — inside the API when `FORGEOPS_SCHEDULER_ENABLED=true`, with `python -m forgeops.cli batch-ingest`, or with
  the *Run scheduled batch job* button. Validation failures are not retried automatically — the data or the schema
  must change first.
- **Reprocess** replays the stored payload through the full pipeline; success → REPROCESSED, failure → attempts + 1
  and the new error. **Corrected payload** (for an approved correction) — the before/after hashes are audited.
  **Bulk reprocess** by run, partner or error code (a filter is mandatory). **Discard** requires a reason (≥ 5
  characters) and keeps the entry as DISCARDED.
- Reprocessing can never overwrite good data: identical records are recognised as duplicates; conflicting ones are
  rejected again.

## 6. Schema registry and drift

- Versions per partner and record type: **ACTIVE** (one), **DEPRECATED** (still accepted, so facilities can migrate
  at different times), **PROPOSED** (awaiting approval), **REJECTED**.
- **Drift detection** after each run compares the received records with the expected (active) version:
  `MISSING_REQUIRED_FIELD`, `UNEXPECTED_FIELD`, `POSSIBLE_RENAME` (a missing required field and a new field whose
  names are similar — similarity ≥ 0.6 — e.g. `serial` → `serial_number`), `TYPE_MISMATCH`, `FORMAT_MISMATCH`,
  `MALFORMED_PAYLOAD`; each with affected record counts, samples and a suggested mapping.
- **Draft from drift** (`POST /schemas/from-drift`, *Draft schema* button): applies the suggested renames, infers
  new date/time formats from the quarantined values (and a companion UTC-offset field such as `tz_offset`), lists
  unmapped new fields, and creates the next major version as PROPOSED. Analysts may draft; only administrators
  approve or reject.
- **Approval** makes the version ACTIVE and the previous one DEPRECATED, and marks the explained drift resolved. Then
  bulk-reprocess the run's DLQ entries.

## 7. Monitoring

| Status | Rule |
|---|---|
| DOWN | ≥ 5 requests in the last hour and ≥ 50 % failed |
| STALE | No successful exchange for more than max(3 × expected frequency, 60 min) |
| DEGRADED | Error rate ≥ 10 % in the window, p95 latency > 2 s, p95 arrival lag above the SLA, open schema drift, or new DLQ entries |
| HEALTHY | Within all thresholds |
| UNKNOWN | No traffic recorded |

Every status lists its reasons. *Health & traffic* shows request volume, errors and latency over time and status-code
breakdowns. Without traffic, integrations correctly decay to STALE — `start.ps1` and `python -m forgeops.cli traffic`
generate one round of live simulated traffic.

## 8. Reconciliation

| Type | Key | Compared | Outcomes |
|---|---|---|---|
| `PARTNER_VS_INTERNAL_PRODUCTION` | facility, line, work order, local day | partner completed units vs PACKAGING PASS devices | MATCHED, MISMATCHED, MISSING_INTERNAL, MISSING_PARTNER |
| `SERIAL_MANIFEST_VS_REGISTRY` | serial + manifest batch | declared serials vs registered devices | MATCHED, MISSING_INTERNAL, MISMATCHED (registered to another batch/partner) |
| `PRODUCTION_VS_SHIPMENT` | batch | dispatched units vs completed units | MATCHED, MISMATCHED (direction OVER/UNDER_SHIPPED) |
| `EXPECTED_VS_RECEIVED_EVENTS` | batch | 7 events per device (or per partner-reported unit) vs received | MATCHED, MISSING_INTERNAL, DUPLICATE |

Period up to 92 days; percentage = matched keys / keys checked × 100; only exceptions are stored; `preview`
computes without saving. Partner-vs-internal runs only for partners that send summaries (ACW, SPA).

## 9. Recovery procedures

| Situation | Procedure |
|---|---|
| Partner changed its format | Drift → *Draft schema* → confirm with partner → admin approval → bulk reprocess the run → reconcile ([runbook](../knowledge_base/runbook-partner-schema-changes.md)) |
| Partner API outage | Retries + dead-lettered pages → after recovery, the next poll resumes from the unchanged cursor; reprocess `FETCH_FAILURE` entries (or let the scheduler retry) ([runbook](../knowledge_base/runbook-partner-integration-failures.md)) |
| Lost events for a window | Ask the partner for a replay file → upload → only missing events are added (duplicates ignored) → reconcile ([runbook](../knowledge_base/runbook-missing-production-data.md)) |
| Duplicate serials | Fix the allocation → partner relabels → reprocess with corrected payloads → verify DQ-001 ([runbook](../knowledge_base/runbook-duplicate-serial-numbers.md)) |
| Webhook signature failures | Partner secret rotation incomplete → partner fixes senders → failed deliveries are re-sent by the partner (they were never processed) |
| Stream stalled | Partner restarts the connector → queued and late events are processed → confirm with SQL-12/SQL-18 ([runbook](../knowledge_base/runbook-delayed-data-synchronisation.md)) |

## 10. Command-line operations

```powershell
python -m forgeops.cli batch-ingest --once          # process the drop folders once (files moved, never deleted)
python -m forgeops.cli batch-ingest --interval 300  # keep polling the drop folders
python -m forgeops.cli traffic                      # one round of live simulated partner traffic
python -m forgeops.cli partner-credentials --partner NDS   # derived webhook secret and API key (local admin use)
```
