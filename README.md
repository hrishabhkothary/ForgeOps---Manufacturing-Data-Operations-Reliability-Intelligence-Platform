# ForgeOps — Manufacturing Data Operations & Reliability Intelligence Platform

ForgeOps is a locally runnable platform for the people who keep manufacturing data trustworthy: it ingests
production data from contract-manufacturing partners, detects when that data is missing, late, duplicated or
malformed, and gives analysts the tools to investigate, fix and document the problem.

It has three integrated modules:

| Module | What it does |
|---|---|
| **ForgeOps Core** | Manufacturing dashboards and data explorer (traceability by serial, batch, component lot), incident and support-request lifecycle with SLAs, root cause analysis (RCA) with review/approval, 13 data-quality rules. |
| **PartnerSync** | Partner ingestion over REST polling, CSV/JSON files, signed webhooks, scheduled batch and a simulated event stream; schema registry and drift detection, retries with backoff, dead-letter queue, idempotency, integration health monitoring, four reconciliation types. |
| **ResolveIQ** | AI investigation copilot. Runs 12 approved, read-only tools (SQL diagnostics, logs, runbooks, health...) and returns findings that each cite their evidence. Works fully **offline** (deterministic engine, no API key) or with a **live Anthropic Claude** model; also exposed to Claude Code and other clients as an **MCP server**. |

Plus a **SQL Investigation Lab** (27 documented investigation queries + guarded ad-hoc SQL on a read-only role),
role-based access control (4 roles), an immutable audit trail, and a Streamlit web interface.

> **All data is synthetic.** The brand owner ("Helioform Electronics"), the four manufacturing partners and their
> eight facilities are fictional. ForgeOps is an independent portfolio project and is not affiliated with,
> developed for or endorsed by any real company.

---

## Quick start (Windows 11, PowerShell)

Prerequisites: **Python 3.12**, **PostgreSQL** (tested with 19.0) running locally, ~2 GB free disk.
The full, step-by-step guide for beginners is [docs/12 — Beginner Installation and Setup Handbook](docs/12_Beginner_Installation_and_Setup_Handbook.md).

```powershell
cd E:\ForgeOps                                                    # the project folder
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned  # only if scripts are blocked; this window only
.\scripts\setup.ps1 -CreateDatabase   # venv, pinned dependencies, .env with random secrets, roles + databases
                                      # (asks once for the postgres password), migrations
.\scripts\seed_demo_data.ps1          # synthetic demo data + 7 scenarios (~1 minute, once)
.\scripts\start.ps1                   # API + web interface in the background
.\scripts\verify.ps1                  # 15 end-to-end checks
```

| What | Where |
|---|---|
| Web interface | http://127.0.0.1:8501 |
| API documentation (Swagger UI) | http://127.0.0.1:8000/docs |
| Health / readiness | http://127.0.0.1:8000/api/v1/health/ready |
| Stop everything | `.\scripts\stop.ps1` |

**Demo users** (password = `FORGEOPS_DEMO_USER_PASSWORD` in `.env`, default `ForgeOps-Demo-2026!`):

| Username | Role | Sees |
|---|---|---|
| `admin` | Administrator | everything, approves RCAs and schema versions, audit log, users |
| `analyst` (also `analyst2`, `analyst3`) | Technical analyst | investigates, ingests, reprocesses, runs SQL and ResolveIQ |
| `ops.viewer` | Operations viewer | read-only dashboards, tickets, catalog SQL |
| `partner.acw`, `partner.nds` | Partner viewer | only their own partner's data; can raise partner queries |

## A five-minute demonstration

1. Sign in as `analyst`. **Overview** shows production, data quality, integration health and support KPIs.
2. **Incident Management** → open the partner query *"Facility 04 production data from <yesterday> missing in ForgeOps"*.
3. **ResolveIQ AI Copilot** → pick the first sample question, link the ticket, **Investigate**: it finds the rejected
   ingestion run, the three renamed CSV columns and the empty batch — every finding cites its evidence.
4. **Partner Integrations → Schema drift & registry** → **Draft schema**; sign in as `admin` and approve it.
5. **Dead-letter queue** → **Bulk reprocess** the run → **Data Reconciliation** shows FAC-04 back at 100 %.
6. Complete and approve the RCA, resolve the ticket — the partner sees the outcome, the audit log shows every step.

The full scripted walkthrough is in [docs/scenarios](docs/scenarios/Demonstration_Scenarios_and_Sample_RCAs.md).

## Documentation

**Everything in one book:** [docs/ForgeOps_Complete_Documentation.pdf](docs/ForgeOps_Complete_Documentation.pdf)
— every document below plus the generated references, with a table of contents, bookmarks, internal links and drawn
diagrams. It is built from these files, so it never drifts from them: `python -m forgeops.cli docs pdf`.

| # | Document |
|---|---|
| 00 | [Project Overview](docs/00_Project_Overview.md) |
| 01 | [Requirements and Functional Specifications](docs/01_Requirements_and_Functional_Specifications.md) |
| 02 | [System Architecture](docs/02_System_Architecture.md) (also [ARCHITECTURE.md](ARCHITECTURE.md)) |
| 03 | [Module Documentation](docs/03_Module_Documentation/README.md) — one document per module |
| 04 | [Technology Stack and Justification](docs/04_Technology_Stack_and_Justification.md) |
| 05 | [Database Documentation](docs/05_Database_Documentation.md) + [generated schema reference](docs/reference/database_schema_reference.md) |
| 06 | [API Documentation](docs/06_API_Documentation.md) + [generated endpoint reference](docs/reference/api_endpoint_reference.md) + [Postman collection](postman/ForgeOps.postman_collection.json) |
| 07 | [SQL Investigation Handbook](docs/07_SQL_Investigation_Handbook.md) + [generated catalog reference](docs/reference/sql_catalog_reference.md) |
| 08 | [PartnerSync Integration Handbook](docs/08_PartnerSync_Integration_Handbook.md) |
| 09 | [ResolveIQ and MCP Technical Handbook](docs/09_ResolveIQ_and_MCP_Technical_Handbook.md) |
| 10 | [Testing and UAT Report](docs/10_Testing_and_UAT_Report.md) |
| 11 | [SOP and Operational Runbooks](docs/11_SOP_and_Operational_Runbooks.md) ([knowledge_base/](knowledge_base)) |
| 12 | [Beginner Installation and Setup Handbook](docs/12_Beginner_Installation_and_Setup_Handbook.md) |
| 13 | [Deployment Guide](docs/13_Deployment_Guide.md) |
| 14 | [Future Roadmap](docs/14_Future_Roadmap.md) |
| 15 | [User Interface Guide](docs/15_User_Interface_Guide.md) — every page, tab and button, by role |
| 16 | [Quick Reference](docs/16_Quick_Reference.md) — addresses, users, commands, files, everyday tasks |
| 17 | [Glossary and FAQ](docs/17_Glossary_and_FAQ.md) |
| — | [Demonstration scenarios and sample RCAs](docs/scenarios/Demonstration_Scenarios_and_Sample_RCAs.md), [BUILD_PROGRESS.md](BUILD_PROGRESS.md) |
| — | Generated from the code ([docs/reference/](docs/reference)): [CLI and scripts](docs/reference/cli_and_scripts_reference.md), [configuration](docs/reference/configuration_reference.md), [dependencies](docs/reference/dependency_reference.md), [project structure](docs/reference/project_structure.md) and the schema, endpoint and SQL catalog references above |

## Technology

Python 3.12 · FastAPI · PostgreSQL · SQLAlchemy 2 · Alembic · Pydantic · Streamlit · Pandas · Plotly ·
Anthropic Python SDK (optional live mode) · official MCP Python SDK · pytest · ruff. Exact versions are pinned in
[requirements.txt](requirements.txt); every choice is justified in [docs/04](docs/04_Technology_Stack_and_Justification.md).

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest            # unit + integration + end-to-end (uses the forgeops_test database)
```

The latest executed results are recorded in [docs/10](docs/10_Testing_and_UAT_Report.md).

## AI provider and costs

ResolveIQ runs **without any API key** using its offline engine, and the interface always shows which engine
produced a report. Live mode (`FORGEOPS_LLM_PROVIDER=anthropic`) calls the Anthropic API, which is **billed
separately** from any Claude subscription — a Claude Code subscription does not include API usage. Sign in once
with `ant auth login` (Claude Console account) or set `ANTHROPIC_API_KEY` in `.env`; see [docs/09](docs/09_ResolveIQ_and_MCP_Technical_Handbook.md).

## Safety by design

Read-only database role for all diagnostics · parameterised catalog queries for the AI · guarded ad-hoc SQL ·
no AI write actions (it cannot close tickets, reprocess data or change configuration) · prompt-injection
detection on all untrusted text · append-only audit log enforced by a database trigger · secrets only in `.env`
(never committed) and masked in all output · setup scripts never delete data; the only destructive operation,
[`scripts/reset_database.ps1`](scripts/reset_database.ps1), is separate and asks for explicit confirmation.

## Licence

No licence has been chosen yet. Until one is added, all rights are reserved by the author.
