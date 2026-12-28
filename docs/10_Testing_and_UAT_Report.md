# 10 — Testing and UAT Report

Everything in this report was **actually executed**. Results are quoted from the runs; nothing is estimated.

## 1. Test run summary

| Item | Value |
|---|---|
| Date | 2026-12-28 |
| Environment | Windows 11 Home (10.0.26300), Python 3.12.10, PostgreSQL 19.0, pytest 9.2.0, pytest-cov 7.1.0 |
| Command | `python -m pytest --cov=forgeops --cov-report=term -q -rA` |
| Result | **322 passed, 0 failed, 0 skipped** in 244.9 s (with coverage; 143.5 s without) |
| Line coverage | **88 %** (12,500 statements, 1,550 not executed) |
| Lint | `ruff check forgeops tests` — all checks passed; `ruff format --check` — 145 files formatted |

| Category | Tests | What they exercise |
|---|---|---|
| Unit | 204 | Pure logic, no database: SLA rules, SQL guard, schema registry and drift, webhook signatures and API keys, retry/backoff, health and reconciliation classification, ticket transitions, RCA approval rules, parsers, SQL catalog integrity, ResolveIQ safety (injection, envelopes, evidence validation, entity extraction, intent), passwords, tokens, masking (also in log records), `.env` initialisation, Postman example bodies, the documentation PDF (every document placed, tables parsed, links resolved, table column widths, complete layout) |
| Integration | 110 | Real PostgreSQL test database: schema vs migrations, role privileges, audit immutability, seeding idempotency, authentication, lockout, revocation, RBAC and partner scoping, audit of denials, error envelopes, ticket lifecycle, escalation, RCA workflow and separation of duties, uploads/idempotency, drift and schema proposals, partner push, signed webhooks, REST outage with dead-lettering and recovery, DLQ rules, reconciliation (4 types), data-quality runs and triage, integration health, all 27 SQL investigations, EXPLAIN, ad-hoc guard and database permissions, knowledge-base search, generated documentation freshness, ResolveIQ offline investigations, prompt injection, live-provider tool loop (fake client), provider fallback, MCP in memory and over stdio, CLI safety rails, drop-folder scheduler, simulated traffic, installation verifier |
| End-to-end | 8 | The complete partner-data incident journey through the API (1 test, 9 stages); Streamlit pages rendered for 4 roles against a live API, sign-in page, ResolveIQ page investigation, SQL Lab execution (7 tests) |

Tests per file (from the run):

| File | Tests |
|---|---|
| `tests/unit/test_business_rules.py` | 59 |
| `tests/unit/test_postman_examples.py` | 30 |
| `tests/unit/test_sql_guard.py` | 27 |
| `tests/unit/test_resolveiq_safety.py` | 21 |
| `tests/unit/test_sla_rules.py` | 17 |
| `tests/unit/test_security_primitives.py` | 17 |
| `tests/unit/test_partner_security_and_retry.py` | 16 |
| `tests/unit/test_schema_registry.py` | 8 |
| `tests/unit/test_pdf_documentation.py` | 6 |
| `tests/unit/test_env_file.py` | 3 |
| `tests/integration/test_sqllab_kb_docs.py` | 35 |
| `tests/integration/test_auth_rbac_audit.py` | 22 |
| `tests/integration/test_partnersync_flows.py` | 17 |
| `tests/integration/test_database_integrity.py` | 11 |
| `tests/integration/test_incident_rca_workflow.py` | 9 |
| `tests/integration/test_resolveiq_mcp.py` | 9 |
| `tests/integration/test_operations_tooling.py` | 7 |
| `tests/e2e/test_streamlit_ui.py` | 7 |
| `tests/e2e/test_partner_data_incident_journey.py` | 1 |

## 2. Testing architecture

- **Isolation and safety:** `tests/conftest.py` switches every connection to `FORGEOPS_DB_TEST_NAME` before any
  application module connects, and refuses to run if it equals the main database. It forces the offline ResolveIQ
  engine and removes `ANTHROPIC_API_KEY` from the environment, so no test can call a paid API.
- **Data:** once per session the test database is reset (Alembic downgrade to base + upgrade, which also exercises
  every downgrade) and seeded with the *small* profile, seed 42, anchor date 2026-11-30 — all seven scenarios replay
  through the real services, so the seed itself is a broad integration test.
- **Order:** a collection hook runs unit → integration → end-to-end regardless of how pytest is invoked, because the
  end-to-end journey resolves scenario S3 that some integration tests read in its seeded state.
- **API tests** use FastAPI's `TestClient` with real tokens for the demo users. **UI tests** start Uvicorn in a
  background thread on a free port and render each Streamlit page with `streamlit.testing.v1.AppTest`.
- **AI tests:** the live provider is tested with a fake Anthropic client that returns a scripted `tool_use` then a
  final JSON report; the assertions check the request parameters (model, adaptive thinking, JSON-schema output,
  fallbacks, no sampling parameters), the untrusted-data envelope around tool results, and the evidence rules
  applied to the model's report. **No real API call was made during development.**
- **MCP tests** use the SDK's in-memory client (`Client(mcp)`), and one test starts the server as a stdio subprocess
  exactly as Claude Code does.
- **Generated docs:** a test regenerates the seven references in `docs/reference/` (database schema, API endpoints,
  SQL catalog, CLI and scripts, configuration, dependencies, project structure) and the Postman collection in
  memory, and fails if the committed files differ.
- **Documentation PDF:** `tests/unit/test_pdf_documentation.py` checks that every Markdown document of the project
  has a place in the book, that every Markdown table is parsed as a table, that every link between documents (224
  links, 123 of them to a section) lands on a document and heading inside the book, that identifier columns in
  tables are never split inside a word and one long identifier cannot squeeze the narrow columns, and lays out
  the complete book once (marked `slow`).

Commands (times from the last runs on the development laptop, which was running on battery):

```powershell
python -m pytest                     # everything: 322 tests, 144 s
python -m pytest tests\unit          # no database needed: 204 tests, 14 s (most of it the PDF layout test)
python -m pytest -m "not slow"       # skip the Streamlit, MCP-subprocess and PDF layout tests: 313 tests, 47 s
python -m pytest --cov=forgeops      # with coverage: 245 s
```

## 3. Coverage notes

Areas below the 88 % average, and why:

| Module | Coverage | Reason / how it was verified instead |
|---|---|---|
| `forgeops/cli.py` | 57 % | Thin command wrappers; the scripts that call them were run manually (section 4) |
| `forgeops/ops.py` | 69 % | Running-service checks need the started servers; executed through `verify.ps1` (15/15 OK) |
| `forgeops/partnersync/scheduler.py` | 56 % | The scanning function is tested; the background loop is not |
| `forgeops/resolveiq/providers/anthropic_provider.py` | 58 % | Error-mapping branches for real API failures (rate limit, timeout, authentication) are not exercised without a real API; the fallback path is tested |
| UI views | 48–97 % | Every page renders for every role, two interactions are exercised; not every button branch is clicked |

## 4. Manual verification (executed during development)

| Check | How | Result |
|---|---|---|
| Database bootstrap | `.\scripts\create_database.ps1` (run by the project owner with the postgres password) | Roles and databases created |
| Setup | `.\scripts\setup.ps1` in a fresh PowerShell process | All 8 steps `[OK]`: Python 3.12.10 found, PostgreSQL service running, venv reused, dependencies + `pip check`, `.env` complete, 3 roles connect, main and test databases migrated, folders + knowledge base |
| Reset + reseed | `.\scripts\reset_database.ps1 -Confirm "RESET forgeops" -Reseed` | Schema recreated, default profile loaded in ~50 s |
| Seeding idempotency | `.\scripts\seed_demo_data.ps1` on a seeded database | "Demo data is already loaded … nothing was added" |
| Start | `.\scripts\start.ps1 -NoBrowser` | API and UI healthy; returned after 18 s; second run reported "already running" |
| Verify | `.\scripts\verify.ps1` with the servers running | **15 checks: 15 OK, 0 warnings, 0 failures** (incl. essential endpoints, role restrictions, Streamlit health, MCP stdio with 12 tools) |
| Stop | `.\scripts\stop.ps1` | Both process trees stopped; ports 8000 and 8501 free; no ForgeOps processes left |
| MCP registration text | `python -m forgeops.cli mcp-config` | Correct `claude mcp add` command and `.mcp.json` for this checkout |
| `init-env` without dependencies | `py -3.12 -m forgeops.cli init-env` (plain Python) | Works; pydantic not loaded |
| Documentation PDF | `python -m forgeops.cli docs pdf`, then about 40 pages rendered to images and reviewed: cover, about, document map, contents, part dividers, all 9 figures, wide tables, code blocks, every appendix | Builds in about 40 s; layout defects found in the review (overlapping labels, headings left alone at a page end, a table printed as text, split identifiers) fixed and re-checked |

Not verified: a visual review of the UI in a real browser (the UI was verified headlessly with AppTest); registering
the MCP server inside a real Claude Code session (the stdio protocol was verified with the official SDK client);
live calls to the Anthropic API; the Docker files; any cloud deployment.

## 5. UAT test cases

UAT cases were executed as scripted acceptance tests (API and Streamlit AppTest) or manual script runs; the
*Evidence* column names the exact test or run.

| ID | Scenario | Expected result | Actual result | Status | Evidence |
|---|---|---|---|---|---|
| UAT-01 | Install and set up on Windows | Setup completes without errors; no files deleted | As expected | Pass | Manual: setup.ps1 (section 4) |
| UAT-02 | Load demo data twice | First load succeeds; second adds nothing | As expected | Pass | Manual + `test_seeding_twice_adds_nothing` |
| UAT-03 | Start, verify, stop | Servers healthy; 15/15 checks; clean stop | As expected | Pass | Manual (section 4) |
| UAT-04 | Sign in per role and see only permitted pages | Navigation matches the role matrix; pages render | All pages render for admin, analyst, ops.viewer, partner.acw | Pass | `test_every_permitted_page_renders_without_errors` (4 roles) |
| UAT-05 | Wrong password five times | Account locked, admin unlock works | As expected | Pass | `test_repeated_failures_lock_the_account_until_an_admin_unlocks_it` |
| UAT-06 | Partner sees only own data | Only ACW tickets/partners/DLQ; other tickets 404 | As expected | Pass | `test_partner_viewer_only_sees_its_own_partner` |
| UAT-07 | Viewer cannot change anything | All write actions 403 with required permission | As expected | Pass | `test_role_restrictions` (12 cases) |
| UAT-08 | Full ticket lifecycle with SLA pause | States, history, evidence, SLA PAUSED while waiting | As expected | Pass | `test_full_incident_lifecycle` |
| UAT-09 | Escalate to level 3, then once more | Levels 1–3 accepted; 4th refused | As expected (after fix D-01) | Pass | `test_escalation_is_capped_at_level_three` |
| UAT-10 | RCA review and approval | Analyst cannot approve; admin approves; approved RCA immutable; Markdown report | As expected | Pass | `test_rca_review_and_approval_with_separation_of_duties` |
| UAT-11 | Author approves own RCA | Refused (separation of duties) | As expected (after fix D-07) | Pass | `test_rca_author_cannot_approve_their_own_rca` |
| UAT-12 | Upload valid partner CSV twice | First accepted; second DUPLICATE, 0 accepted | As expected | Pass | `test_csv_upload_is_validated_ingested_and_idempotent` |
| UAT-13 | Upload CSV with renamed column | 0 accepted, all in DLQ, drift reported; proposal can be drafted and rejected; next proposal gets a new version | As expected (after fix D-03) | Pass | `test_renamed_column_is_quarantined_and_reported_as_drift` |
| UAT-14 | Forged / replayed webhook | 401 forged; replay accepted 0 | As expected | Pass | `test_signed_webhooks_are_verified_and_deduplicated` |
| UAT-15 | Partner API outage | Retries, page dead-lettered, recovered by reprocess | As expected | Pass | `test_rest_poll_outage_dead_letters_pages_and_recovers` |
| UAT-16 | DLQ correction and discard | Unchanged replay fails; corrected payload succeeds and is audited; discard needs a reason | As expected | Pass | `test_dead_letter_reprocess_correction_and_discard_rules` |
| UAT-17 | Run all four reconciliations | Percentages 0–100; exceptions listed; S6 over-shipment found | As expected | Pass | `test_reconciliation_runs` (4), `test_shipment_reconciliation_finds_the_over_shipment` |
| UAT-18 | Run data-quality rules twice | No duplicate findings; triage and verification work | As expected | Pass | `test_data_quality_run_does_not_duplicate_findings`, `test_finding_triage_lifecycle` |
| UAT-19 | Run every SQL investigation | 27/27 return results on the read-only role | 27/27 | Pass | `test_every_catalog_investigation_executes_on_the_read_only_role` |
| UAT-20 | Ad-hoc SQL safety | DML rejected and logged; credentials unreadable; results capped | As expected | Pass | `test_ad_hoc_*`, `test_database_permissions_back_up_the_guard` |
| UAT-21 | ResolveIQ headline investigation | Evidence-cited CONFIRMED findings incl. rejected run and renamed fields; no ticket changed | As expected (after fix D-02) | Pass | `test_headline_investigation_is_evidence_based_and_read_only` |
| UAT-22 | Prompt injection in partner ticket | Flags and warning; nothing changed | As expected | Pass | `test_prompt_injection_in_a_partner_ticket_is_flagged_and_ignored` |
| UAT-23 | Save AI RCA draft | Refused without confirmation; saved as RESOLVEIQ_DRAFT with confirmation | As expected | Pass | `test_rca_draft_is_saved_only_after_human_confirmation` |
| UAT-24 | Live provider unavailable | Report labelled OFFLINE_FALLBACK with reason | As expected | Pass | `test_live_provider_failure_falls_back_to_the_offline_engine` |
| UAT-25 | MCP server | 12 read-only tools; calls audited with source MCP; invalid input rejected; starts over stdio | As expected | Pass | `test_mcp_*` (3), `test_mcp_server_starts_over_stdio` |
| UAT-26 | End-to-end S3 journey | Partner query → fix → reconciliation 100 % → RCA approved → closed; audit complete | As expected | Pass | `test_missing_partner_data_journey` |
| UAT-27 | UI interactions | ResolveIQ page investigation and SQL Lab execution work in the UI | As expected | Pass | `test_resolveiq_page_runs_an_investigation`, `test_sql_lab_page_executes_a_catalog_investigation` |
| UAT-28 | Audit immutability | UPDATE/DELETE/TRUNCATE refused for app and owner roles | As expected | Pass | `test_audit_trail_is_append_only_for_every_role`, `test_owner_cannot_truncate_the_audit_trail` |
| UAT-29 | Build the complete documentation PDF | Every document included; contents, bookmarks and links work; diagrams drawn; nothing overflows the page | As expected (after fixes D-16 to D-19) | Pass | `test_pdf_documentation.py` (6), manual: `python -m forgeops.cli docs pdf` and a visual review of the rendered pages (section 4) |

## 6. Defect register

Defects found during development and testing. All are fixed; each fix is covered by a test where one applies.

| ID | Severity | Found by | Defect | Fix | Verified by |
|---|---|---|---|---|---|
| D-01 | Major | Integration test | Re-escalating an ESCALATED ticket (levels 2–3) was rejected by the state machine | Re-escalation allowed while ESCALATED (no duplicate status-change entry) | `test_escalation_is_capped_at_level_three` |
| D-02 | Major | Integration test | ResolveIQ's integration-log window followed the wall clock, so investigations of data older than a few days missed the rejected run | Window anchored on the investigated date (`end_date`, also exposed over MCP) | `test_headline_investigation_…` (regression assertion), MCP test |
| D-03 | Major | Full-suite run | Drafting a schema version after a rejected proposal failed with a version-number collision | Next version computed above every registered version | `test_renamed_column_…` |
| D-04 | Major | Documentation review | The RCA author could approve their own RCA (no separation of duties) | `rca_reports.author_user_id` (migration 0002) + approval check | `test_rca_author_cannot_approve_their_own_rca` |
| D-05 | Minor | Data review | Seeded S5/S6 narratives used fixed numbers that could disagree with the generated data (e.g. "42 %" vs measured rate; "2 scrapped" vs 3) | Narratives computed from the data | Re-seed + manual check |
| D-06 | Minor | Manual run | `start.ps1` did not return when its output was piped (background processes inherited the console handles) | Launch through `cmd.exe` via ShellExecute (no handle inheritance) | Manual: returned in 18 s |
| D-07 | Minor | Generated reference | New verification check called a wrong path (`/api/v1/quality` instead of `/api/v1/data-quality`) | Path corrected | `verify.ps1` 15/15 |
| D-08 | Minor | Unit test | Postman example for partner push had an empty `records` list (rejected by the API) | Realistic example record | `test_postman_examples.py` |
| D-09 | Minor | Setup guide review | `init-env` needed third-party packages, so `.env` could not be created before installation | Stdlib-only paths module; no logging setup for `init-env` | Manual: plain Python run |
| D-10 | Minor | Generator output | API reference missed routes of included routers (lazy `_IncludedRouter` in FastAPI 0.169) | Routes enumerated with `iter_route_contexts` | Docs freshness test |
| D-11 | Major | UI test (earlier) | Overview page crashed with a duplicate widget key | Unique chart key | UI page tests |
| D-12 | Major | Smoke test (earlier) | Nullable query parameters raised `AmbiguousParameter` in psycopg 3 (knowledge search, monitoring, dashboard) | Explicit `CAST(:x AS type)` | Integration tests |
| D-13 | Major | Seeding (earlier) | Decimal values could not be written to JSONB | JSON serializer on the engine | Seeding |
| D-14 | Major | Seeding (earlier) | Late-binding closures ingested the wrong scenario file | Values bound at definition | Seeding + DQ findings |
| D-15 | Minor | Seeding (earlier) | Records missing only the partner identifier were classified as schema mismatch, so DQ-004 never fired | Validate against the active version when no unexpected fields exist | DLQ test (MISSING_PARTNER_IDENTIFIER) |
| D-16 | Minor | Documentation review (PDF) | Docs 02 and 04 stated 14 API router modules; the code has 13 (plus the partner-simulator endpoint) | Docs and figure corrected | Counted from `create_app()` |
| D-17 | Minor | Documentation review (PDF) | The pipeline diagram listed *stage order* as an ingestion business rule; the pipeline checks timestamps, quantities and the firmware version, and stage order is data-quality rule DQ-005 | Docs 02 and 08 corrected | `partnersync/apply.py` (`business_rule_errors`) |
| D-18 | Minor | Documentation review (PDF) | Doc 00 described the schema version as auto-drafted; it is drafted from a drift event on request (`POST /partnersync/schemas/from-drift`) and approved by an administrator | Wording corrected | Code review |
| D-19 | Minor | Generated reference | The API reference gave the number of operations as the number of paths (101 operations are on 91 paths) and showed empty-string defaults as an empty code span; reStructuredText double-backtick literals from docstrings leaked into the project structure reference | Distinct paths counted; `""` (empty); Markdown code | Docs freshness test |
| D-20 | Minor | Documentation review | `.env.example` lacked three settings the application reads (`FORGEOPS_DB_POOL_SIZE`, `FORGEOPS_DB_MAX_OVERFLOW`, `FORGEOPS_JWT_ALGORITHM`) and most keys had no explanation | Every key documented; the three settings added with their defaults | `test_env_file.py`, `check-config` |
| D-21 | Minor | Full-suite run (captured output) | The log handler kept the `sys.stderr` object from start-up; under pytest (which swaps and closes its capture streams per test) later records failed with "I/O operation on closed file" — 139 such messages in passing tests' output, and those log lines were lost | `CurrentStderrHandler` looks up `sys.stderr` for every record (no change in a normal process) | `test_log_handler_masks_secrets_and_follows_the_current_stderr`; next full run without logging errors |

Open defects: none known.

## 7. Known limitations

- **Simulated partners:** partner systems (Kestrel API, Nordhavn webhooks, Sundara stream, Altamira files) are
  simulated; no real partner connectivity was tested.
- **Live AI:** the Anthropic integration was verified with a fake client only; real API behaviour (latency, refusals,
  rate limits, cost) was not observed. Error-mapping branches are untested.
- **UI:** verified headlessly (AppTest); no visual/browser review, accessibility audit or cross-browser test.
- **Scale:** tested at demo volume (≈ 42,000 events default, ≈ 3,000 in tests). No load or concurrency testing.
- **Security:** no penetration test; no rate limiting beyond login lockout; local authentication only.
- **Docker / cloud:** files provided, not executed; no cloud deployment.
- **Historical baseline runs** (bulk-loaded history) have no per-record lineage; scenario and live runs do.
- **Integration health decays to STALE** without traffic — expected behaviour; `start.ps1` generates one round.

## 8. Performance observations (not benchmarks)

- Dashboard overview: ≈ 0.7 s per request on the default dataset during development (measured in a smoke run).
- Seeding the default profile: ≈ 50 s; small profile ≈ 10 s.
- Full test suite (322 tests): 144 s without coverage, 245 s with coverage, measured on battery power with other
  applications open; the earlier 315-test run took 74.6 s. The new PDF layout test takes 12–27 s of that. Timings
  vary strongly with the machine's load: with unchanged UI code, the four Streamlit page-rendering tests took 126 s
  in one run and 57 s in another. `-m "not slow"` runs 313 tests in 47 s.
- Building the documentation PDF (`docs pdf`, about 220 pages, final multi-pass layout): about 40 s.
- SQL-24 vs SQL-25 (EXPLAIN ANALYZE, one run): rows removed by filter 2,408 vs 0; buffers 426 vs 56.

## 9. Release validation process

Follow [SOP — Validating a release](../knowledge_base/sop-validating-a-release.md): run the full test suite and
lint, migrate and test on the test database, execute the UAT cases affected by the change, back up the database,
deploy (`stop` → update → `pip install -r requirements-dev.txt` → `migrate` → `start`), run `verify.ps1`, and
record the results. A release is accepted only when the suite passes and `verify.ps1` reports no failures.
