# Module 6 — Data Quality Engine

## 1. Purpose

Continuously detect the data problems that matter in partner manufacturing data, turn each into one tracked
*finding*, and raise incidents automatically where the business impact demands it.

## 2. Problem it solves

Validation at ingestion catches malformed records, but many problems only appear across records and systems:
serials claimed twice, events in the wrong order, partner totals that do not match, shipments larger than
production, firmware that should not be on a device. Without rules, these are found by customers.

## 3. How it works

1. Each rule is a SQL-backed **detector** returning violations: entity, affected count, affected record references,
   evidence and a *fingerprint key* (what makes this problem "the same problem" next time). Every detector is bounded
   by `<= now` so results are stable while data is being generated.
2. `run_data_quality()` evaluates the enabled rules (or a chosen subset) and, per violation:
   - new fingerprint → new finding `DQF-NNNNNN` (status OPEN) and, if the rule has *auto incident*, an incident
     (de-duplicated through the ticket recurrence key);
   - known fingerprint → updates last seen, occurrences, affected count and evidence. A RESOLVED finding re-opens
     **only if the affected count grew** (new occurrences after the fix), so historical evidence does not flap.
3. **Verification** (`POST /findings/{n}/verify`) re-runs the finding's rule and resolves the finding only if the
   violation is no longer reproduced; otherwise it reports that it is still present.
4. Runs (`DQR-NNNNNN`) record rules executed, new and re-opened findings, per-rule statistics and incidents created.

## 4. Internal components

`quality/rules.py` (13 detectors, `RULES`, `RULES_BY_CODE`), `quality/engine.py` (catalogue sync, evaluation, run,
findings lifecycle, verification, trends), `api/routers/quality.py`, `ui/views/data_quality.py`.

## 5. Input and output

Input: the production, partner and integration tables; rule parameters; analyst triage actions. Output: findings
(with evidence and affected references), runs, incidents, trend series, audit entries.

## 6. Database dependencies

`dq_rules`, `dq_runs`, `dq_findings` (unique `rule_id + fingerprint`), sequence `dq_finding_number_seq`; reads
`devices`, `production_events`, `production_batches`, `ingestion_records`, `dead_letter_events`,
`partner_production_reports`, `partner_serial_manifests`, `serial_allocations`, `shipment_lines`,
`firmware_releases`, `partner_integrations`.

## 7. API dependencies

`/api/v1/data-quality/rules` (GET, PATCH `{rule_code}`), `/runs` (POST, GET), `/findings` (GET), `/findings/{n}`
(GET, PATCH), `/findings/{n}/verify`, `/findings/{n}/incident`, `/trends`.

## 8. Interaction with other modules

Creates **Core** incidents (DQ-001, DQ-009) and links findings to tickets; uses **PartnerSync** reconciliation logic
for DQ-002; ResolveIQ's `run_data_quality_check` evaluates rules in **dry-run** mode (no findings written);
findings appear on the **Overview** dashboard; every run and change is **audited**.

## 9. Important business rules — the 13 rules

| Code | Rule | Entity | Severity | Auto incident | Detects |
|---|---|---|---|---|---|
| DQ-001 | Duplicate serial number | device | CRITICAL | yes | A serial submitted by a partner (event or manifest) already registered to a different batch |
| DQ-002 | Missing production records | batch | HIGH | – | Partner-reported completions exceed ForgeOps records, or expected stage events are missing |
| DQ-003 | Invalid production timestamps | event | MEDIUM | – | Event timestamps later than their receipt (clock ahead) or rejected as future/too old |
| DQ-004 | Missing partner identifiers | ingestion record | HIGH | – | Records rejected for a missing or mismatched partner identifier |
| DQ-005 | Unexpected production-event sequence | event | HIGH | – | A stage timestamped before an earlier stage of the same device, or a skipped stage (CRITICAL when the device was packaged) |
| DQ-006 | Invalid references | ingestion record | HIGH | – | Unknown or mismatched facilities, lines, work orders, batches or SKUs |
| DQ-007 | Negative or impossible quantities | batch | HIGH | – | Negative quantities, output beyond plan tolerance or line capacity |
| DQ-008 | Duplicate production events | event | MEDIUM | – | Same device, stage and timestamp under different event identifiers |
| DQ-009 | Shipment and production quantity mismatch | batch | HIGH | yes | Units dispatched differ from units completed |
| DQ-010 | Delayed data arrival | event | MEDIUM | – | Events later than the integration's latency SLA (per line and production day) |
| DQ-011 | Inconsistent records across systems | device | MEDIUM | – | Registry disagrees with event history, shipment links or work-order product |
| DQ-012 | Unapproved firmware version | device | HIGH | – | Revoked, pending or unknown firmware for the product |
| DQ-013 | Overlapping serial allocations | serial allocation | CRITICAL | – | Two active allocations for the same product overlap (root cause of duplicates) |

Finding lifecycle: OPEN → ACKNOWLEDGED / IN_PROGRESS → RESOLVED or FALSE_POSITIVE; RESOLVED and FALSE_POSITIVE can be
re-opened. Running rules needs `dq:run`; triage, rule settings and verification need `dq:manage`.

## 10. How to use it

**Data Quality** page: *Findings* (filters by rule, severity, status, partner; detail with evidence and affected
records; change status with a note — **Apply**; **Raise incident**; verify), *Trends* (findings over time),
*Rules & runs* (enable/disable, auto incident, parameters — **Save rule settings**; run history; run rules now).
From the command line: `python -m forgeops.cli dq-run` (optionally `--rule DQ-001`).

## 11. Example workflows

- *Duplicate serials* (S1): DQ-001 finding + automatic incident; DQ-013 shows the overlapping allocation that caused
  it; after relabelling and reprocessing, **verify** resolves the finding.
- *False positive*: a DQ-007 capacity warning during a planned overtime shift → FALSE_POSITIVE with a note; it is not
  re-opened unless new occurrences appear.

## 12. Relevant implementation files

`forgeops/quality/**`, `forgeops/api/routers/quality.py`, `forgeops/ui/views/data_quality.py`, models in
`forgeops/db/models/quality.py`. Tests: `tests/integration/test_partnersync_flows.py`
(`test_data_quality_run_does_not_duplicate_findings`, `test_finding_triage_lifecycle`), seed-level checks in the
integration fixture (all scenarios replay through the engine).
