# 02 — System Architecture

ForgeOps is a **modular monolith**: one Python package (`forgeops`) with clearly separated service modules, served
by one FastAPI process and used by one Streamlit process, on one PostgreSQL database. This keeps local operation
simple (two processes, one database) while every module has its own boundary, data model and API.

## 1. High-level architecture

```mermaid
flowchart LR
    subgraph Partners["Manufacturing partners (simulated)"]
        KAG["Kestrel KAG<br/>REST API"]
        ACW["Altamira ACW<br/>daily CSV"]
        NDS["Nordhavn NDS<br/>signed webhooks"]
        SPA["Sundara SPA<br/>event stream + JSON"]
    end

    subgraph Clients["Users and AI clients"]
        Browser["Browser<br/>(analysts, admins,<br/>viewers, partners)"]
        Claude["Claude Code /<br/>MCP client"]
        Postman["Postman / scripts"]
    end

    subgraph App["ForgeOps (local machine)"]
        UI["Streamlit UI<br/>:8501"]
        API["FastAPI backend<br/>:8000"]
        MCP["ResolveIQ MCP server<br/>(stdio)"]
        subgraph Services["Service layer (forgeops package)"]
            Core["ForgeOps Core<br/>dashboards, incidents,<br/>RCA, manufacturing"]
            PS["PartnerSync<br/>pipeline, schemas, DLQ,<br/>monitoring, reconciliation"]
            DQ["Data-quality engine"]
            SQL["SQL Investigation Lab"]
            RIQ["ResolveIQ<br/>agent, tools, safety"]
            KB["Knowledge base"]
            AUD["Audit framework"]
            SEC["Auth & RBAC"]
        end
    end

    DB[("PostgreSQL<br/>forgeops<br/>3 roles")]
    LLM["Anthropic API<br/>(optional, billed separately)"]

    Browser --> UI --> API
    Postman --> API
    Claude --> MCP
    KAG -. polled .-> PS
    ACW -- upload / drop folder --> API
    NDS -- HMAC webhooks --> API
    SPA -- stream / upload --> API
    API --> Services
    MCP --> RIQ
    Services --> DB
    RIQ -. live mode only .-> LLM
```

Three key properties:

- **The UI never touches the database.** It is a pure API client (bearer token per signed-in user), so every rule
  is enforced once, in the backend.
- **ResolveIQ uses the same services as people do** — the SQL catalog, quality rules, reconciliation, ticket
  search — but through a read-only database session and a fixed set of tools.
- **The database enforces the critical guarantees itself**: read-only role, column-level grants, append-only audit
  log via trigger, unique serials, check constraints for every domain value.

## 2. Component architecture

```
forgeops/
  config.py, paths.py      configuration (pydantic-settings; secrets as SecretStr), project paths
  logging_config.py        structured logging, request ids, secret masking
  common/                  errors, masking, time utilities (frozen clock), business numbering
  db/                      SQLAlchemy models (44 tables), engines per role, Alembic migrations, privileges
  security/                password hashing, JWT, permissions/roles, authentication service
  audit/                   audit recording and search
  core/                    dashboard, manufacturing explorer, incidents + SLA, RCA
  partnersync/             parsers, schema registry, pipeline, apply, connectors, DLQ, retry, credentials,
                           schema admin, monitoring, reconciliation, scheduler, partner simulator
  quality/                 13 rule detectors and the data-quality engine
  sqllab/                  catalog (27 queries + .sql files), guard, executor
  knowledge/               runbook loading and full-text search
  resolveiq/               tools, safety, report model, offline engine, providers/anthropic, agent, MCP server
  seed/                    reference data, baseline generator, scenario runner, history, loader
  api/                     FastAPI app, dependencies, routers (13), schemas, serializers, errors, middleware
  ui/                      Streamlit entry point, API client, components, theme, 14 views (13 pages + sign-in)
  cli.py, ops.py           command line, verification/traffic helpers
  docsgen*.py, pdfbook.py  generated references and Postman collection, the complete documentation PDF
```

Dependencies point one way: `api` / `ui` / `cli` → services (`core`, `partnersync`, `quality`, `sqllab`,
`resolveiq`, `knowledge`) → `audit`, `security`, `db`, `common`. Services call each other directly where a
business flow crosses modules (for example PartnerSync raising an incident through `core.incidents`).

## 3. Backend architecture

```mermaid
flowchart TB
    R["HTTP request"] --> MW["RequestContextMiddleware<br/>request id, access log,<br/>security headers"]
    MW --> CORS["CORS (UI origins only)"]
    CORS --> RT["Router (13 modules)"]
    RT --> DEP["Dependencies<br/>get_current_principal (JWT + revocation)<br/>require(permission) - audits denials<br/>get_db / get_ro_db sessions"]
    DEP --> SVC["Service function<br/>validation, business rules,<br/>partner scoping, audit"]
    SVC --> ORM["SQLAlchemy 2 session<br/>(app or read-only role)"]
    ORM --> PG[("PostgreSQL")]
    SVC -. domain error .-> EH["Error handlers<br/>{error: code, message,<br/>details, request_id}"]
```

- **Request models** (Pydantic) validate every body and query; failures return `422 request_validation_failed`
  with the list of problems.
- **Domain errors** (`NotFoundError`, `ConflictError`, `InvalidTransitionError`, `PermissionDeniedError`, …) map to
  HTTP codes in one place; unexpected errors return a generic `500` with the request id — no stack traces.
- **Transactions**: each request uses one session; services flush, the router commits. PartnerSync processes each
  record inside a SAVEPOINT so one bad record never rolls back the others. The seeder runs in a single transaction.
- **Engines per role**: `app` (DML), `readonly` (forced read-only transactions, statement timeout), `owner`
  (migrations, seeding). The read-only engine serves the SQL Lab, the dashboards' heavy queries and ResolveIQ.
- **Background work**: an optional in-process scheduler (`FORGEOPS_SCHEDULER_ENABLED`) scans the drop folders and
  runs due dead-letter retries; the same job can run standalone (`python -m forgeops.cli batch-ingest`).

## 4. Frontend architecture

- Streamlit multipage app (`forgeops/ui/app.py`) using `st.navigation`; the page list is built from the signed-in
  user's permissions, so no role sees a page it cannot use.
- `ui/api.py` wraps an `httpx` client stored in the session; it adds the bearer token and an
  `X-ForgeOps-Client: streamlit-ui` header (audit source *UI*), converts the API's error envelope into readable
  messages, and signs the user out on `401`.
- `ui/components.py` provides consistent building blocks: filter rows (period, partner, facility), tables with CSV
  download and row selection, charts with a table view, key/value panels, empty states.
- `ui/theme.py` holds one validated categorical palette (entity-bound colours: each facility and partner keeps its
  colour everywhere) and status colours that always come with an icon and a label.

## 5. Database architecture

PostgreSQL schema `public`, 44 tables in seven domains, created by Alembic. Details:
[05 — Database Documentation](05_Database_Documentation.md) and the generated
[schema reference](reference/database_schema_reference.md).

| Role | Privileges |
|---|---|
| `forgeops_owner` | Owns the schema; runs migrations and seeding |
| `forgeops_app` | SELECT/INSERT/UPDATE/DELETE on application tables; INSERT/SELECT only on `audit_logs`; read-only on `alembic_version` |
| `forgeops_readonly` | SELECT only, `default_transaction_read_only=on`, 20 s statement timeout; no access to `users.password_hash`, `users.email` or `revoked_tokens` |

The audit log is protected by `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` triggers that reject the operation
for every role, including the owner.

## 6. Integration architecture (PartnerSync)

```mermaid
flowchart LR
    subgraph Channels
        C1["REST poll<br/>(cursor, retries)"]
        C2["Partner REST push<br/>(API key)"]
        C3["CSV / JSON upload"]
        C4["Signed webhook<br/>(HMAC, 5 min window)"]
        C5["Drop-folder batch"]
        C6["Event stream queue<br/>(SKIP LOCKED)"]
    end
    Channels --> RUN["Ingestion run<br/>file/body hash -> duplicate run?"]
    RUN --> PARSE["Parse<br/>CSV/JSON, malformed rows"]
    PARSE --> REC["Store every raw record<br/>(ingestion_records)"]
    REC --> SCH["Select schema version<br/>ACTIVE, then DEPRECATED"]
    SCH --> MAP["Validate & map to canonical<br/>types, formats, enums, time zones"]
    MAP --> REF["Reference checks<br/>facility, line, WO, batch, SKU"]
    REF --> BR["Business rules<br/>timestamps, quantities, firmware"]
    BR --> IDEM["Idempotency<br/>event id / record hash"]
    IDEM --> APPLY["Apply (insert-only)<br/>events, devices, reports,<br/>manifests, shipments"]
    MAP -- fails --> DLQ["Dead-letter queue<br/>raw payload + reason"]
    REF -- fails --> DLQ
    BR -- fails --> DLQ
    IDEM -- conflict --> DLQ
    RUN --> DRIFT["Drift detection<br/>-> schema version drafted<br/>from it on request"]
    RUN --> INC["Auto incident<br/>(>= 10 records, >= 50 % rejected)"]
    DLQ --> RP["Reprocess / bulk / corrected payload / discard<br/>scheduled retries (backoff)"]
    RP --> SCH
```

Health monitoring reads `api_request_logs` and `ingestion_runs` per integration; reconciliation compares partner
declarations (reports, manifests, shipping notices) with what was applied. Partner systems are simulated: the
Kestrel REST API by an in-process `httpx.MockTransport` handler with configurable failure injection (also exposed
read-only at `/simulator/{partner}/v2/production-events` for exploration), the other channels by the seeder and the
*Ingest data* tab. Details: [08 — PartnerSync Integration Handbook](08_PartnerSync_Integration_Handbook.md).

## 7. AI architecture (ResolveIQ)

```mermaid
flowchart TB
    Q["Question + optional ticket"] --> AG["agent.investigate()<br/>permission check, persistence"]
    AG -->|offline / fallback| OFF["Offline engine<br/>entity extraction, intent,<br/>deterministic analyzers"]
    AG -->|live| LIVE["AnthropicInvestigator<br/>Messages API tool loop<br/>adaptive thinking, JSON schema output,<br/>server-side fallbacks"]
    OFF --> EX["execute_tool()<br/>permission, Pydantic validation,<br/>read-only session, injection scan,<br/>audit resolveiq.tool.*"]
    LIVE --> EX
    EX --> TOOLS["12 approved tools<br/>incidents, runbooks, logs, health,<br/>DQ dry-run, SQL catalog (50 rows),<br/>batch details, reconciliation, RCA draft,<br/>stakeholder update"]
    TOOLS --> RO[("read-only role")]
    LIVE -. requests with tool results<br/>in untrusted_data envelopes .-> LLM["Claude model"]
    AG --> VAL["validate_report()<br/>uncited findings -> hypotheses,<br/>unknown refs removed,<br/>data-changing actions -> human approval"]
    VAL --> OUT["Report labelled LIVE / OFFLINE /<br/>OFFLINE_FALLBACK + warnings<br/>+ injection flags"]
    OUT --> HUM["Human actions (explicit):<br/>save RCA draft, attach to ticket"]
```

The live provider uses the Messages API with a manual tool loop (chosen over a hosted agent service because the
tools run locally against the database, every call must be audited by ForgeOps, and the provider must remain
swappable and optional). Details: [09 — ResolveIQ and MCP Technical Handbook](09_ResolveIQ_and_MCP_Technical_Handbook.md).

## 8. MCP architecture

```mermaid
sequenceDiagram
    participant C as Claude Code (MCP client)
    participant S as forgeops-resolveiq (MCPServer, stdio)
    participant T as resolveiq.tools.execute_tool
    participant DB as PostgreSQL (read-only role)
    participant A as audit_logs
    C->>S: initialize / tools/list
    S-->>C: 12 tools (JSON schemas, readOnlyHint=true)
    C->>S: tools/call run_approved_sql_diagnostic {query_id: "SQL-02"}
    S->>S: validate arguments (pattern ^SQL-\d{2}$)
    S->>T: as service account svc.resolveiq-mcp, source MCP
    T->>DB: parameterised catalog query (50-row limit)
    T->>A: resolveiq.tool.run_approved_sql_diagnostic
    T-->>S: ToolOutput {summary, data, references, injection_flags}
    S-->>C: structured content
```

The server is built with the official MCP Python SDK (`MCPServer`), runs over stdio (logs on stderr so stdout stays
the protocol channel) and reuses exactly the same tool implementations and safety checks as the web copilot.

## 9. Security architecture

| Layer | Control |
|---|---|
| Identity | Argon2id password hashes; password policy; lockout after 5 failures for 15 min; generic login errors (no user enumeration) |
| Sessions | HS256 JWT with issuer, audience, expiry (60 min default) and a unique `jti`; logout writes the `jti` to a denylist checked on every request |
| Authorisation | 23 permissions, 4 roles; `require(permission)` on every endpoint; partner scoping inside services; denials audited |
| Partner channels | Per-partner webhook secrets and API keys derived by HMAC from one master secret; HMAC-SHA256 signatures with timestamp and 5-minute window; constant-time comparison |
| Database | Least-privilege roles, column grants, forced read-only transactions, statement timeouts, audit triggers |
| SQL | Catalog queries parameterised; ad-hoc SQL guard (single statement, no DML/DDL/locking/dangerous functions) on the read-only role |
| AI | Read-only tools, evidence validation, injection detection and envelopes, no autonomous writes, human confirmation |
| Data handling | Secrets only in `.env` (`SecretStr`), masking in logs/audit/output, no stack traces in responses, security headers, CORS restricted to the UI origins |
| Operations | Setup never deletes; reset is separate and requires typing `RESET <database>`; services bind to 127.0.0.1 |

## 10. Application data flow — from partner file to closed incident

```mermaid
sequenceDiagram
    autonumber
    participant P as Partner (ACW)
    participant PS as PartnerSync
    participant DQ as Data-quality engine
    participant C as ForgeOps Core
    participant A as Analyst
    participant R as ResolveIQ
    participant AD as Administrator
    P->>PS: daily CSV with renamed columns (v3)
    PS->>PS: 0 accepted, all records dead-lettered, drift detected
    PS->>C: auto incident (>=50 % rejected)
    DQ->>C: DQ-002 findings (missing production)
    P->>C: partner query "Facility 04 data missing"
    A->>R: investigate ticket
    R-->>A: findings with evidence (run, renamed fields, empty batch)
    A->>PS: draft schema version from drift
    AD->>PS: approve v3 (v2 stays accepted as DEPRECATED)
    A->>PS: bulk reprocess the run's DLQ entries
    PS->>PS: all records validated and applied
    A->>PS: reconciliation -> 100 %
    A->>C: RCA (from ResolveIQ draft) -> review
    AD->>C: approve RCA
    A->>C: resolve + close; partner sees the outcome
```

## 11. How the three modules communicate

| From → To | Mechanism | Example |
|---|---|---|
| PartnerSync → Core | Direct service call `core.incidents.create_ticket` / recurrence lookup | Auto incident for a rejected run |
| Data-quality → Core | Service call; finding ↔ ticket link | DQ-001 duplicate serial raises an incident |
| Core → PartnerSync | Evidence references (run ids, DLQ ids, drift ids) on tickets and RCAs | RCA cites `ING-001093` |
| ResolveIQ → Core | Read tools (`search_incidents`, `get_incident_details`, `generate_rca_draft`); human-confirmed `save_rca_draft` | Draft saved as `RESOLVEIQ_DRAFT` |
| ResolveIQ → PartnerSync | Read tools (`query_integration_logs`, `get_partner_health`, `get_reconciliation_summary`) | Finds the rejected run |
| ResolveIQ → SQL Lab / DQ | `run_approved_sql_diagnostic` (catalog only), `run_data_quality_check` (dry run) | SQL-02, SQL-20, DQ-002 |
| Everything → Audit | `record_audit` in the same transaction, or `record_audit_now` for denials/failures | Every tool call, transition, approval |

All communication is in-process Python calls within the API (or the MCP server process); there is no internal
network hop between modules. The UI and external clients communicate only through the REST API (or MCP).
