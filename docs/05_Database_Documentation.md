# 05 — Database Documentation

**Column-level reference** (every table, column, type, nullability, default, key, foreign key, index and
constraint, plus per-domain ER diagrams) is generated from the models:
[reference/database_schema_reference.md](reference/database_schema_reference.md). This document explains the
design.

## 1. Database architecture

| Aspect | Design |
|---|---|
| Engine | PostgreSQL (tested 19.0; 15+ supported), database `forgeops` (+ `forgeops_test` for tests) |
| Schema | `public`, 44 tables in 7 domains, created only through Alembic migrations |
| Keys | Surrogate integer `id` primary keys; business identifiers (serials, ticket numbers, run ids) are separate **unique** columns |
| Time | Every timestamp is `TIMESTAMP WITH TIME ZONE` stored in UTC; facilities carry an IANA time zone for local production days |
| Domain values | `VARCHAR` + named `CHECK` constraints (not native PostgreSQL enums) — adding a value is a simple migration |
| JSON | `JSONB` for raw partner payloads, evidence, RCA list sections, audit details, integration config |
| Text search | Generated `tsvector` columns with GIN indexes on `support_tickets` and `kb_articles` |
| Business numbers | Sequences starting at 1000: `ticket_number_seq` (FOPS-INC/REQ/DCR/PQY-NNNNNN), `dq_finding_number_seq` (DQF-), `dlq_number_seq` (DLQ-), `business_run_number_seq` (ING-, REC-, DQR-, SQLR-, RIQ-) |
| Roles | `forgeops_owner` (DDL), `forgeops_app` (DML; audit append-only), `forgeops_readonly` (SELECT; forced read-only; no credential columns) |
| Integrity | Unique serials, unique event ids, unique (partner, line, work order, date, shift) reports, one ACTIVE schema per partner and record type (partial unique index), CHECK constraints on quantities and states |
| Immutability | Triggers reject UPDATE/DELETE/TRUNCATE on `audit_logs` for every role |

## 2. ER diagram (core entities)

```mermaid
erDiagram
    manufacturing_partners ||--o{ facilities : operates
    facilities ||--o{ production_lines : has
    product_models ||--o{ work_orders : "built as"
    facilities ||--o{ work_orders : plans
    work_orders ||--o{ production_batches : "split into"
    production_lines ||--o{ production_batches : runs
    production_batches ||--o{ devices : contains
    devices ||--o{ production_events : "has stage events"
    devices ||--o{ device_components : "built with"
    component_lots ||--o{ device_components : supplies
    component_lots ||--o{ component_lot_genealogy : "input of"
    devices }o--o{ shipment_lines : "shipped via batch"
    shipments ||--o{ shipment_lines : contains
    manufacturing_partners ||--o{ serial_allocations : "allocated"
    manufacturing_partners ||--o{ partner_integrations : "connected by"
    partner_integrations ||--o{ ingestion_runs : produces
    ingestion_runs ||--o{ ingestion_records : "stores raw"
    ingestion_runs ||--o{ dead_letter_events : quarantines
    ingestion_runs ||--o{ schema_drift_events : reveals
    manufacturing_partners ||--o{ integration_schemas : "versioned schemas"
    support_tickets ||--o| incident_details : "is incident"
    support_tickets ||--o{ ticket_activities : history
    support_tickets ||--o{ ticket_evidence : evidence
    support_tickets ||--o| rca_reports : "root cause"
    dq_rules ||--o{ dq_findings : detects
    dq_findings }o--o| support_tickets : "raises"
    users ||--o{ support_tickets : assigned
    resolveiq_investigations ||--o{ resolveiq_tool_calls : "made"
```

Per-domain diagrams with keys are in the [generated reference](reference/database_schema_reference.md).

## 3. Table-by-table explanation

### Reference data
| Table | Purpose |
|---|---|
| `regions` | Geographic grouping (Americas, EMEA, APAC) |
| `manufacturing_partners` | The four fictional EMS partners (code, name, status, contacts) |
| `facilities` | Eight partner sites with country, city, IANA time zone, daily capacity |
| `production_lines` | Three lines per facility (`FAC04-L01`), stations per stage |
| `product_models` | Five fictional products with SKU and serial prefix |
| `firmware_releases` | Firmware per product with approval status (APPROVED / PENDING / REVOKED) |

### Production
| Table | Purpose |
|---|---|
| `work_orders` | Planned quantity per product and facility |
| `production_batches` | One batch per line, work order, production day (local) and shift; planned/completed/scrapped quantities |
| `devices` | Serialised units; `serial_number` globally unique; status IN_PRODUCTION / PASSED / FAILED / SCRAPPED / SHIPPED |
| `production_events` | The high-volume fact table: one row per device stage event (`event_uid` unique, factory timestamp, received timestamp, station, result, source channel, ingestion run) |
| `component_lots`, `component_lot_genealogy` | Supplier lots and which lots were built from which (graph for recursive traceability) |
| `device_components` | Which lot of each component type is installed in each device |
| `serial_allocations` | Serial ranges allocated to partners/facilities per product (overlaps are DQ-013) |
| `shipments`, `shipment_lines` | Advance shipping notices and the quantity per batch |

### PartnerSync
| Table | Purpose |
|---|---|
| `partner_integrations` | Five integrations: method, direction, endpoint, expected frequency and latency SLA, retry policy, cursor |
| `integration_schemas` | Versioned field specifications per partner and record type; status ACTIVE / DEPRECATED / PROPOSED / REJECTED |
| `ingestion_runs` | One per file, webhook delivery, poll or stream batch: channel, hash, counts, status, schema version, error summary |
| `ingestion_records` | Every received record as received (raw JSONB), its hash, outcome and errors; queue for the stream processor |
| `api_request_logs` | Every partner API exchange: direction, status code, latency, attempt, outcome |
| `dead_letter_events` | Quarantined records and failed fetches with payload, category, error, attempts, retry schedule, resolution |
| `schema_drift_events` | Observed schema differences with suggested mappings |
| `partner_production_reports` | Partner-declared completed/scrapped units per line, work order, day and shift |
| `partner_serial_manifests` | Serials a partner declares for a batch |
| `reconciliation_runs`, `reconciliation_items` | Reconciliation results and their exceptions |

### Support
| Table | Purpose |
|---|---|
| `sla_policies` | Response, resolution and escalation targets per severity |
| `support_tickets` | All ticket types, state, SLA bookkeeping (due dates, pause), escalation level, recurrence key, FTS vector |
| `incident_details` | Incident-only attributes (impact, affected records/units, detection method, affected systems) |
| `ticket_activities` | Append-only history: creation, status changes, assignments, notes (internal or partner-visible), evidence, escalations, RCA updates |
| `ticket_evidence` | References to runs, findings, DLQ entries, SQL runs, investigations, URLs |
| `rca_reports` | Structured RCA (JSONB list sections), status, version, author (+ `author_user_id` for separation of duties), reviewer |

### Data quality, security, intelligence
| Table | Purpose |
|---|---|
| `dq_rules`, `dq_runs`, `dq_findings` | Rule catalogue, executions, de-duplicated findings (unique rule + fingerprint) |
| `users` | Accounts, role, partner, lockout fields (CHECK: partner viewers must have a partner) |
| `revoked_tokens` | Logout denylist by token `jti` |
| `audit_logs` | Append-only audit trail (trigger-protected) |
| `kb_articles` | Runbooks/SOPs with FTS vector |
| `sql_query_runs` | Every SQL Lab execution (also rejected attempts) |
| `resolveiq_investigations`, `resolveiq_tool_calls` | Investigations, reports and every tool call |
| `seed_metadata` | Marks the database as seeded (profile, seed, anchor date, counts) |

## 4. Keys, relationships, indexes and constraints — highlights

| Object | Why it exists |
|---|---|
| `uq_devices_serial_number` | A serial can belong to only one device — the anchor of duplicate-serial detection |
| `uq_production_events_event_uid` | Idempotency of partner events |
| `ix_production_events_line_ts`, `ix_production_events_device_ts`, `ix_production_events_batch_type`, `ix_production_events_received_at` | The four access paths: line timelines, device history, batch completeness, arrival lag |
| `uq_integration_schemas_one_active`: partial unique index on `(partner_id, record_type) WHERE status = 'ACTIVE'` | Exactly one active version |
| `ix_ingestion_records_queue`: partial index on `ingestion_records (received_at) WHERE status = 'RECEIVED'` | Small, fast stream queue for `FOR UPDATE SKIP LOCKED` |
| `uq_dq_findings_rule_id` (rule_id + fingerprint) | One finding per problem, however often it is detected |
| `ix_support_tickets_search`, `ix_kb_articles_search` (GIN on the generated `search_vector`) | Full-text search of tickets and runbooks |
| `ix_production_batches_line_date` | Daily completeness checks per line |
| CHECK constraints (`ck_*`) | Every enumerated value and quantities ≥ 0 — the database rejects impossible states |

## 5. Sample SQL queries

All 27 documented investigations are in the [SQL Investigation Handbook](07_SQL_Investigation_Handbook.md). Three
small examples that illustrate the model:

```sql
-- Device history in business order (one row per stage event)
SELECT e.event_type, e.result, e.event_timestamp, e.station_code, e.received_at - e.event_timestamp AS arrival_lag
  FROM production_events e JOIN devices d ON d.id = e.device_id
 WHERE d.serial_number = 'HB2-001400038'
 ORDER BY e.event_timestamp;

-- Open dead-letter entries by partner and error
SELECT p.partner_code, d.error_code, count(*)
  FROM dead_letter_events d JOIN manufacturing_partners p ON p.id = d.partner_id
 WHERE d.status IN ('OPEN', 'RETRY_SCHEDULED')
 GROUP BY 1, 2 ORDER BY 3 DESC;

-- Tickets matching words, ranked (generated tsvector + GIN index)
SELECT ticket_number, title, ts_rank(search_vector, websearch_to_tsquery('english', 'schema change ACW')) AS rank
  FROM support_tickets
 WHERE search_vector @@ websearch_to_tsquery('english', 'schema change ACW')
 ORDER BY rank DESC LIMIT 5;
```

## 6. Migration methodology

- Models in `forgeops/db/models/` are the source of truth; migrations in `forgeops/db/migrations/versions/` are
  generated with `alembic revision --autogenerate`, then **reviewed and edited** (objects autogenerate cannot see —
  sequences, trigger functions, triggers — are added by hand, with matching downgrades).
- A naming convention (`ix_`, `uq_`, `ck_`, `fk_`, `pk_` prefixes; ≤ 63 characters) gives every constraint a stable,
  predictable name.
- Migrations always run as the **owner** role (`python -m forgeops.cli migrate`); `env.py` re-applies the role
  privileges after every upgrade, so a new table is never accidentally writable by the read-only role.
- History: `0001` initial schema (44 tables, sequences, audit triggers); `0002` `rca_reports.author_user_id`
  (separation of duties for RCA approval). Check the state with `python -m forgeops.cli migration-status`.
- A test (`test_models_and_migrations_describe_the_same_schema`) runs Alembic's comparison against the migrated
  test database and fails if models and migrations ever diverge; the test fixture also exercises every downgrade
  (reset to base, then upgrade).
- Destructive reset exists only as `scripts/reset_database.ps1` / `python -m forgeops.cli reset-db --confirm
  "RESET <database>"`.

## 7. Seed-data methodology

- **Deterministic:** `python -m forgeops.cli seed --profile {small|default|large} --seed 42 --anchor-date YYYY-MM-DD`.
  The same seed and anchor date always produce identical data (a seeded `random.Random`, no wall-clock inputs).
- **Profiles:** small (7 days, 1 line/facility), default (21 days, 2 lines), large (30 days, 3 lines).
- **Baseline:** reference data, work orders, batches, devices, events with realistic stage timings, yields,
  scrap, component lots and genealogy, serial allocations, shipments, partner reports and manifests, API traffic
  history, historical ingestion runs — bulk-inserted in 5,000-row chunks.
- **Scenarios through the real services:** a frozen clock (`timeutils.frozen_time`) replays the seven scenarios in
  chronological order *through the production code paths* — webhooks are signed and verified, files are parsed and
  validated, the poller retries against the simulator, data-quality runs and reconciliations execute, tickets move
  through the state machine, RCAs are written and approved. The demo data is therefore produced by the same logic
  that handles real data.
- **History:** 13 historical ticket templates (some recurring), open requests and a partner query containing a
  prompt-injection attempt.
- **Safety:** one transaction (all or nothing); skipped if `seed_metadata` exists; refuses to run on a database that
  contains data without seed metadata, and when `FORGEOPS_ENV=production`.
- **Default volumes** (seed 42, anchor 2026-12-27): 8 facilities, 24 lines, 48 work orders, 352 batches, ≈ 6,000
  devices, ≈ 41,600 production events, ≈ 17,800 installed components, 161 shipments, 1,511 manifest serials,
  ≈ 14,900 API request logs, ≈ 1,230 ingestion runs, ≈ 300 dead-letter entries, 27 tickets, 21 data-quality findings,
  13 runbooks.
