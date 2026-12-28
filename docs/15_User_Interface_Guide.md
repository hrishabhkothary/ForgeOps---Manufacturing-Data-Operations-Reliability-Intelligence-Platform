# 15 — User Interface Guide (screen by screen)

This guide walks through every screen of the ForgeOps web interface (http://127.0.0.1:8501) with the exact labels
you will see. The interface is a pure client of the API: everything you do here is checked by the API against your
role and recorded in the audit log.

## 1. Pages and who sees them

The sidebar shows only the pages your role may use (built from your permissions at sign-in). The first page after
signing in is **Overview**.

| Sidebar section | Page | Address | Needs | Admin | Analyst | Ops viewer | Partner viewer |
|---|---|---|---|:-:|:-:|:-:|:-:|
| Operations | Overview | `/overview` | `dashboard:read` | ✔ | ✔ | ✔ | ✔ |
| Operations | Manufacturing Operations | `/manufacturing` | `manufacturing:read` | ✔ | ✔ | ✔ | ✔ |
| Operations | Production Data Explorer | `/explorer` | `manufacturing:read` | ✔ | ✔ | ✔ | ✔ |
| PartnerSync | Partner Integrations | `/integrations` | `partnersync:read` | ✔ | ✔ | ✔ | ✔ |
| PartnerSync | Data Reconciliation | `/reconciliation` | `reconciliation:read` | ✔ | ✔ | ✔ | ✔ |
| Support | Incident Management | `/incidents` | `incidents:read` | ✔ | ✔ | ✔ | ✔ |
| Support | Root Cause Analysis | `/rca` | `rca:read` | ✔ | ✔ | ✔ | – |
| Support | Data Quality | `/data-quality` | `dq:read` | ✔ | ✔ | ✔ | ✔ |
| Investigation | SQL Investigation Lab | `/sql-lab` | `sqllab:catalog` | ✔ | ✔ | ✔ | – |
| Investigation | ResolveIQ AI Copilot | `/resolveiq` | `resolveiq:use` | ✔ | ✔ | – | – |
| Investigation | Knowledge Base | `/knowledge` | `kb:read` | ✔ | ✔ | ✔ | ✔ |
| Administration | Audit Logs | `/audit` | `audit:read` | ✔ | – | – | – |
| Administration | System Settings | `/settings` | everyone | ✔ | ✔ | ✔ | ✔ |

Partner viewers see only their own partner's data on every page they can open. Buttons that would change data are
hidden or disabled when your role lacks the permission, and the API refuses the action anyway.

**Sidebar:** your full name, role and (for partner viewers) partner; **Sign out**; the reminder *"Synthetic
demonstration data. All organisations are fictional."*

## 2. Sign in

Fields **Username** and **Password**, button **Sign in**. Outside production an expander **Demo accounts
(development only)** lists the demo users; the caption shows which API the interface talks to. Wrong credentials
show one generic message; five failures lock the account for 15 minutes. Sessions last 60 minutes, after which you
are returned to this page.

## 3. Operations

### Overview (title: *Operations Overview*)
- **Filter row:** period, partner, facility (partner viewers are fixed to their partner).
- **KPI tiles (two rows):** *Production events, Completed units, First-pass yield, Facilities, Active partners,
  Shipment reconciliation* and *Open incidents, Resolution SLA compliance, Mean time to resolution, First response
  time, Open data-quality findings, Open dead-letter entries*. Hover a tile for its definition and source.
- **Sections:** *Partner integration health* (status with icon, label and reasons per integration), *Completed units
  per day by facility*, *Completed units by partner*, *Open data-quality findings*, *Tickets by status (period)*,
  *Recurring incidents*.
- **Metric definitions and data sources** (expander): the exact definition and source table of every number.
- Every chart has a table view with CSV download; each facility and partner keeps the same colour everywhere.

### Manufacturing Operations
*Completed units by facility*, *First-pass yield by line*, *Line performance*, *Shipment reconciliation (dispatched
vs completed per batch)* with metrics **Shipped batches / Balanced / Over-shipped / Under-shipped**, and
*Drill-down: facility -> batches -> batch detail*: choose a **Facility**, select a batch row; the batch detail shows
**Planned, Completed, Scrapped, Partner reported, Events received / expected, Missing events**, the devices and a
warning when no events were received.

### Production Data Explorer
Tabs:
- **Device traceability** — enter a **Serial number**: device, ordered event timeline (a warning appears when the
  stages are out of order), installed components, upstream lot genealogy, shipment.
- **Production events** — filters **Facility, Stage, Batch, Period, Max rows** (newest first).
- **Batches**, **Work orders**, **Shipments** — filtered lists (**Facility**, **Status**).
- **Component lot impact** — enter a **Component lot number**: recursive genealogy of every lot built from it and
  every device containing any of them; metrics **Devices containing the lot** and **Already shipped**.

## 4. PartnerSync

### Partner Integrations
Tabs:
- **Health & traffic** — per integration: status and reasons, metrics **Requests, Error rate, p95 latency, Retries,
  Open DLQ, p95 data delay**; **Traffic for integration** chart (volume, errors, latency over time) and status codes.
- **Ingestion runs** — filter **Status**; open a run: **Received, Accepted, Duplicate (ignored), Rejected -> DLQ**,
  error summary, records with **Show raw payload of record index**. Runs named `ING-H…` are aggregated historical
  loads without per-record lineage.
- **Dead-letter queue** — filters **Status, Partner, Category, Run**; *Summary by partner and error*. For bulk
  replay tick **I confirm the fix (e.g. an approved schema version) is in place** and click **Bulk reprocess**. For
  one entry: the payload (**Payload (edit only to submit an approved correction)**), **Note (recorded in the audit
  trail)**, **Reprocess**; or **Discard reason** + **Discard**. Nothing in the DLQ has been written to production
  tables.
- **Schema drift & registry** — drift observations; **Run with drift** + **Draft schema** (applies suggested renames
  and inferred formats); for each proposed version (administrators): **Approval / rejection note**, **Approve
  (previous version stays accepted as DEPRECATED)**, **Reject**; otherwise *Awaiting administrator approval*.
- **Ingest data** (needs `partnersync:ingest`) — **Partner**, **Record type**, **File** → **Ingest file**; **Poll
  Kestrel REST API now (KAG)**; **Devices per message batch** + **Stream Sundara events (SPA) and process the
  queue**; **Send a signed Nordhavn webhook (NDS)**; **Run scheduled batch job (drop folder + due retries)**;
  expander *Failure injection for the simulated Kestrel API* with **Failure rate (HTTP 5xx)**, **Timeout rate**,
  **Every Nth request returns 429 (0 = off)**, **Hard outage (always 503)**, **Apply simulator settings**. A tip
  points to the S2 replay file in `data\demo\`.

### Data Reconciliation
Form: **Reconciliation** type, **Period**, **Partner**, **Facility** → **Run reconciliation** (viewers can only read
results). Result: metrics **Checked, Matched, Missing, Duplicate, Mismatched, Reconciliation** (percentage) and the
exception list. *Recent reconciliation runs* lists earlier runs (**Show recent runs instead** returns to the list).

## 5. Support

### Incident Management
Tabs:
- **Queue** — filters **Status, Severity, Partner, Facility, Owner, Created, Search, Priority, Open only**; select a
  row to open the ticket: header facts, SLA badges, description, incident details, history (partner viewers see
  only partner-visible entries), evidence, linked RCA. Actions (expanders):
  - **Change status** — **Move to** (only valid next states), **Note**; when moving to RESOLVED also
    **Resolution code** and **Resolution notes (required)** → **Apply**.
  - **Assign** — **Owner** → **Assign**.
  - **Add investigation note** — **Note**, **Internal (hidden from partner users)** → **Add note**.
  - **Attach evidence / reference** — **Type**, **Reference (id, path or URL)**, **Title** → **Attach**.
  - **Escalate** — **Reason (required)** → **Escalate** (levels 1–3).
- **Create ticket** — **Title, Description, Type, Category, Severity, Partner, Facility, Owner, Impact summary
  (incidents)** → **Create ticket** (partner viewers create partner queries for their own partner).
- **SLA & performance** — last 30 days: **Created, Resolved, MTTR, First response, Resolution SLA met, Response SLA
  met**.

### Root Cause Analysis
Choose the **Incident**. An expander lists the items that block approval. The ten sections: **1. Incident
summary**, **2. Business and operational impact**, **3. Initial observations** (text); **4. Investigation timeline
(UTC)** (editable table: at, description, source), **5. Evidence collected** (ref, description, link), **6. SQL
queries executed** (label, query id, run id, purpose, result summary, SQL), **7. Findings** (statement, verification
CONFIRMED / SUSPECTED / NEEDS_VERIFICATION, evidence refs); **8. Root cause** with **Root cause status** and
**Category**; **9. Resolution**; **10. Preventive actions** (action, owner, due date, status) → **Save draft**. The
form is editable only while the RCA is a draft and your role has `rca:write`. Workflow buttons: **Submit for review**, **Approve RCA** (administrators; never the RCA's
author), **Return to draft**, **Re-open for revision**. **Report preview (Markdown)** and **Download RCA report
(.md)**.

### Data Quality
Tabs:
- **Findings** — filters **Status, Severity, Rule, Partner**; **Run all checks now**; select a finding: rule,
  entity, detection and last-seen times, occurrences, evidence, affected records; **Change status** + **Note
  (required to resolve or mark false positive)** → **Apply**; **Verify fix (re-run rule)**; **Raise incident**.
- **Trends** — findings over time.
- **Rules & runs** — rule catalogue and run history; *Configure a rule (administrators)*: **Rule, Enabled,
  Auto-create incident, Parameters (JSON)** → **Save rule settings**.

## 6. Investigation

### SQL Investigation Lab
Tabs:
- **Investigation catalog** — filters **Category, Demo scenario, Concept contains**; choose the **Investigation**;
  read the business question, concepts and interpretation; set the parameters; optionally **Attach result to ticket
  (optional, e.g. FOPS-INC-001050)**; **Execute** or **EXPLAIN ANALYZE** (plan metrics **Execution time, Planning
  time, Rows removed by filter, Buffer blocks touched, Sequential scans**, *Raw JSON plan*). Results as a table
  (CSV) and, where defined, a chart.
- **Ad-hoc SQL** (analysts and administrators) — **SQL**, **Attach to ticket (optional)** → **Run**.
- **Run history** — every run, **Only my runs** toggle.

### ResolveIQ AI Copilot
A banner always states the engine: *Offline demonstration engine — no language model is used* or *Live provider:
Anthropic, model …*. Tabs:
- **Investigate** — **Sample questions** (or write your own in **What should ResolveIQ investigate?**), **Link ticket
  (optional)**, **Engine** (auto / offline / live when configured) → **Investigate**. The report shows the mode label
  (OFFLINE / LIVE / OFFLINE_FALLBACK), warnings and prompt-injection flags, summary, understanding, findings with
  confidence and evidence references, hypotheses, root-cause assessment, recommendations (those that change data are
  marked as needing human approval), the evidence list (*Tool call arguments and raw results*), the stakeholder
  update (*Copy and adapt*) and *RCA draft (preview)*. **Human actions:** **Ticket**, tick **I reviewed the draft and
  want to save it as an RCA DRAFT** → **Save RCA draft to ticket**; **Attach investigation to ticket as evidence**.
- **History** — earlier investigations; select one to reopen its report.

### Knowledge Base
**Search** (full text), **Category**, the matching **Articles**; the selected runbook is shown with its tags and
source file. Administrators can **Reload from files** after editing `knowledge_base\*.md`.

## 7. Administration

### Audit Logs (administrators)
Filters **Actor, Action prefix, Outcome, Source, Entity id, Period**; the entries (time, actor, role, source,
action, entity, outcome, request id, details); *Summary by action*. Entries with source CLI/SYSTEM dated before the
seed time were produced by the demo seeder.

### System Settings
- **My profile** (everyone) — name, user name, e-mail, role, role description, permissions.
- **AI provider** — the ResolveIQ status (no secrets) and how to change it in `.env`.
- Administrators also see **System** (versions, PostgreSQL, schema revision, seed, data volumes, masked
  configuration, configuration problems), **SLA policies** (**Response (min), Resolution (min), Escalate after
  (min)** → **Save**), **Users** (create: **Username (lower case), Full name, E-mail, Role, Partner (partner
  viewers), Initial password** → **Create**; update: **User, Active, Unlock account, New password** → **Update**) and
  **Roles** (the permission matrix).

## 8. Tips

- Every table can be downloaded as CSV; most lists support row selection to open details.
- Error messages come from the API in plain language with a request id — quote it when reporting a problem (it is
  also in `logs\api.log`).
- If a page says *Cannot reach the ForgeOps API*, start the backend (`.\scripts\start.ps1`).
- Nothing in the interface deletes data. The only destructive operation is the separate, confirmed database reset
  script.
