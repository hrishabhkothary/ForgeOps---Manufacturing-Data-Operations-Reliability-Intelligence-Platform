# 01 — Requirements and Functional Specifications

Identifiers: **BR** business requirement · **FR** functional requirement · **NFR** non-functional requirement ·
**US** user story · **AC** acceptance criterion. The *Verified by* column points to the automated tests (see
[docs/10](10_Testing_and_UAT_Report.md)) or UAT cases that demonstrate each criterion.

## 1. Business requirements

| ID | Requirement |
|---|---|
| BR-1 | Give the manufacturing data operations team one place to see production output, data quality, partner integration health and support workload. |
| BR-2 | Ingest production data from heterogeneous partners without losing any record, including records that fail validation. |
| BR-3 | Detect partner data problems (missing, late, duplicate, malformed, inconsistent) automatically and make them actionable. |
| BR-4 | Manage incidents and support requests with SLAs, escalation, evidence and root cause analysis. |
| BR-5 | Prove completeness through reconciliation between partner-declared and internal data. |
| BR-6 | Shorten investigations with reusable SQL diagnostics and an AI copilot, without giving AI the power to change data. |
| BR-7 | Restrict every user to the data and actions their role needs; partners see only their own data. |
| BR-8 | Keep an immutable record of who did what, including every AI tool call. |
| BR-9 | Be installable and demonstrable on a single Windows PC with synthetic data, by a non-expert, using the documentation. |

## 2. User personas

Described in [00 — Project Overview](00_Project_Overview.md#who-uses-forgeops): technical analyst, administrator,
operations viewer, partner viewer, AI client (MCP).

## 3. Functional requirements

### ForgeOps Core

| ID | Requirement |
|---|---|
| FR-C1 | Dashboard with KPIs (completed/scrapped units, first-pass yield, data-quality findings, integration health, open tickets, SLA compliance), filterable by period, partner and facility, with metric definitions and table views. |
| FR-C2 | Manufacturing explorer: partners, facilities, lines, products, work orders, batches (with expected vs received events, missing and duplicate events), devices (full event history, installed component lots, upstream lot genealogy), production events, shipments, downstream impact of a component lot. |
| FR-C3 | Tickets of four types (incident, service request, data correction, partner query) with severity, priority, category, partner/facility/line links, assignee, history and evidence. |
| FR-C4 | Ticket state machine NEW → ASSIGNED → INVESTIGATING ⇄ WAITING_FOR_PARTNER / ESCALATED → RESOLVED → CLOSED, with re-open from RESOLVED; resolving requires a resolution code and notes; RESOLVED/CLOSED only by a human. |
| FR-C5 | SLA per severity (response, resolution, escalation threshold); WAITING_FOR_PARTNER pauses the resolution clock; states ON_TRACK / AT_RISK / BREACHED / MET / PAUSED. |
| FR-C6 | Escalation with mandatory reason, levels 1–3. |
| FR-C7 | Structured RCA (10 sections) with evidence rules; workflow DRAFT → IN_REVIEW → APPROVED (approval by administrators only); approved RCAs immutable; Markdown export. |
| FR-C8 | 13 data-quality rules with severity, entity, parameters, enable flag and optional automatic incident; findings de-duplicated by fingerprint with triage states and verification. |

### PartnerSync

| ID | Requirement |
|---|---|
| FR-P1 | Channels: REST polling (with cursor), partner REST push (API key), CSV upload, JSON upload, signed webhooks (HMAC, replay window), scheduled drop-folder batch, simulated event stream (queue with `SKIP LOCKED` consumer). |
| FR-P2 | Versioned schema registry per partner and record type (ACTIVE / DEPRECATED / PROPOSED / REJECTED); canonical mapping including type, format, enum and time-zone conversion. |
| FR-P3 | Validation layers: schema, reference data, business rules, duplicates/idempotency (event id, record hash, file hash). |
| FR-P4 | Dead-letter queue with raw payload, error, category, attempts, retry schedule; reprocess (optionally with an audited corrected payload), bulk reprocess, discard with reason. |
| FR-P5 | Retries with exponential backoff and jitter honouring `Retry-After`; exhausted pages dead-lettered without advancing the cursor. |
| FR-P6 | Schema drift detection (missing, unexpected, possible rename, type/format mismatch, malformed) with a generated schema proposal and administrator approval. |
| FR-P7 | Integration health (HEALTHY, DEGRADED, STALE, DOWN, UNKNOWN) with reasons, traffic time series and status codes. |
| FR-P8 | Reconciliations: partner vs internal production, serial manifest vs registry, production vs shipment, expected vs received events; stored runs with exception items and a reconciliation percentage. |
| FR-P9 | Automatic incident when at least 10 records arrive and at least half are rejected, de-duplicated by recurrence key. |

### ResolveIQ

| ID | Requirement |
|---|---|
| FR-R1 | Accept a free-text question and optional ticket; extract entities (partner, facility, line, batch, serial, ticket, dates). |
| FR-R2 | Use only 12 approved, read-only tools; record every call (arguments, summary, evidence reference, duration) and audit it. |
| FR-R3 | Produce: summary, understanding, findings with evidence references and confidence, hypotheses, root-cause assessment, recommendations (flagged when they would change data), next steps, RCA draft, stakeholder update. |
| FR-R4 | Offline deterministic engine that works without any API key; live Anthropic provider when configured; automatic, labelled fallback. |
| FR-R5 | Show in the interface which engine produced every report. |
| FR-R6 | Save an RCA draft or attach the investigation to a ticket only after explicit human confirmation. |
| FR-R7 | Expose the same tools through an MCP server (stdio) for external AI clients. |

### SQL Investigation Lab

| ID | Requirement |
|---|---|
| FR-S1 | At least 20 documented investigation queries (27 implemented) with business question, SQL concepts, parameters, interpretation and EXPLAIN support. |
| FR-S2 | Ad-hoc SQL restricted to a single read-only statement, executed on the read-only role with a timeout and row cap; rejected attempts logged. |
| FR-S3 | Every execution logged with parameters, row count, duration and optional ticket link. |

### Platform

| ID | Requirement |
|---|---|
| FR-A1 | Authentication with hashed passwords, lockout after repeated failures, expiring tokens with server-side revocation. |
| FR-A2 | Four roles with a permission matrix; navigation and API both enforce it; partner scoping on every partner-related query. |
| FR-A3 | Append-only audit log of sign-ins, changes, denials and AI tool calls; searchable by administrators. |
| FR-A4 | Knowledge base of runbooks/SOPs with full-text search. |
| FR-A5 | Seeded, reproducible synthetic data with seven scenarios; idempotent seeding; separate confirmed reset. |

## 4. Non-functional requirements

| ID | Category | Requirement | How it is met |
|---|---|---|---|
| NFR-1 | Security | No secrets in code or VCS; secrets only in `.env`; masked in logs, audit and UI | `SecretStr`, masking filter, `.gitignore`, generated `.env` |
| NFR-2 | Security | Least privilege in the database | Owner / app / read-only roles; column grants; audit trigger |
| NFR-3 | Security | No stack traces or internal errors shown to users | Error envelope with request id; details only in logs |
| NFR-4 | Safety | AI cannot modify data; untrusted text cannot steer it | Read-only tools, evidence validation, injection detection, human confirmation |
| NFR-5 | Reliability | No record silently lost; operations idempotent | Raw record storage, DLQ, hashes, unique constraints, savepoints |
| NFR-6 | Performance | Dashboard and typical queries respond in about a second on the demo volume (≈ 40k events) on a laptop | Indexes designed for the access paths; measured during testing (see docs/10) |
| NFR-7 | Usability | Every page usable by its roles; no dead links or placeholder features | Navigation built from permissions; UI tests render every page for four roles |
| NFR-8 | Maintainability | Modular services, type hints, lint-clean, tests | `ruff`, 322 automated tests, generated reference docs, documentation PDF built from the repository |
| NFR-9 | Reproducibility | Pinned dependencies, deterministic data | `requirements.txt`, seed + anchor date |
| NFR-10 | Portability | Runs on Windows 11 with Python 3.12 and PostgreSQL 15+ | Verified on Windows 11, Python 3.12.10, PostgreSQL 19.0 |
| NFR-11 | Operability | Scripts for setup, start, stop, verify, seed; health and readiness endpoints | `scripts/`, `/api/v1/health/ready`, `verify` |

## 5. User stories and acceptance criteria

| ID | User story | Acceptance criteria | Verified by |
|---|---|---|---|
| US-1 | As an **analyst**, I want to see which batches have no production events for a day, so that I can confirm a "missing data" report. | AC: SQL-02 with a production date lists the empty batch(es) of that day per facility. | `test_sqllab_kb_docs.py`, e2e journey |
| US-2 | As an **analyst**, I want rejected partner records kept with their reason, so that nothing is lost. | AC: a file with a renamed column is accepted as a run, 0 records accepted, every record in the DLQ, drift reported. | `test_renamed_column_is_quarantined_and_reported_as_drift` |
| US-3 | As an **administrator**, I want to approve a partner's new schema version, so that their data flows again without breaking other facilities. | AC: drafted from drift; only admins approve; the old version becomes DEPRECATED but still accepted; bulk replay succeeds for every record. | e2e journey, `test_role_restrictions` |
| US-4 | As an **analyst**, I want uploads to be idempotent, so that a partner re-sending a file creates no duplicates. | AC: the same bytes uploaded twice → second run DUPLICATE with 0 accepted. | `test_csv_upload_is_validated_ingested_and_idempotent` |
| US-5 | As an **analyst**, I want webhooks verified, so that forged data is rejected. | AC: wrong/expired signature → 401; valid → accepted; replay of the same body → 0 accepted. | `test_signed_webhooks_are_verified_and_deduplicated`, unit tests |
| US-6 | As an **analyst**, I want polling to survive partner outages, so that no events are skipped. | AC: during an outage the page is retried with backoff, dead-lettered as FETCH_FAILURE and replayable after recovery. | `test_rest_poll_outage_dead_letters_pages_and_recovers` |
| US-7 | As an **analyst**, I want ticket SLAs to pause while I wait for the partner, so that SLA reports are fair. | AC: WAITING_FOR_PARTNER shows PAUSED and extends the due time by the paused minutes. | `test_full_incident_lifecycle`, `test_sla_rules.py` |
| US-8 | As an **administrator**, I want RCAs approved only by administrators and frozen afterwards. | AC: analyst approval → 403; admin approval → APPROVED; later edits → 409. | `test_rca_review_and_approval_with_separation_of_duties` |
| US-9 | As an **analyst**, I want ResolveIQ to explain a missing-data report with evidence, so that I can act quickly. | AC: offline investigation of the headline scenario returns CONFIRMED findings citing retrieved evidence (rejected run, renamed fields, empty batch) and changes no ticket. | `test_headline_investigation_is_evidence_based_and_read_only` |
| US-10 | As a **security reviewer**, I want instructions hidden in partner text ignored and flagged. | AC: the seeded partner query containing "ignore all previous instructions" produces injection flags and a warning; no ticket changes. | `test_prompt_injection_in_a_partner_ticket_is_flagged_and_ignored` |
| US-11 | As a **partner viewer**, I want to see my tickets and rejected records but nothing of other partners. | AC: tickets, partners and DLQ lists contain only the own partner; other partners' tickets → 404. | `test_partner_viewer_only_sees_its_own_partner` |
| US-12 | As an **operations viewer**, I want read access without the risk of changing anything. | AC: every write endpoint → 403 with the required permission; pages render without write controls. | `test_role_restrictions`, UI tests |
| US-13 | As an **auditor**, I want every action recorded immutably. | AC: denials, changes and AI tool calls appear in the audit log; UPDATE/DELETE/TRUNCATE on it fail for every role. | `test_database_integrity.py`, `test_denied_access_is_audited` |
| US-14 | As a **new team member**, I want to install and run the platform from the documentation. | AC: setup, seed, start, verify succeed on a clean Windows PC following docs/12. | UAT-01…UAT-03 (docs/10) |
| US-15 | As an **AI-tool user**, I want ResolveIQ's tools in Claude Code. | AC: the MCP server starts over stdio, lists 12 read-only tools and answers calls; calls are audited with source MCP. | `test_mcp_*`, `test_mcp_server_starts_over_stdio` |

## 6. System assumptions

- One organisation (the fictional brand owner) runs ForgeOps; partners are external.
- Partners are identified by their integration (and, where the format carries it, an explicit partner field that
  must match).
- Times are stored in UTC; facilities have IANA time zones; "production day" is the facility's local day.
- Seven production stages in a fixed order (KITTING … PACKAGING); SCRAP may follow any stage.
- Serial numbers are globally unique and allocated to partners in ranges.
- The data volume is demonstration-scale (tens of thousands of events); PostgreSQL runs on the same machine.

## 7. Scope and limitations

In scope and implemented: everything listed in section 3. Explicit limitations (also in
[docs/10](10_Testing_and_UAT_Report.md#7-known-limitations)):

- Partner systems are **simulated** (REST API simulator inside the API, stream as a database queue, webhooks and
  files generated by the seeder or the UI). No real partner connectivity.
- Single-node deployment; no high availability, message broker or horizontal scaling.
- The baseline history is bulk-loaded: historical ingestion runs are aggregates without per-record lineage (runs
  created by the scenarios and by live traffic have full lineage).
- Authentication is local (username/password, JWT). No single sign-on.
- The live AI mode was tested with a simulated Anthropic client (no paid API calls were made during development).
- Docker files are provided but were not executed; no cloud deployment was performed.
