# 17 — Glossary and Frequently Asked Questions

## 1. Glossary

| Term | Meaning in ForgeOps |
|---|---|
| **Anchor date** | The "today" of the generated demo data (default: today minus 9 hours, UTC). The *data reference date* is the day before it — "yesterday" in the demo scenarios |
| **API key (partner)** | Secret a partner sends in `X-Partner-Api-Key` to push records; derived per partner from `FORGEOPS_PARTNER_MASTER_SECRET` |
| **ASN / shipping notice** | Advance shipping notice: the partner's declaration of what was dispatched (record type `SHIPMENT_NOTICE`) |
| **Audit log** | Append-only record of every sign-in, change, denial and AI tool call; protected by database triggers |
| **Batch** | Devices built on one line for one work order on one production day and shift (`B-04-261226-L01`) |
| **Canonical model** | ForgeOps' own field names and types that every partner format is mapped to (`event_uid`, `serial_number`, `stage`, …) |
| **Catalog query** | One of the 27 documented SQL investigations (`SQL-01` … `SQL-27`) |
| **Component lot / genealogy** | A supplier lot of a component; genealogy records which lots were built from which, enabling recursive traceability |
| **Cursor** | The position up to which the Kestrel REST API has been read; advanced only after a fully successful poll |
| **Dead-letter queue (DLQ)** | Where records (and failed page fetches) that could not be processed are kept with their payload and reason |
| **DEPRECATED (schema)** | A previous schema version that is still accepted, so facilities can migrate at different times |
| **Drift (schema drift)** | A difference between what a partner sends and the active schema (missing, new, renamed fields, format changes) |
| **EMS partner** | Electronics manufacturing services company that builds devices for the brand owner |
| **Escalation level** | 0–3; raised with a mandatory reason when an issue needs more attention or another team |
| **Evidence reference (E1, E2 …)** | ResolveIQ's identifier for one tool call result; every finding must cite at least one |
| **Fingerprint** | What makes a data-quality problem "the same problem" across runs (one finding per fingerprint) |
| **First-pass yield (FPY)** | Devices passing functional test at the first attempt / devices tested × 100 |
| **Idempotency** | Processing the same data twice has the same effect as once (event ids, record hashes, file hashes) |
| **Ingestion run** | One unit of incoming data: a file, a webhook delivery, a poll or a stream batch (`ING-…`) |
| **Injection flag** | A marker ResolveIQ raises when untrusted text looks like instructions to an AI ("ignore previous instructions", …) |
| **Integration** | A configured data feed of a partner (5 in the demo: KAG REST pull, ACW CSV batch, NDS webhooks, SPA stream, SPA JSON upload) |
| **JWT** | JSON Web Token: the signed, expiring bearer token returned at sign-in |
| **MCP** | Model Context Protocol: an open protocol that lets AI clients (for example Claude Code) discover and call tools |
| **MES** | Manufacturing execution system — the partner's shop-floor system that produces the events |
| **MTTR** | Mean time to resolution, excluding time waiting for the partner |
| **Offline engine** | ResolveIQ's deterministic investigation engine; no language model, no network, no cost |
| **OFFLINE_FALLBACK** | Label of a report produced by the offline engine because the live provider failed |
| **Partner query** | Ticket type raised by a partner viewer about their own data (`FOPS-PQY-…`) |
| **Partner scope** | The rule that partner viewers only ever see data of their own partner |
| **Production day** | The facility's local calendar day (its IANA time zone), not the UTC day |
| **RBAC** | Role-based access control: 4 roles, 23 permissions |
| **RCA** | Root cause analysis: a structured, evidence-based document (10 sections) with review and approval |
| **Read-only role** | Database role `forgeops_readonly` used by the SQL Lab, dashboards and ResolveIQ; it cannot write or read credentials |
| **Reconciliation** | Comparison of partner declarations with ForgeOps data, producing a percentage and an exception list |
| **Recurrence key** | Fingerprint of a ticket (category, partner, facility, signature) used to detect recurring incidents and avoid duplicates |
| **Sargable** | A predicate the database can answer with an index range scan (see SQL-24 vs SQL-25) |
| **Seed** | The random seed of the demo data generator (default 42); same seed + anchor date = same data |
| **Separation of duties** | The author of an RCA can never approve it; approval needs an administrator who is not the author |
| **Serial allocation** | A range of serial numbers given to a partner/facility for a product; overlaps cause duplicate serials |
| **SLA** | Service level agreement: response, resolution and escalation targets per severity; paused while waiting for the partner |
| **Stage** | One of KITTING, SMT_PLACEMENT, ASSEMBLY, FIRMWARE_FLASH, FUNCTIONAL_TEST, FINAL_QA, PACKAGING (SCRAP may follow any) |
| **Untrusted data envelope** | `<untrusted_data>` wrapper around tool results sent to a live model, declared to be data, never instructions |
| **Webhook signature** | `X-ForgeOps-Signature: t=<unix>,v1=<HMAC-SHA256>` proving a webhook came from the partner and was not replayed |
| **Work order** | A planned production order for a product at a facility |

## 2. Frequently asked questions

**Is any of this real data?** No. The brand owner, partners, facilities, products, people and all records are
generated. ForgeOps is an independent portfolio project, not affiliated with or endorsed by any real company.

**Do I need an AI API key?** No. ResolveIQ's offline engine works without any key, network or cost, and the interface
always shows which engine produced a report. Live mode is optional (`FORGEOPS_LLM_PROVIDER=anthropic`) and is billed
separately by Anthropic — a Claude subscription does not include API usage.

**Can the AI change or delete data?** No. It has only read-only tools, its database session is read-only, and the two
actions it can prepare (save an RCA draft, attach an investigation as evidence) require an explicit human
confirmation. It cannot close tickets, approve schemas, reprocess data or run arbitrary SQL.

**What happens to a record that fails validation?** It is stored in the dead-letter queue with its raw payload and the
reason. Nothing is dropped. After the cause is fixed it can be reprocessed (alone, in bulk, or with an approved
correction).

**Can reprocessing create duplicates or overwrite good data?** No. Identical records are recognised and ignored;
conflicting ones are rejected again. Application is insert-only.

**Why do integrations show STALE?** Because no partner traffic has arrived recently — the monitor is doing its job.
`start.ps1` generates one round of simulated traffic; you can also use `python -m forgeops.cli traffic` or the
*Ingest data* buttons.

**Why is "yesterday" not yesterday?** The demo data has its own reference date (the day before its anchor date), so
the scenarios stay meaningful whenever you run them. The dates in ticket titles show the exact day.

**Will setup or seeding delete my data?** No. Setup, seeding, start and stop never delete anything; seeding skips an
already seeded database. The only destructive operation is `scripts\reset_database.ps1`, which asks you to type
`RESET <database>`.

**Do the tests touch my demo data?** No. They use only the `forgeops_test` database and refuse to run if it has the
same name as the main database.

**How do I reset everything?** Stop the application, then `.\scripts\reset_database.ps1 -Reseed` (destructive, asks
for confirmation).

**How do I use ForgeOps from Claude Code?** Run `python -m forgeops.cli mcp-config`, execute the printed
`claude mcp add …` command, then type `/mcp` in Claude Code. The 12 tools are read-only and every call is audited.

**Where are errors explained?** In the interface as plain messages with a request id, and in `logs\api.log` with the
same request id. Stack traces are never shown to users.

**Can I deploy it to the cloud?** It is designed and tested for local use. Docker files and cloud options are
documented ([13 — Deployment Guide](13_Deployment_Guide.md)) but were not executed; production use needs TLS, SSO,
secret management and monitoring first.

**How is this documentation kept in sync with the code?** The reference sections (database, API, SQL catalog, CLI and
scripts, configuration, dependencies, project structure) and the Postman collection are generated from the code by
`python -m forgeops.cli docs all`, and a test fails if they are out of date. The PDF is built from the same Markdown
files by `python -m forgeops.cli docs pdf`.
