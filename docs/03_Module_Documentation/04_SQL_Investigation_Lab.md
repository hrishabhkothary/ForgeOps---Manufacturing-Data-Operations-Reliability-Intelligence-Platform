# Module 4 — SQL Investigation Lab

## 1. Purpose

A library of documented, parameterised SQL investigations for manufacturing data problems, plus a guarded ad-hoc
SQL console — both executed on the read-only database role.

## 2. Problem it solves

Analysts repeatedly write the same diagnostic queries under time pressure, often directly on production databases
with broad permissions. The Lab turns proven queries into reusable, explained investigations, and makes exploratory
SQL safe by construction.

## 3. How it works

- The **catalog** (`sqllab/catalog.py`) describes 27 investigations: business question, SQL concepts, tables,
  parameters (types, defaults — literal, relative to the data reference date, or derived by SQL — choices, ranges),
  expected columns, interpretation, relevance, scenarios and whether ResolveIQ may run it. The SQL lives in
  `sqllab/queries/SQL-NN.sql` with bind parameters (`:facility_code`, `:start_date`, …).
- The **executor** resolves and type-checks parameters (date ranges capped at 120 days), opens a read-only session
  with a statement timeout, executes, caps the rows (`FORGEOPS_SQL_MAX_ROWS`), optionally runs
  `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` and summarises the plan, and logs the run (`SQLR-NNNNNN`).
- The **guard** validates ad-hoc SQL before execution (single statement; SELECT/WITH/EXPLAIN/VALUES/TABLE only; no
  data-modifying or administrative keywords; no dangerous functions such as `pg_sleep`, `pg_read_file`, `dblink`,
  `set_config`; no row locking). String literals and quoted identifiers are blanked before scanning so text inside
  quotes cannot trigger or hide anything. Ad-hoc SQL runs through the driver without bind-parameter parsing.
- The **database** is the last line of defence: forced read-only transaction, statement timeout, no grants on
  credential columns.

## 4. Internal components

`sqllab/catalog.py` (metadata), `sqllab/queries/*.sql` (27 files), `sqllab/guard.py`, `sqllab/executor.py`,
`api/routers/sqllab.py`, `ui/views/sql_lab.py`.

## 5. Input and output

Input: query id + parameters (+ optional EXPLAIN, ticket), or ad-hoc SQL. Output: columns, rows (JSON-safe),
row count, truncated flag, duration, run id, the executed SQL and parameters, plan and plan summary, notes.

## 6. Database dependencies

Reads any application table the read-only role can see; writes `sql_query_runs` (via the app role) and audit
entries. Indexes such as `ix_production_events_line_ts` are demonstrated by SQL-24/25/26.

## 7. API dependencies

`GET /api/v1/sqllab/queries`, `GET /queries/{id}`, `POST /queries/{id}/execute`, `POST /adhoc`, `GET /runs`,
`GET /runs/{uid}`.

## 8. Interaction with other modules

ResolveIQ's `list_sql_diagnostics` / `run_approved_sql_diagnostic` tools use the same catalog (50-row limit, source
RESOLVEIQ or MCP); runs can be attached to tickets as evidence and cited in RCAs; the reconciliation and DQ modules
use equivalent SQL internally.

## 9. Important business rules

| Rule | Detail |
|---|---|
| Who | Catalog: `sqllab:catalog` (admin, analyst, ops viewer); ad-hoc: `sqllab:adhoc` (admin, analyst) |
| Read-only | Read-only role + read-only transaction + guard |
| Limits | Statement timeout (`FORGEOPS_SQL_STATEMENT_TIMEOUT_MS`), row cap (`FORGEOPS_SQL_MAX_ROWS`), 20,000-character SQL limit, 120-day date ranges |
| Logging | Every execution logged, including rejected ad-hoc statements (status REJECTED) |
| AI access | Only catalog queries flagged `ai_approved`; never ad-hoc SQL |

## 10. How to use it

**SQL Investigation Lab** page: *Investigation catalog* (choose a query, read its business question and
interpretation, set parameters, **Execute** or **EXPLAIN ANALYZE**, optionally attach to a ticket; results as table
and, where defined, chart), *Ad-hoc SQL* (write a SELECT, **Run**), *Run history*.

## 11. Example workflows

- Missing data: SQL-02 → SQL-18 → SQL-06 → SQL-11 (where in the day did events stop?).
- Duplicate serials: SQL-13 → SQL-14 → SQL-03.
- Performance lesson: SQL-24 (function on an indexed column) vs SQL-25 (half-open range) with EXPLAIN ANALYZE —
  same answer, far fewer rows and buffers read.

The full catalogue with SQL and interpretation: [07 — SQL Investigation Handbook](../07_SQL_Investigation_Handbook.md).

## 12. Relevant implementation files

`forgeops/sqllab/**`, `forgeops/api/routers/sqllab.py`, `forgeops/ui/views/sql_lab.py`.
Tests: `tests/unit/test_sql_guard.py`, `tests/unit/test_business_rules.py` (catalog integrity),
`tests/integration/test_sqllab_kb_docs.py` (all 27 executed), UI test of the SQL Lab page.
