# 16 — Quick Reference

One-page answers to "how do I …?". Commands run in a PowerShell terminal in the project folder (`E:\ForgeOps`);
`python` means the project interpreter (activate `.venv` first, or use `.\.venv\Scripts\python.exe`).

## 1. Addresses and ports

| What | Address | Change with |
|---|---|---|
| Web interface | http://127.0.0.1:8501 | `FORGEOPS_UI_PORT` |
| API base | http://127.0.0.1:8000 | `FORGEOPS_API_PORT` **and** `FORGEOPS_API_BASE_URL` |
| Swagger UI / ReDoc / OpenAPI | `/docs`, `/redoc`, `/openapi.json` on the API | — |
| Liveness / readiness | `/api/v1/health`, `/api/v1/health/ready` | — |
| PostgreSQL | localhost:5432, databases `forgeops` and `forgeops_test` | `FORGEOPS_DB_HOST`, `FORGEOPS_DB_PORT`, `FORGEOPS_DB_NAME`, `FORGEOPS_DB_TEST_NAME` |

## 2. Demo users

Password for all: `FORGEOPS_DEMO_USER_PASSWORD` in `.env` (default `ForgeOps-Demo-2026!`).

| User | Name (fictional) | Role | Partner |
|---|---|---|---|
| `admin` | Morgan Hale | ADMIN | — |
| `analyst` | Priya Raman | TECHNICAL_ANALYST | — |
| `analyst2` | Daniel Okafor | TECHNICAL_ANALYST | — |
| `analyst3` | Elena Varga | TECHNICAL_ANALYST | — |
| `ops.viewer` | Samuel Ortiz | OPERATIONS_VIEWER | — |
| `partner.acw` | Lucia Romero | PARTNER_VIEWER | ACW (Altamira) |
| `partner.nds` | Jonas Lindqvist | PARTNER_VIEWER | NDS (Nordhavn) |
| `svc.resolveiq-mcp` | ResolveIQ MCP service | TECHNICAL_ANALYST (service account, cannot sign in) | — |

## 3. Everyday commands

| Task | PowerShell script | Python equivalent |
|---|---|---|
| First-time setup (non-destructive) | `.\scripts\setup.ps1 -CreateDatabase` | `python -m forgeops.cli init-env`, `check-config`, `db-check`, `migrate` |
| Create roles and databases | `.\scripts\create_database.ps1` | — (runs `scripts\sql\create_database.sql` with psql) |
| Load demo data (once) | `.\scripts\seed_demo_data.ps1` | `python -m forgeops.cli seed` |
| Start in the background | `.\scripts\start.ps1` | `python -m forgeops.cli serve-api` + `python -m forgeops.cli serve-ui` (foreground, two terminals) |
| Stop | `.\scripts\stop.ps1` | Ctrl+C in each foreground terminal |
| Verify the installation | `.\scripts\verify.ps1` | `python -m forgeops.cli verify` |
| Start from scratch (DESTRUCTIVE, asks to confirm) | `.\scripts\reset_database.ps1 -Reseed` | `python -m forgeops.cli reset-db --confirm "RESET forgeops"` then `seed` |
| Run the tests | — | `python -m pytest` |
| Lint | — | `python -m ruff check forgeops tests` |

All Python CLI commands with their options are listed in the generated
[CLI and scripts reference](reference/cli_and_scripts_reference.md).

## 4. Where things are

| Path | Contents |
|---|---|
| `.env` | Your configuration and secrets (never commit or share) |
| `.env.example` | Every setting with placeholders and comments |
| `logs\api.log`, `logs\ui.log` | Logs of the background servers (secrets masked) |
| `.run\api.pid`, `.run\ui.pid` | Process ids used by `stop.ps1` |
| `data\inbound\<PARTNER>\` | Batch drop folders (files are moved to `processed\` / `failed\`) |
| `data\demo\` | Files written by the seeder (for example the S2 replay CSV) |
| `knowledge_base\` | Runbooks and SOPs shown in the Knowledge Base page |
| `docs\` | Documentation; `docs\reference\` is generated from the code |
| `docs\ForgeOps_Complete_Documentation.pdf` | This documentation as one PDF |
| `postman\ForgeOps.postman_collection.json` | All API operations for Postman |
| `.mcp.json.example` | MCP client configuration example |

## 5. Common tasks

| Task | How |
|---|---|
| Unlock a user / reset a password | *System Settings → Users* (admin): **Unlock account** / **New password** → **Update**; or `PATCH /api/v1/admin/users/{username}` |
| Add a user | *System Settings → Users → Create* (admin) |
| Change SLA targets | *System Settings → SLA policies* (admin) |
| Generate live partner traffic | `python -m forgeops.cli traffic` or the buttons on *Partner Integrations → Ingest data* |
| Ingest a file from the drop folder | Put it in `data\inbound\ACW\` → `python -m forgeops.cli batch-ingest --once` |
| See a partner's webhook secret / API key | `python -m forgeops.cli partner-credentials --partner NDS` (local admin use) |
| Add or edit a runbook | Edit `knowledge_base\*.md` → `python -m forgeops.cli kb-load` (or **Reload from files**) |
| Run data-quality rules | *Data Quality → Run all checks now* or `python -m forgeops.cli dq-run` |
| Register the MCP server with Claude Code | `python -m forgeops.cli mcp-config` and run the printed `claude mcp add …` command |
| Enable live AI | `.env`: `FORGEOPS_LLM_PROVIDER=anthropic`; credentials via `ant auth login` or `ANTHROPIC_API_KEY`; restart (`stop.ps1`, `start.ps1`) — billed separately by Anthropic |
| Regenerate the reference docs and Postman collection | `python -m forgeops.cli docs all` |
| Rebuild this PDF | `python -m forgeops.cli docs pdf` |
| Back up the database | `pg_dump -h localhost -U forgeops_owner -d forgeops -F c -f forgeops_backup.dump` |

## 6. Identifiers

| Prefix | Object | Example |
|---|---|---|
| `FOPS-INC-` / `-REQ-` / `-DCR-` / `-PQY-` | Ticket: incident / service request / data correction / partner query | `FOPS-PQY-001026` |
| `DQF-` | Data-quality finding | `DQF-001012` |
| `DLQ-` | Dead-letter entry | `DLQ-001071` |
| `ING-` (`ING-H…` historical) | Ingestion run | `ING-001093` |
| `REC-` | Reconciliation run | `REC-001092` |
| `DQR-` | Data-quality run | `DQR-001040` |
| `SQLR-` | SQL Lab run | `SQLR-001061` |
| `RIQ-` | ResolveIQ investigation | `RIQ-001100` |
| `FAC-01` … `FAC-08`, `FAC04-L01` | Facility, production line | — |
| `B-04-261226-L01` | Batch: facility 04, production day 2026-12-26, line 01 | — |
| `SQL-01` … `SQL-27` | SQL investigation | — |
| `DQ-001` … `DQ-013` | Data-quality rule | — |

## 7. Defaults worth remembering

| Item | Default |
|---|---|
| SLA (response / resolution / escalate after) | SEV1 15 min / 4 h / 1 h · SEV2 30 min / 8 h / 4 h · SEV3 4 h / 3 d / 2 d · SEV4 1 d / 10 d / 7 d |
| Lockout | 5 failed sign-ins → 15 minutes |
| Session | 60 minutes |
| Integration health | DOWN ≥ 50 % failures (last hour); STALE no success for max(3 × frequency, 60 min); DEGRADED error rate ≥ 10 %, p95 > 2 s, lag > SLA, open drift or new DLQ entries |
| Auto incident from ingestion | ≥ 10 records and ≥ 50 % rejected |
| DLQ retries | 1, 2, 4 … minutes, capped at 1 hour |
| Reconciliation period | up to 92 days |
| SQL Lab | read-only role, statement timeout, row cap, ranges ≤ 120 days |
| ResolveIQ | offline engine unless `FORGEOPS_LLM_PROVIDER=anthropic`; model `claude-opus-5-5` |
