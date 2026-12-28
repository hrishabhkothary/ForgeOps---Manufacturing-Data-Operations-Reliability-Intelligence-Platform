# 12 — Beginner Installation and Setup Handbook (Windows)

This handbook takes you from an empty Windows PC to a running ForgeOps with demo data, a completed demo
investigation, passing tests and the MCP server connected. It assumes you can open VS Code and type commands in
PowerShell, and nothing more.

**How to read each step.** Every step tells you **where** to run the command, the **command** itself (copy and
paste it), **what it does**, **what success looks like**, **what to do if it fails**, and the **next step**.

**Conventions**

- The project folder is `E:\ForgeOps` in the examples. If yours is elsewhere, replace `E:\ForgeOps` with your path.
- "Project terminal" = the PowerShell terminal inside VS Code, opened in the project folder (Step 7). Its prompt
  looks like `PS E:\ForgeOps>` (or `(.venv) PS E:\ForgeOps>` once the virtual environment is active).
- Lines starting with `#` inside code blocks are comments; you do not need to type them.
- Nothing in this guide asks you to disable antivirus, Windows Defender, the firewall or User Account Control.

**Fast path for the impatient.** Steps 8–14 are automated by three scripts. After Steps 1–7 you can run:

```powershell
.\scripts\setup.ps1 -CreateDatabase
.\scripts\seed_demo_data.ps1
.\scripts\start.ps1
.\scripts\verify.ps1
```

…and continue at Step 17. The individual steps below explain what those scripts do and how to do each part by hand.

---

## Step 1 — Required hardware and software

| Item | Requirement | Notes |
|---|---|---|
| Operating system | Windows 10 or 11, 64-bit | Developed and tested on Windows 11 |
| Memory | 8 GB RAM | ForgeOps itself uses about 500 MB; PostgreSQL and the browser use the rest |
| Disk | ~1.5 GB free | Python packages ≈ 600 MB, PostgreSQL ≈ 500 MB, demo database ≈ 100 MB |
| Python | **3.12.x** | 3.13/3.14 are not supported: the pinned dependencies were verified on 3.12 |
| PostgreSQL | **15 or newer** | Tested with PostgreSQL 19.0. Version 15+ is needed for the database bootstrap script |
| VS Code | any recent version | With the *Python* extension (Microsoft) recommended |
| Browser | Edge, Chrome or Firefox | For the web interface and the API documentation |
| Internet | for installation only | ForgeOps runs offline; only the optional live AI mode calls the internet |
| Git | optional | Only needed for version control |

**Next:** Step 2.

## Step 2 — Check the Python installation

**Where:** any PowerShell window (Start menu → type *PowerShell* → *Windows PowerShell*).

```powershell
py --list
python --version
```

**What it does:** `py --list` asks the Windows *Python launcher* which Python versions are installed;
`python --version` shows the version that runs when you type `python`.

**Success looks like:** a line containing `-V:3.12` in the `py --list` output, for example:

```
 -V:3.14 *        Python 3.14 (64-bit)
 -V:3.12          Python 3.12 (64-bit)
```

It does **not** matter that another version is marked `*` (default): ForgeOps always uses 3.12 explicitly.

**If it fails:**
- `py : The term 'py' is not recognized` → the Python launcher is not installed; go to Step 3.
- No `3.12` in the list → go to Step 3.
- `python` opens the Microsoft Store → that is only a placeholder; install Python in Step 3.

**Next:** Step 3 if 3.12 is missing, otherwise Step 4.

## Step 3 — Install and verify Python 3.12

**Where:** any PowerShell window. Administrator rights are **not** needed.

```powershell
winget install --id Python.Python.3.12 -e --scope user
```

**What it does:** installs Python 3.12 for your user account with the Windows package manager. Alternatively
download *Python 3.12.x Windows installer (64-bit)* from https://www.python.org/downloads/windows/ and run it
(tick *Add python.exe to PATH* only if you want 3.12 as your default; it is not required).

Close the PowerShell window, open a **new** one (so it sees the new installation) and verify:

```powershell
py -3.12 --version
```

**Success looks like:** `Python 3.12.10` (any 3.12.x is fine).

**If it fails:**
- `No suitable Python runtime found` → the installation did not finish; re-run the winget command and read its
  messages, or use the python.org installer.
- `winget` not recognised → install *App Installer* from the Microsoft Store, or use the python.org installer.

**Next:** Step 4.

## Step 4 — Install or verify PostgreSQL

**Where:** any PowerShell window.

Check whether PostgreSQL is already installed and running:

```powershell
Get-Service -Name postgresql*
```

**Success looks like:**

```
Status   Name               DisplayName
------   ----               -----------
Running  postgresql-x64-19  postgresql-x64-19 - PostgreSQL Server 19
```

If you see `Running`, PostgreSQL is ready — note the version in the name and continue to Step 5.

**To install it:** download the Windows installer from https://www.postgresql.org/download/windows/ (EDB
installer) or run, in an **Administrator** PowerShell:

```powershell
winget install --id PostgreSQL.PostgreSQL.18 -e
```

During the graphical installation:
1. Keep the default port **5432**.
2. Choose a password for the **postgres** superuser and **write it down** — Step 5 asks for it once.
3. You can untick *Stack Builder*; it is not needed.

Verify the client tool (adjust `18` to your version):

```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" --version
```

**Success looks like:** `psql (PostgreSQL) 18.x`.

**If it fails:**
- Service `Stopped` → open the *Services* app (`services.msc`), right-click the PostgreSQL service → *Start*, and
  set *Startup type* to *Automatic*.
- Port 5432 already used by another PostgreSQL → either use that server, or set `FORGEOPS_DB_PORT` in `.env`
  (Step 11) to the port you chose.

**Next:** Step 5.

## Step 5 — Create the project database and database users

ForgeOps uses three database roles (least privilege) and two databases:

| Role | Used by | Can do |
|---|---|---|
| `forgeops_owner` | migrations, seeding | create and change tables |
| `forgeops_app` | the API | read and write data; can only *append* to the audit log |
| `forgeops_readonly` | SQL Lab, ResolveIQ | read only, 20 s statement timeout, cannot see password hashes |

Databases: `forgeops` (the application) and `forgeops_test` (automated tests only).

**Where:** a PowerShell window **in the project folder**:

```powershell
cd E:\ForgeOps
py -3.12 -m forgeops.cli init-env
```

**What it does:** creates the configuration file `.env` from `.env.example` and fills every `<generated>` value
(database passwords, token signing key, partner secrets) with a long random secret. It never overwrites values you
already have. This works with a plain Python 3.12 — nothing else needs to be installed yet.

**Success looks like:** `Created E:\ForgeOps\.env with generated secrets for: FORGEOPS_DB_OWNER_PASSWORD, ...`

Now create the roles and databases:

```powershell
.\scripts\create_database.ps1
```

**What it does:** reads the role names and passwords from `.env`, finds `psql.exe`, and runs
`scripts\sql\create_database.sql` as the PostgreSQL superuser. psql asks for the **postgres password** from Step 4
(typing is invisible — that is normal). The passwords are passed through environment variables, never on the command
line, and are not stored anywhere new. The script is safe to run again: it creates only what is missing and
re-synchronises the role passwords with `.env`; it never drops anything.

**Success looks like:**

```
==> Connecting as PostgreSQL superuser 'postgres' (psql will ask for its password)
Password for user postgres:
--- Creating / updating roles
--- Creating databases (if missing)
...
ForgeOps database bootstrap complete.
  [OK]   Roles and databases are ready.
```

**If it fails:**
- `running scripts is disabled on this system` → allow local scripts **for this window only** and retry:
  `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`
- `...is not digitally signed` (the project was downloaded as a ZIP) → after reviewing the scripts, unblock them
  once: `Get-ChildItem .\scripts\*.ps1 | Unblock-File`
- `password authentication failed for user "postgres"` → wrong superuser password; retry.
- `psql.exe not found` → pass the path: `.\scripts\create_database.ps1 -PsqlPath "C:\Program Files\PostgreSQL\18\bin\psql.exe"`
- `could not connect to server` → the PostgreSQL service is not running (Step 4).

**Next:** Step 6.

## Step 6 — Open the project folder in VS Code

**Where:** VS Code.

Either *File → Open Folder…* → select `E:\ForgeOps` → *Select Folder*, or from PowerShell:

```powershell
code E:\ForgeOps
```

If VS Code asks *Do you trust the authors of the files in this folder?*, choose **Yes, I trust the authors**
(the folder contains the scripts you will run).

**Success looks like:** the Explorer panel lists `forgeops`, `docs`, `scripts`, `tests`, `README.md`, …

**If it fails:** `code` not recognised → use *File → Open Folder* instead (or reinstall VS Code with *Add to PATH*).

**Next:** Step 7.

## Step 7 — Open and use the VS Code terminal

**Where:** VS Code → menu *View → Terminal* (shortcut ``Ctrl+` ``).

Make sure the terminal is **PowerShell**: the drop-down at the top right of the terminal panel shows *powershell*. If
it shows *cmd* or *bash*, click the `˅` next to `+` and choose *PowerShell*.

**Success looks like:** a prompt ending in `PS E:\ForgeOps>`. If it shows another folder, type `cd E:\ForgeOps`.

Useful terminal tips: ``Ctrl+C`` stops a running program; `↑` repeats earlier commands; `cls` clears the screen;
the `+` button opens a second terminal (you need two in Steps 15–16 if you start the servers by hand).

**Next:** Step 8.

## Step 8 — Create the Python virtual environment

**Where:** project terminal.

```powershell
py -3.12 -m venv .venv
```

**What it does:** creates the folder `.venv` with a private copy of Python 3.12, so ForgeOps' packages never
conflict with other projects.

**Success looks like:** no output; a `.venv` folder appears in the Explorer panel.

**If it fails:** `Error: [WinError 5] Access is denied` → the folder is read-only or locked by another program;
close other terminals/editors using it and retry, or move the project to a folder you own (for example `E:\ForgeOps`).
If `.venv` already exists from an earlier attempt, you can keep it — Step 10 reuses it.

**Next:** Step 9.

## Step 9 — Activate the virtual environment in PowerShell

**Where:** project terminal.

```powershell
.\.venv\Scripts\Activate.ps1
python --version
```

**What it does:** makes `python` and `pip` in this terminal point to `.venv`.

**Success looks like:** the prompt starts with `(.venv)` and `python --version` prints `Python 3.12.x`.

Tell VS Code to use it too: ``Ctrl+Shift+P`` → *Python: Select Interpreter* → choose the entry with `.venv`.
New VS Code terminals then activate it automatically.

**If it fails:**
- `running scripts is disabled` → `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned`, then retry.
- You can also skip activation and call the interpreter directly: every command in this guide written as
  `python ...` can be run as `.\.venv\Scripts\python.exe ...`.

**Next:** Step 10.

## Step 10 — Install the project dependencies

**Where:** project terminal, with `(.venv)` active.

```powershell
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps -e .
python -m pip check
```

**What it does:** installs the exact, tested versions of every library (`requirements.txt`) plus the test, lint and
documentation tools (pytest, pytest-cov, ruff, and reportlab, which builds the documentation PDF), then registers the
`forgeops` package itself in *editable* mode (your code changes apply immediately). `pip check` confirms that nothing is inconsistent. The first run downloads the packages and takes a
few minutes.

**Success looks like:** `Successfully installed ...` and finally `No broken requirements found.`

**If it fails:** see *Troubleshooting → Dependency installation errors* at the end of this guide.

> **Automated alternative for Steps 8–13:** `.\scripts\setup.ps1` (add `-CreateDatabase` to also run Step 5)
> performs these steps with checks and clear messages. It never deletes files or data and can be re-run safely.

**Next:** Step 11.

## Step 11 — Configure the .env file

**Where:** VS Code Explorer → open `.env` (created in Step 5).

`.env` holds all configuration and secrets. It is listed in `.gitignore` and must **never** be committed or shared.
`.env.example` documents every setting with safe placeholders. The values you may want to change:

| Setting | Default | Meaning |
|---|---|---|
| `FORGEOPS_DB_HOST` / `FORGEOPS_DB_PORT` | `localhost` / `5432` | Where PostgreSQL runs |
| `FORGEOPS_DB_NAME` / `FORGEOPS_DB_TEST_NAME` | `forgeops` / `forgeops_test` | Application and test databases |
| `FORGEOPS_API_PORT` / `FORGEOPS_API_BASE_URL` | `8000` / `http://127.0.0.1:8000` | Change **both** together |
| `FORGEOPS_UI_PORT` | `8501` | Web interface port |
| `FORGEOPS_DEMO_USER_PASSWORD` | `ForgeOps-Demo-2026!` | Password of all demo users (set before seeding) |
| `FORGEOPS_LLM_PROVIDER` | `offline` | `anthropic` enables the live AI mode (Step 24) |
| `FORGEOPS_SCHEDULER_ENABLED` | `false` | `true` runs the batch drop-folder job inside the API |

Check the configuration (secrets are printed masked):

```powershell
python -m forgeops.cli check-config
```

**Success looks like:** a JSON summary in which every secret is shown only as `"set (hidden)"`, and no `PROBLEM:` line.

**If it fails:** `PROBLEM: FORGEOPS_JWT_SECRET is missing or a placeholder` (or similar) → run
`python -m forgeops.cli init-env`, which fills missing values without touching the others.

**Next:** Step 12.

## Step 12 — Connect the application to PostgreSQL

**Where:** project terminal.

```powershell
python -m forgeops.cli db-check
```

**What it does:** connects with each of the three roles and reports the server version and whether the session is
read-only.

**Success looks like:** three entries with `"ok": true`; the `readonly` entry shows `"read_only": "on"`.

**If it fails:** an entry shows `"ok": false` with the error — see *Troubleshooting → Database connection errors*.
The most common cause is that Step 5 was not completed, or `.env` passwords were changed afterwards (re-run
`.\scripts\create_database.ps1` to re-synchronise them).

**Next:** Step 13.

## Step 13 — Execute the database migrations

**Where:** project terminal.

```powershell
python -m forgeops.cli migrate
python -m forgeops.cli migration-status
```

**What it does:** Alembic creates the 44 tables, constraints, indexes, sequences and the audit-log protection
trigger as the owner role, then grants each role exactly the privileges it needs. Running it again does nothing if
the schema is already current.

**Success looks like:** `Database upgraded to head.` and `"up_to_date": true`.

Optional — prepare the test database now (the test suite also does this itself):

```powershell
$env:FORGEOPS_DB_NAME = "forgeops_test"; python -m forgeops.cli migrate; Remove-Item Env:FORGEOPS_DB_NAME
```

**If it fails:** `permission denied for schema public` → Step 5 did not finish; re-run it.
`connection ... failed` → Step 12.

**Next:** Step 14.

## Step 14 — Generate and load the synthetic data

**Where:** project terminal.

```powershell
.\scripts\seed_demo_data.ps1
```

(or `python -m forgeops.cli seed` — same result, JSON output)

**What it does:** generates 21 days of realistic, entirely fictional manufacturing data for 4 partners, 8 facilities
and 24 production lines — about 6,000 devices, 41,000 production events, shipments, partner reports, API traffic —
and replays seven problem scenarios through the real services (duplicate serials, missing events, an unannounced
partner schema change, a stream delay, an API error burst, a shipment mismatch, a clock fault), plus ticket history,
RCAs, data-quality findings and the 13 knowledge-base runbooks. The same seed and date always produce the same data.
It runs in one transaction (all or nothing) and takes about a minute. **Running it again adds nothing** — it reports
that the data is already loaded.

**Success looks like:**

```
  [OK]   Demo data loaded in 52 s (profile default, seed 42, anchor date 2026-12-27, 21 days)
           production_events       41,607
           ...
         Demonstration scenario tickets:
           S3   FOPS-INC-001025
           S3_QUERY FOPS-PQY-001026
```

Options: `-DataProfile small` (7 days, quicker), `-DataProfile large` (30 days, more lines), `-Seed 7`,
`-AnchorDate 2026-12-01`.

**If it fails:** `Database contains data but no seed metadata` → the database has other data; seeding refuses
to mix. To start completely fresh, use the separate, destructive reset (asks you to type a confirmation):
`.\scripts\reset_database.ps1 -Reseed`.

**Next:** Step 15.

## Step 15 — Start the FastAPI backend

**Option A (recommended) — both servers in the background:**

```powershell
.\scripts\start.ps1
```

**What it does:** starts the API and the web interface as background processes (logs in `logs\api.log` and
`logs\ui.log`, process ids in `.run\`), waits until both answer their health checks, generates one round of
simulated live partner traffic so the integration monitor shows current activity, and opens the browser.
Options: `-NoTraffic`, `-NoBrowser`.

**Success looks like:**

```
==> Starting the ForgeOps API
  [OK]   api is running (PID 1892) - log: logs\api.log
==> Starting the ForgeOps web interface
  [OK]   ui is running (PID 11084) - log: logs\ui.log
ForgeOps is running.
         Web interface     http://127.0.0.1:8501
         API (Swagger UI)  http://127.0.0.1:8000/docs
```

**Option B — in the foreground** (you see the logs live; ``Ctrl+C`` stops it). In the project terminal:

```powershell
python -m forgeops.cli serve-api
```

Success looks like `Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)`. Leave this terminal open.

**If it fails:** `Port 8000 is already used by another program` → *Troubleshooting → Port conflicts*. Otherwise
read the last lines of `logs\api.log` (`Get-Content logs\api.log -Tail 30`).

**Next:** Step 16.

## Step 16 — Start the Streamlit frontend

With Option A of Step 15 it is already running — skip to Step 17.

**Option B:** open a **second** terminal (`+` in the terminal panel), activate the environment and start the UI:

```powershell
.\.venv\Scripts\Activate.ps1
python -m forgeops.cli serve-ui
```

**Success looks like:**

```
  You can now view your Streamlit app in your browser.
  URL: http://127.0.0.1:8501
```

**If it fails:** see *Troubleshooting → Streamlit startup problems*.

**Next:** Step 17.

## Step 17 — Access the application in a browser

Open **http://127.0.0.1:8501**.

**Success looks like:** the ForgeOps sign-in page with *Username* and *Password* fields.

**If it fails:** *This site can't be reached* → the UI is not running (Step 16). The page loads but shows *Cannot
reach the ForgeOps API* → the API is not running (Step 15).

**Next:** Step 18.

## Step 18 — Access the Swagger API documentation

Open **http://127.0.0.1:8000/docs** (interactive Swagger UI) or **http://127.0.0.1:8000/redoc** (reading view).

To call protected endpoints: click **Authorize** (top right), enter a demo username and password (Step 19) in the
*OAuth2 password* form, click *Authorize*, then *Close*. Now expand an endpoint, for example
`GET /api/v1/dashboard/overview`, click *Try it out* → *Execute*.

**Success looks like:** response code `200` with JSON data. Without authorising you get `401` — expected.

A ready-made Postman collection with all 101 operations is in `postman\ForgeOps.postman_collection.json`
(see docs/06).

**Next:** Step 19.

## Step 19 — Log in with the demo credentials

All demo users share the password in `FORGEOPS_DEMO_USER_PASSWORD` (default **`ForgeOps-Demo-2026!`**).

| Username | Role | Try this |
|---|---|---|
| `analyst` | Technical analyst | the main role for investigations (start here) |
| `admin` | Administrator | approve RCAs and partner schema versions, audit log, user management |
| `ops.viewer` | Operations viewer | read-only: notice that write buttons and some pages are absent |
| `partner.acw` | Partner viewer (Altamira) | sees only Altamira data; can raise partner queries |
| `partner.nds` | Partner viewer (Nordhavn) | sees only Nordhavn data |

**Success looks like:** the *Overview* dashboard and, in the sidebar, your name, role and the page list.
Five wrong passwords in a row lock an account for 15 minutes (an administrator can unlock it in *System Settings*).

**Next:** Step 20.

## Step 20 — Explore each module

Pages appear in the sidebar according to your role:

| Section | Page | What to look at |
|---|---|---|
| Operations | **Overview** | KPIs, production per facility per day, partner integration health, open data-quality findings, ticket status. Every chart has a *table view* and metric definitions |
| | **Manufacturing Operations** | Output and first-pass yield per line; drill down facility → batches → batch detail (missing/duplicate events) |
| | **Production Data Explorer** | Trace a serial number (events, components, upstream lots), browse events, batches, work orders, shipments, component-lot impact |
| PartnerSync | **Partner Integrations** | Health & traffic per integration, ingestion runs, dead-letter queue, schema drift & registry, *Ingest data* (upload, poll Kestrel, stream Sundara, send a signed Nordhavn webhook, run the batch job) |
| | **Data Reconciliation** | Run the four reconciliations and inspect every exception |
| Support | **Incident Management** | Queue with SLA status, ticket detail and history, assign/notes/evidence/escalate, create tickets, SLA & performance |
| | **Root Cause Analysis** | Structured RCA editor, approval workflow, Markdown export |
| | **Data Quality** | Findings with triage, trends, rules and runs |
| Investigation | **SQL Investigation Lab** | 27 documented investigations with parameters and EXPLAIN; ad-hoc read-only SQL; run history |
| | **ResolveIQ AI Copilot** | Evidence-based investigations (offline engine by default) |
| | **Knowledge Base** | 13 runbooks and SOPs with full-text search |
| Administration | **Audit Logs** (admin) | Every sign-in, change, denied access and AI tool call |
| | **System Settings** | Your profile; for admins: users, SLA policies, system information |

**Next:** Step 21.

## Step 21 — Execute a demonstration incident investigation

Scenario: Altamira (ACW) reports that yesterday's production at Facility 04 is missing in ForgeOps.

1. Sign in as **analyst**. Open **Incident Management → Queue**, search `Facility 04`, open the partner query
   *Facility 04 production data from … missing in ForgeOps* (also note the automatic incident
   *ACW production event ingestion rejecting records - FAC-04*). Under *Assign*, pick yourself and click **Assign**;
   under *Change status*, choose **INVESTIGATING** and click **Apply**.
2. **SQL Investigation Lab → SQL-02 *Batches planned for a day with no production events*** → set the production
   date to *yesterday* (the date in the ticket title) → **Execute**. A FAC-04 batch has zero events.
3. **ResolveIQ AI Copilot** → choose the first sample question → paste the ticket number in *Link ticket* →
   **Investigate**. Within seconds the report shows CONFIRMED findings, each citing evidence (E1, E2 …): the
   ingestion run that rejected every record, the renamed columns (`serial` → `serial_number`, `event_time` →
   `event_timestamp`, `station` → `station_id`), the empty batch and the partner's reported units. The page banner says *Offline demonstration engine — no
   language model is used* and the report header *OFFLINE deterministic engine (no LLM)*. Under *Human actions*, tick
   *I reviewed the draft…* and click **Save RCA draft to ticket**.
4. **Partner Integrations → Schema drift & registry** → **Draft schema** for that run. Sign out, sign in as
   **admin**, click **Approve (previous version stays accepted as DEPRECATED)** on the proposed version.
5. As **analyst**: **Dead-letter queue** → filter by the run → **Bulk reprocess**. All quarantined records are
   validated again and accepted.
6. **Data Reconciliation** → *Partner vs internal production*, FAC-04, yesterday → **Run reconciliation**: 100 %.
7. **Root Cause Analysis** → open the ticket's draft, complete the root cause (status CONFIRMED) and resolution,
   **Save draft**, then **Submit for review**; as **admin** click **Approve RCA**.
8. **Incident Management** → add a note for the partner (not internal); *Change status* → **RESOLVED**,
   resolution code *CONFIGURATION_CHANGE*, resolution notes → **Apply**; then *Change status* → **CLOSED**. Sign in as **partner.acw**: the partner sees the resolution. As **admin**, **Audit Logs** shows
   every step, including ResolveIQ's tool calls.

The same journey is executed automatically by `tests/e2e/test_partner_data_incident_journey.py`. All seven
scenarios are described in [docs/scenarios](scenarios/Demonstration_Scenarios_and_Sample_RCAs.md).

**Next:** Step 22.

## Step 22 — Run the automated tests

**Where:** project terminal with `(.venv)`. PostgreSQL must be running; the API does **not** need to run.

```powershell
python -m pytest
```

**What it does:** runs the unit, integration and end-to-end tests. The integration tests use **only** the
`forgeops_test` database: they reset it and load the small demo profile at the start (the suite refuses to run if
the test database name equals the main one). Your demo data in `forgeops` is never touched.

**Success looks like:** dots and finally a line such as `322 passed in 143.50s (0:02:23)` (the number grows as tests
are added; the time depends on your machine).

Useful variants:

```powershell
python -m pytest tests\unit                 # pure logic only, no database (~15 s, most of it the PDF layout test)
python -m pytest -m "not slow"              # skip the UI, MCP-subprocess and PDF layout tests (~1 min)
python -m pytest --cov=forgeops             # with a coverage report
python -m ruff check forgeops tests         # code style / lint
```

**If it fails:** read the first failure message. `FATAL: database "forgeops_test" does not exist` → Step 5 was not
completed. Connection errors → PostgreSQL is not running.

**Next:** Step 23.

## Step 23 — Connect the MCP server

ResolveIQ's 12 read-only tools are also available to any MCP client, such as Claude Code. Print the exact command
for your checkout:

```powershell
python -m forgeops.cli mcp-config
```

It prints, for example:

```
claude mcp add --transport stdio forgeops-resolveiq -- "E:\ForgeOps\.venv\Scripts\python.exe" -m forgeops.resolveiq.mcp_server
```

Run that command in a terminal where Claude Code is installed (add `--scope user` to make it available in every
project). Then start Claude Code and type `/mcp`: **forgeops-resolveiq** should show *connected*. Ask, for example:
*"Use the forgeops-resolveiq tools to check the health of the ACW integration and list open schema drift."*

Alternatively copy `.mcp.json.example` to `.mcp.json` in the project folder and adjust the path; Claude Code asks
you to approve project-scoped servers the first time.

The MCP server reads `.env`, connects to the same database (PostgreSQL must be running; the API does not need to),
runs as the service account `svc.resolveiq-mcp` and records every tool call in the audit log with source *MCP*.

**If it fails:** see *Troubleshooting → MCP connection errors*.

**Next:** Step 24.

## Step 24 — Configure a live LLM provider (optional)

ForgeOps is fully usable without any AI provider. Live mode lets a Claude model plan the investigation and write the
report from the same approved tools.

> **Cost:** live mode calls the Anthropic API, which is **billed separately** from any Claude subscription. A Claude
> Code (or Claude Pro/Max) subscription does **not** include API usage.

1. **Credentials — choose one:**
   - **Recommended:** sign in once with the Anthropic CLI: `ant auth login` (a Claude Console account; no key to
     copy). The SDK picks the profile up automatically.
     *If you also use Claude Code on this computer and it warns that its own `/login` is expiring or has ended, run
     `/login` in Claude Code first: otherwise Claude Code can switch to this Console sign-in, which sends the
     conversation to the Console organisation and bills it.*
   - **Or** create an API key in the Claude Console and put it in `.env`: `ANTHROPIC_API_KEY=sk-ant-...`
2. In `.env` set `FORGEOPS_LLM_PROVIDER=anthropic` (model: `FORGEOPS_ANTHROPIC_MODEL`, default `claude-opus-5-5`).
3. Restart: `.\scripts\stop.ps1` then `.\scripts\start.ps1`.

**Success looks like:** the ResolveIQ page shows the green banner *Live provider: Anthropic, model
claude-opus-5-5*, and reports are labelled *LIVE model (claude-opus-5-5)*. If the provider fails (no credentials, network, rate limit), ResolveIQ falls back to the offline
engine and labels the report **OFFLINE_FALLBACK** with the reason (set `FORGEOPS_LLM_FALLBACK_TO_OFFLINE=false` to
show an error instead).

To switch back: `FORGEOPS_LLM_PROVIDER=offline` and restart.

**Next:** Step 25.

## Step 25 — Stop and restart the application

```powershell
.\scripts\stop.ps1        # stops exactly the processes start.ps1 started (by their PID files)
.\scripts\start.ps1       # starts them again
.\scripts\verify.ps1      # optional: 15 end-to-end checks
```

Foreground servers (Option B) stop with ``Ctrl+C`` in their terminal.

After a reboot: PostgreSQL starts automatically (if its service is *Automatic*); just run `.\scripts\start.ps1`.
Your data stays in the database between restarts.

**Success looks like:** `[OK] ui stopped (PID …)` / `[OK] api stopped (PID …)`; ports 8000 and 8501 are free.

**Where to go next:** the screen-by-screen [User Interface Guide](15_User_Interface_Guide.md), the one-page
[Quick Reference](16_Quick_Reference.md), the [Glossary and FAQ](17_Glossary_and_FAQ.md), and the complete
documentation book `docs\ForgeOps_Complete_Documentation.pdf`. The book is rebuilt from the repository's documents
with `python -m forgeops.cli docs pdf`.

---

## Troubleshooting

### Python version errors

| Symptom | Fix |
|---|---|
| `setup.ps1`: *Python 3.12 was not found* | Step 3; or pass the path: `.\scripts\setup.ps1 -PythonPath "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"` |
| `ERROR: Package 'forgeops' requires a different Python: 3.14.x not in '<3.13,>=3.12'` | The virtual environment was created with the wrong Python. Rename it (`Rename-Item .venv .venv-old`) and redo Step 8 with `py -3.12` |
| `python` runs 3.14 even though 3.12 is installed | Normal. Use `py -3.12` to create the venv; inside the activated venv `python` is 3.12 |

### Virtual environment issues

| Symptom | Fix |
|---|---|
| Prompt has no `(.venv)` | Activate it (Step 9) or call `.\.venv\Scripts\python.exe` directly |
| `Activate.ps1 cannot be loaded because running scripts is disabled` | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` (this window only) |
| VS Code shows import errors in the editor | *Python: Select Interpreter* → the `.venv` entry |
| `.venv` is broken (moved folder, deleted Python) | Rename it and recreate (Steps 8–10). `setup.ps1` never deletes it for you |

### Dependency installation errors

| Symptom | Fix |
|---|---|
| `Could not find a version that satisfies the requirement ...` | You are not on Python 3.12, or there is no internet/proxy access. Check `python --version`; behind a proxy set `$env:HTTPS_PROXY = "http://proxy:port"` |
| `Microsoft Visual C++ 14.0 or greater is required` | A package is being built from source: you are not on 64-bit Python 3.12 (all pinned packages ship Windows wheels for 3.12) |
| `pip check` reports conflicts | Another tool installed packages into the venv; re-run `python -m pip install -r requirements-dev.txt` |
| Very slow install | Normal on the first run (≈ 600 MB). Later runs reuse pip's cache |

### Database connection errors

| Symptom | Fix |
|---|---|
| `connection refused` / `could not connect` | Start the PostgreSQL service (`services.msc`); check `FORGEOPS_DB_HOST` and `FORGEOPS_DB_PORT` |
| `password authentication failed for user "forgeops_app"` | `.env` and the database disagree: re-run `.\scripts\create_database.ps1` (re-syncs the passwords) |
| `role "forgeops_owner" does not exist` / `database "forgeops" does not exist` | Step 5 not done |
| `permission denied for table ...` while migrating | Migrations must run as the owner role — use `python -m forgeops.cli migrate`, not another tool |
| `remaining connection slots are reserved` | Too many open connections: stop other tools using the database; `.\scripts\stop.ps1` then `start.ps1` |

### Port conflicts

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8000, 8501 | Select-Object LocalPort, OwningProcess, @{n='Program';e={(Get-Process -Id $_.OwningProcess).ProcessName}}
```

If another program uses the port, close it or change ForgeOps' ports in `.env`: `FORGEOPS_API_PORT=8010` **and**
`FORGEOPS_API_BASE_URL=http://127.0.0.1:8010`, or `FORGEOPS_UI_PORT=8510`. If the program is an old ForgeOps
process, `.\scripts\stop.ps1` stops it (only processes started by `start.ps1` are touched).

### Missing environment variables

`python -m forgeops.cli check-config` lists every problem as `PROBLEM: ...`. Run `python -m forgeops.cli init-env`
to add missing keys and generate missing secrets (existing values are kept). Compare with `.env.example` for the
meaning of each key. If you changed a database password in `.env`, re-run `.\scripts\create_database.ps1`.

### API failures

1. `Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/ready` → shows database status, schema revision and
   whether demo data is loaded.
2. `Get-Content logs\api.log -Tail 50` → the API log (secrets are masked automatically). Every error response
   carries a `request_id` that also appears in the log line.
3. `.\scripts\verify.ps1` → pinpoints which part fails.
The interface and API never show stack traces; the details are only in the log.

### Streamlit startup problems

| Symptom | Fix |
|---|---|
| Browser cannot connect to 8501 | UI not running: `.\scripts\start.ps1`, or Step 16; check `logs\ui.log` |
| Page shows *Cannot reach the ForgeOps API* | Start the API; check that `FORGEOPS_API_BASE_URL` matches the API port |
| You are sent back to the sign-in page | Your session expired (default 60 minutes, `FORGEOPS_JWT_EXPIRE_MINUTES`) or you signed out — sign in again |
| `logs\ui.log` shows `Address already in use` | Port 8501 is taken — see *Port conflicts* |

### MCP connection errors

| Symptom | Fix |
|---|---|
| `/mcp` shows *failed* | Run the server by hand to see the error: `.\.venv\Scripts\python.exe -m forgeops.resolveiq.mcp_server` (it waits silently for a client when healthy; press ``Ctrl+C``). Messages go to stderr |
| *No module named forgeops* | The command does not use the project's `.venv` Python — re-run `python -m forgeops.cli mcp-config` and use its output |
| Tools return database errors | PostgreSQL is not running, or `.env` is wrong (`python -m forgeops.cli db-check`) |
| *Pending approval* | Start `claude` in the project folder and approve the project-scoped server |
| Verify independently of any client | `python -m forgeops.cli verify --no-services` includes an MCP stdio check (12 tools + a tool call) |

### Windows permission problems

| Symptom | Fix |
|---|---|
| `Access is denied` creating files | Keep the project in a folder you own (for example `E:\ForgeOps` or `C:\Users\<you>\ForgeOps`), not under `C:\Program Files`. If *Controlled folder access* protects your Documents folder, move the project rather than changing the protection |
| Scripts blocked | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` (applies to the current window only) and `Unblock-File` for downloaded scripts you have reviewed |
| `winget install PostgreSQL` fails | It needs an Administrator PowerShell (right-click → *Run as administrator*) |
| Firewall prompt when starting the servers | ForgeOps listens on `127.0.0.1` only; you can allow it for *Private networks* or cancel — local access works either way |

Still stuck? Run `.\scripts\verify.ps1` and check the first `[FAIL]` line — each one names the cause and the fix.
