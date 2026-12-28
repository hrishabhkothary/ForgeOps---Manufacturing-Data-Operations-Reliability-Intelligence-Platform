# 09 — ResolveIQ and MCP Technical Handbook

ResolveIQ is ForgeOps' investigation copilot. This handbook explains its provider architecture, investigation flow,
tool calling, the MCP server, configuration, permissions, security boundaries, the offline mode, troubleshooting —
and shows a real investigation.

## 1. LLM provider architecture

```
agent.investigate(question, ticket, mode)
 ├── mode offline (default) ──────────────► OfflineInvestigator (deterministic, no network)
 └── mode live (FORGEOPS_LLM_PROVIDER=anthropic)
       └── AnthropicInvestigator ──────────► Anthropic Messages API (tool loop)
             └── on ProviderError ─────────► OfflineInvestigator, report labelled OFFLINE_FALLBACK
                                              (or HTTP 502 when FORGEOPS_LLM_FALLBACK_TO_OFFLINE=false)
```

Both engines call the **same** tools through the same `execute_tool()` gate and produce the same report model, so
the UI, persistence, validation and audit are identical. A provider implements one method,
`investigate(question, context, call_tool) -> (answer, usage)` (`providers/base.py`), so other providers can be added
without touching the rest.

**The Anthropic provider** (`providers/anthropic_provider.py`):

| Setting | Value |
|---|---|
| API | Messages API, beta namespace (`client.beta.messages.create`) for server-side fallbacks |
| Model | `FORGEOPS_ANTHROPIC_MODEL`, default `claude-opus-5-5` |
| Thinking | `{"type": "adaptive"}` |
| Effort | `output_config.effort` = `FORGEOPS_LLM_EFFORT` (default `high`) |
| Output | `output_config.format` = JSON schema of the report (`LLM_REPORT_SCHEMA`); if the API rejects the format, the provider retries once without it and extracts the JSON from text |
| Fallbacks | `betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"` (if a request is declined, the API can serve it with a fallback model); disabled automatically if rejected, or with `FORGEOPS_LLM_ENABLE_FALLBACKS=false` |
| Tool loop | Manual loop: tool_use → run the tool locally → return `tool_result` (wrapped in `<untrusted_data>`) → … until the final answer or `FORGEOPS_LLM_MAX_TOOL_ROUNDS` (10), then a final "produce the report now" turn |
| Limits | `FORGEOPS_LLM_MAX_TOKENS` 16,000; timeout `FORGEOPS_LLM_TIMEOUT_SECONDS` 180; SDK retries 2 |
| Not used | `temperature`/`top_p` (not accepted by the current API version), forced `tool_choice` |
| Stop reasons | `refusal` and `max_tokens` → `ProviderError`; `pause_turn` → continue |
| Errors mapped | authentication, permission, model not found, rate limit, timeout, connection, other API status, invalid output |

**Why a manual tool loop on the Messages API (and not a hosted agent service)?** Anthropic also offers *Managed
Agents*, where Anthropic hosts the agent loop and a sandbox. ResolveIQ deliberately keeps the loop in ForgeOps:
the tools must run locally against the ForgeOps database under the user's own permissions, every tool call must go
through ForgeOps' audit and validation, the provider must stay optional and swappable (offline engine), and
nothing should leave the machine except the model calls themselves.

## 2. Investigation flow

```mermaid
sequenceDiagram
    autonumber
    participant U as Analyst (UI/API)
    participant A as agent.investigate
    participant E as Engine (offline or live)
    participant T as execute_tool
    participant DB as PostgreSQL (read-only)
    U->>A: question, ticket, mode
    A->>A: check resolveiq:use, create RIQ-NNNNNN
    A->>E: run
    loop each step
        E->>T: tool name + arguments
        T->>T: permission, argument validation
        T->>DB: read-only query
        T->>T: injection scan, audit resolveiq.tool.*, evidence ref En
        T-->>E: summary, data, references, flags
    end
    E-->>A: report
    A->>A: validate_report (evidence rules), label mode, store
    A-->>U: report + tool calls + warnings + injection flags
    U->>A: (optional, explicit) save RCA draft / attach to ticket
```

## 3. Tool calling and tool schemas

| Tool | Permission | Arguments | Returns |
|---|---|---|---|
| `search_incidents` | incidents:read | `query` (≤ 300), `partner_code`, `facility_code`, `days` 1–365 (120), `limit` 1–20 (5) | Similar tickets with status and resolution notes |
| `get_incident_details` | incidents:read | `ticket_number` (`^FOPS-[A-Z]{3}-\d{6}$`) | Ticket, SLA, activities, evidence, linked findings |
| `search_runbooks` | kb:read | `query` (≤ 300), `limit` 1–8 (3) | Matching runbooks with excerpts |
| `query_integration_logs` | partnersync:read | `partner_code`, `facility_code`, `days` 1–31 (3), `end_date` (default: current data date), `only_problems` (true) | Runs with rejections, DLQ summary, drift, API traffic in the window |
| `get_partner_health` | partnersync:read | `partner_code`, `window_hours` 1–744 (72) | Health status, reasons and metrics per integration |
| `run_data_quality_check` | dq:read | `rule_codes[]`, `partner_code`, `facility_code` | Dry-run violations + matching open findings (nothing written) |
| `list_sql_diagnostics` | resolveiq:use | `category` | AI-approved catalog queries with parameters |
| `run_approved_sql_diagnostic` | resolveiq:use | `query_id` (`^SQL-\d{2}$`), `parameters` | Up to 50 rows from the read-only role |
| `get_production_batch_details` | manufacturing:read | `batch_number` (`^B-\d{2}-\d{6}-L\d{2}$`) | Stage counts, device status, expected vs received, partner units, shipments |
| `get_reconciliation_summary` | reconciliation:read | `recon_type`, `partner_code`, `facility_code`, `days` 1–60 (7) | Computed (not saved) reconciliation |
| `generate_rca_draft` | incidents:read | `ticket_number` | RCA scaffold from the ticket's real history (not saved) |
| `prepare_stakeholder_update` | incidents:read | `ticket_number`, `audience` | Draft communication (never sent) |

The live provider receives these as JSON-schema tool definitions (`GET /api/v1/resolveiq/tools` shows them).
`execute_tool()` (`resolveiq/tools.py`) applies, in order: tool exists → user/service account has the permission →
arguments validated by the tool's Pydantic model → execution on the read-only session → JSON-safe output →
prompt-injection scan → audit entry → evidence reference.

## 4. MCP fundamentals

The **Model Context Protocol** is an open protocol through which an AI application (the *client*, e.g. Claude Code)
discovers and calls capabilities exposed by a *server*. Messages are JSON-RPC; the `stdio` transport runs the server
as a child process and talks over stdin/stdout. A server advertises **tools** (name, description, input JSON schema,
annotations such as *read-only*); the client lists them (`tools/list`) and calls them (`tools/call`); results can
contain text and structured content.

## 5. MCP server implementation

`forgeops/resolveiq/mcp_server.py`, built with the official MCP Python SDK:

- `MCPServer("forgeops-resolveiq", title="ForgeOps ResolveIQ", instructions=…, version=…)`.
- 12 `@mcp.tool` functions — the same tools as above, with typed parameters (`Annotated[..., Field(...)]`) that
  become the published JSON schemas, and `ToolAnnotations(read_only_hint=True, destructive_hint=False, …)`.
- Each function calls `_invoke(name, arguments)`: loads the service principal `svc.resolveiq-mcp` (role
  TECHNICAL_ANALYST, cannot sign in), opens a read-only session for the tool and an app session for logging, runs
  `execute_tool` with source **MCP**, commits the audit entry, and returns the structured `ToolOutput`; failures are
  returned as MCP tool errors (`ToolError`) with a safe message.
- `main()` configures logging to **stderr** (stdout is the protocol channel) and runs the stdio transport.
- The server reads `.env` from the project folder regardless of the working directory the client uses.

Start it manually (it then waits silently for a client): `python -m forgeops.resolveiq.mcp_server` or
`python -m forgeops.cli mcp`.

## 6. Configuration

| Setting (`.env`) | Default | Meaning |
|---|---|---|
| `FORGEOPS_LLM_PROVIDER` | `offline` | `anthropic` enables live mode |
| `ANTHROPIC_API_KEY` | empty | Optional; otherwise credentials from `ant auth login` are used |
| `FORGEOPS_ANTHROPIC_MODEL` | `claude-opus-5-5` | Model id |
| `FORGEOPS_LLM_EFFORT` | `high` | low / medium / high / xhigh / max |
| `FORGEOPS_LLM_MAX_TOKENS` | `16000` | Output token cap per request |
| `FORGEOPS_LLM_TIMEOUT_SECONDS` | `180` | Per request |
| `FORGEOPS_LLM_MAX_TOOL_ROUNDS` | `10` | Tool-use iterations before forcing the final report |
| `FORGEOPS_LLM_ENABLE_FALLBACKS` | `true` | Server-side fallbacks on declined requests |
| `FORGEOPS_LLM_FALLBACK_TO_OFFLINE` | `true` | Use the offline engine (labelled) when the provider fails |
| `FORGEOPS_MCP_SERVICE_USERNAME` | `svc.resolveiq-mcp` | Identity of MCP tool calls |

**Credentials for live mode** — choose one:
1. `ant auth login` — signs in with a Claude Console account; no key to copy; the SDK finds the profile.
   *If you also use Claude Code and it warns that its own `/login` is expiring or has ended, run `/login` in Claude
   Code first; otherwise Claude Code can switch to this Console sign-in, which sends the conversation to the Console
   organisation and bills it.*
2. `ANTHROPIC_API_KEY=sk-ant-…` in `.env` (never commit it; it is masked in all output).

> **Billing:** Anthropic API usage is billed separately from Claude subscriptions. A Claude Code subscription does
> not include API usage. The offline engine costs nothing.

**Registering the MCP server with Claude Code:**

```powershell
python -m forgeops.cli mcp-config            # prints the exact command for this checkout, for example:
claude mcp add --transport stdio forgeops-resolveiq -- "E:\ForgeOps\.venv\Scripts\python.exe" -m forgeops.resolveiq.mcp_server
claude mcp list                              # or /mcp inside Claude Code
```

Project scope alternative: copy `.mcp.json.example` to `.mcp.json` (adjust the path); Claude Code asks for approval
before using project-scoped servers. `claude mcp remove forgeops-resolveiq` unregisters it.

## 7. Permissions

- Web/API investigations run with the **signed-in user's** permissions (each tool declares its permission); only
  roles with `resolveiq:use` (admin, technical analyst) can start investigations.
- MCP calls run as the service account (TECHNICAL_ANALYST permissions, no partner scope) — anyone who can start the
  server on the machine gets read access to investigation data; treat the MCP registration like database access.
- Saving an RCA draft additionally needs `rca:write`; attaching evidence needs `incidents:write`.

## 8. Security boundaries

| Boundary | Enforcement |
|---|---|
| No data modification | Only read tools exist; tool sessions are on the read-only role (the database rejects writes) |
| No ticket closure, schema approval, reprocessing, configuration change | Not exposed as tools; human-only rules in services (RESOLVED/CLOSED refused for automated sources) |
| No arbitrary SQL | Only catalog ids (`^SQL-\d{2}$`) of AI-approved queries; parameters bound; 50-row cap |
| Human approval for future write operations | Recommendations that change data are flagged `requires_human_approval`; the two write actions (RCA draft, attach) require explicit confirmation in the UI/API |
| Audit of every tool call | `resolveiq.tool.<name>` entries with arguments, source and outcome |
| Untrusted input | Ticket text, partner payloads, documents and tool results are scanned (7 pattern families) and, in live mode, wrapped in `<untrusted_data>` envelopes; the system prompt states that envelope content is data, never instructions; envelope closing tags inside data are escaped |
| No invented evidence | `validate_report` removes unknown references and moves uncited findings to hypotheses |
| Findings vs recommendations | Separate report sections; recommendations carry `changes_data` / `requires_human_approval` |
| Transparency | Every report is labelled LIVE / OFFLINE / OFFLINE_FALLBACK; the UI banner states the active engine |

## 9. Offline demonstration mode

- **What it is:** deterministic rules over real tool results — entity extraction (regular expressions for facilities
  "Facility 04"/"FAC-04", lines, partners by code or name, tickets, batches, serials, ISO dates, "yesterday"/"today"),
  intent classification by keywords and ticket category, and seven analyzers (COMPLETENESS, DUPLICATE_SERIAL, DELAY,
  API_FAILURE, SHIPMENT, SEQUENCE, GENERAL) that run the relevant tools and convert their actual results into
  findings, hypotheses and recommendations.
- **Why:** the platform must be fully usable and demonstrable without an API key, network or cost — and the offline
  engine is a reproducible baseline for testing the tools and safety rules.
- **Limitations:** it recognises the problem types it was written for; free-form or novel questions fall back to a
  GENERAL analysis (similar incidents, runbooks, partner health, DQ dry run). It does not "reason" beyond its rules —
  the report says so in its disclaimer: *"Generated by the ResolveIQ OFFLINE DEMONSTRATION ENGINE … No language model
  was used."*

## 10. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Report labelled OFFLINE_FALLBACK with "authentication" | No credentials: run `ant auth login` or set `ANTHROPIC_API_KEY`; restart the API |
| "model_not_found" | The model id is not available to your account — set `FORGEOPS_ANTHROPIC_MODEL` |
| "rate_limited" | Too many requests — retry later; the SDK already retried twice |
| "timeout" / "connection" | Network or proxy; increase `FORGEOPS_LLM_TIMEOUT_SECONDS`; check `HTTPS_PROXY` |
| Findings empty, only hypotheses | The engine found no confirming evidence (for example the date window has no data) — check the entities in the *Understanding* section and the tool calls |
| Investigation of old data finds nothing | Mention the date (`2026-11-29`) or link the ticket; the engine anchors its windows on the investigated day |
| MCP server *failed* in `/mcp` | Run it by hand to see stderr; check the interpreter path (`mcp-config`), PostgreSQL running, `.env` present |
| MCP tool returns an error | The message says why (invalid arguments, unknown query id, database error); the call is still audited |

## 11. Practical demonstration — an AI-assisted investigation

Scenario S3: Altamira reports that Facility 04's production from yesterday is missing. Run in the offline engine
against the test dataset (anchor 2026-11-30, so "yesterday" = 29 Nov), linked to the partner's ticket.

**Question:** *"Production records from Facility 04 have not synchronised with the central platform. The
manufacturing partner reports that yesterday's production data is missing. Investigate the issue."*

**Understanding (entities and intent):** facility FAC-04, partner ACW (resolved from the facility), target date
2026-11-29, ticket FOPS-PQY-001025, intent COMPLETENESS.

**Evidence gathered (12 tool calls):**

| Ref | Tool | Result |
|---|---|---|
| E1 | get_incident_details | FOPS-PQY-001025 (SEV3, NEW): Facility 04 production data from 29 Nov missing in ForgeOps |
| E2 | search_incidents | 5 related tickets, 1 resolved with documented resolution |
| E3 | search_runbooks | Missing production data; Partner schema changes; … |
| E4 | get_partner_health | ACW-CSV-BATCH: DEGRADED |
| E5 | query_integration_logs | 1 run with problems (42 rejected records), 42 dead-letter entries, 5 drift observations |
| E6 | run_approved_sql_diagnostic SQL-02 | 1 batch planned for 2026-11-29 with no events |
| E7 | run_approved_sql_diagnostic SQL-16 | Partner-reported vs ForgeOps completions |
| E8 | get_reconciliation_summary | Expected vs received events: 85.71 % |
| E9 | run_approved_sql_diagnostic SQL-20 | Field comparison of the quarantined payloads |
| E10 | run_data_quality_check | DQ-002 findings already open |
| E11 | generate_rca_draft | RCA scaffold from the ticket history (not saved) |
| E12 | prepare_stakeholder_update | Draft operations update (not sent) |

**Findings (all CONFIRMED, each citing its evidence):**
1. 1 batch planned for 2026-11-29 at FAC-04 has no production events in ForgeOps: B-04-261129-L01. *(E6)*
2. For 2026-11-29, ACW reported 6 completed units while ForgeOps recorded 0. *(E7)*
3. Ingestion run ING-001052 (`ACW_FAC-04_events_20261129.csv`, received 2026-11-30 08:30 UTC) rejected 42 of 42
   records (SCHEMA_MISMATCH × 42). *(E5)*
4. Schema drift against the active ACW schema: `serial` → `serial_number`, `event_time` → `event_timestamp`,
   `station` → `station_id`; new fields `tz_offset`, `operator_badge`. *(E5)*
5. Field-level comparison confirms `event_time`, `serial`, `station` are absent from every quarantined record. *(E9)*
6. Data-quality rule DQ-002 already tracks the gap (open findings listed). *(E10)*

**Hypothesis (SUSPECTED):** ACW deployed a new MES export version without using the change-notification process.

**Recommendations (human approval required where data changes):** confirm the change with Altamira; draft a schema
version from the drift and have an administrator approve it; bulk-reprocess the run's dead-letter entries; re-run the
partner-vs-internal reconciliation for FAC-04; verify DQ-002.

**What ResolveIQ did not do:** it changed no data and no ticket, approved nothing and sent nothing. The analyst
performed the fix (see [docs/scenarios](scenarios/Demonstration_Scenarios_and_Sample_RCAs.md)); the whole journey is
an automated end-to-end test (`tests/e2e/test_partner_data_incident_journey.py`).

**From Claude Code (MCP):** *"Use forgeops-resolveiq to check the ACW integration health, then run SQL-02 for
2026-11-29 and explain the result."* Claude calls `get_partner_health` and `run_approved_sql_diagnostic`; each call
appears in the audit log with source MCP.
