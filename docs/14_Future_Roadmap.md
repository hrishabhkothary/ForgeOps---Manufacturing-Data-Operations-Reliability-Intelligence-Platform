# 14 — Future Roadmap

Everything in this document is **proposed, not implemented**. Each item starts from what ForgeOps does today and
explains why and how it would evolve.

| Area | Implemented today | Proposed |
|---|---|---|
| Event processing | Database-backed stream queue (`ingestion_records`, `FOR UPDATE SKIP LOCKED`), in-process stream processor | Kafka (or another log-based broker) |
| Log search | `api_request_logs`, `ingestion_runs`, audit log in PostgreSQL; FTS for tickets and runbooks | Elasticsearch/OpenSearch for logs and payloads |
| Processing scale | Single process, set-based SQL | Separate workers; partitioning; distributed jobs for very large reconciliations |
| Cloud integrations | Local drop folders, uploads, webhooks, REST polling | Object-storage drops, SFTP, EDI, cloud identity |
| AI | Read-only copilot, offline engine, Anthropic provider, MCP (stdio) | Human-approved actions, scheduled investigations, evaluations, remote MCP |
| Partner integration | HMAC webhooks, derived API keys, schema registry with drift proposals | Per-partner rotation, OAuth2/mTLS, schema contracts (JSON Schema/Avro), partner portal |
| Access governance | Local users, 4 roles, 23 permissions, partner scoping, audit | SSO (OIDC/SAML), MFA, SCIM, attribute-based access, access reviews |

## 1. Kafka-based event processing

- **Why:** the database queue is correct and simple, but at tens of millions of events per day the queue table, its
  index churn and the single consumer become limits; partners and internal consumers would also benefit from a
  replayable event log.
- **Design:** one topic per record type, partitioned by facility (preserves per-facility order); producers = the
  ingestion endpoints (validated canonical records) and partner connectors; consumers = the apply step, data-quality
  detectors (streaming versions of DQ-005/008/010), reconciliation aggregates. Exactly-once is approximated with the
  existing idempotency keys (`event_uid`, record hash).
- **Keep:** the DLQ semantics, schema registry and audit trail (a Kafka schema registry would complement, not
  replace, ForgeOps' partner schema registry).
- **Prerequisites:** containerised deployment, monitoring of consumer lag (becomes a new integration health input).

## 2. Elasticsearch / OpenSearch for log search

- **Why:** investigations often start with "find every request/payload mentioning serial X across all partners".
  PostgreSQL FTS covers tickets and runbooks; raw payloads and request logs at scale need an inverted index with
  retention tiers.
- **Design:** ship `api_request_logs`, ingestion records and application logs (already structured JSON) via a log
  pipeline; keep PostgreSQL as the system of record; add a ResolveIQ tool `search_partner_payloads` (read-only,
  bounded, audited) on top.

## 3. More advanced distributed processing

- **Why:** year-long reconciliations and genealogy analyses over billions of rows exceed a single database session's
  comfortable runtime.
- **Design:** first partition `production_events` and `api_request_logs` by month and add a read replica (cheap,
  high impact); then move heavy batch analytics to scheduled jobs (for example Polars/DuckDB on Parquet exports, or
  Spark if volumes demand) writing summary tables back.

## 4. Additional cloud integrations

- Object-storage drop zones (Azure Blob / S3 / GCS) with event notifications replacing the local drop folder;
  SFTP for partners that cannot call APIs; EDI (for example ASN 856) translation into `SHIPMENT_NOTICE`.
- Cloud secret stores and managed identities for all credentials.

## 5. Expanded AI agent workflows

- **Human-approved actions:** ResolveIQ proposes a concrete action ("reprocess DLQ entries of run X", "draft schema
  from run Y") into an *approval queue*; a user with the right permission reviews the exact parameters and executes
  it under their own identity. The AI still never executes writes itself.
- **Proactive investigations:** when an auto incident is raised (SEV1/SEV2), run the offline engine automatically and
  attach the report as evidence (read-only, cheap); optionally a live investigation subject to budget rules.
- **Evaluation suite:** a fixed set of scenario questions with expected findings and evidence references, run against
  both engines on every release to detect regressions in reasoning quality and safety (prompt-injection cases).
- **Remote MCP:** streamable HTTP transport with OAuth, per-user identity instead of a service account, so tool calls
  carry the real user's permissions.

## 6. Advanced partner integrations

- Per-partner secret and API-key rotation with overlap windows (today all derive from one master secret).
- OAuth2 client-credentials for partner REST APIs; mutual TLS for webhooks.
- Schema contracts: partners publish JSON Schema/Avro definitions; ForgeOps validates changes *before* they go live
  (contract tests in the partner's pipeline) — turning scenario S3 from an incident into a review.
- Partner self-service portal: partners view their rejected records (already possible read-only), upload corrected
  files and see reconciliation results.

## 7. More comprehensive access governance

- SSO via OIDC/SAML with group-to-role mapping; MFA enforced by the identity provider.
- SCIM provisioning and automatic deprovisioning.
- Attribute-based rules (for example facility-scoped analysts, time-bound elevated access for incident work).
- Periodic access reviews with reports from the audit log; export of audit data to WORM storage.

## Prioritisation (suggested)

1. Production hardening needed by any real deployment: SSO, TLS, secret store, rate limiting at the proxy, monitoring.
2. Partitioning + read replica (cheap scalability).
3. Human-approved AI actions and the evaluation suite (highest value for analysts, keeps the safety model).
4. Schema contracts and per-partner rotation (prevents the most expensive incidents).
5. Kafka and log search when volumes justify the operational cost.
