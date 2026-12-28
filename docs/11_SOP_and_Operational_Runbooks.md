# 11 — SOP and Operational Runbooks

The SOPs and runbooks live in [`knowledge_base/`](../knowledge_base) as Markdown files. They are loaded into the
application (`python -m forgeops.cli kb-load`, also done by setup and seeding), searchable on the **Knowledge Base**
page, and used by ResolveIQ's `search_runbooks` tool — so the same procedures guide people and the copilot.

## Required SOPs

| SOP | Document | Summary |
|---|---|---|
| Investigating a support request | [sop-investigating-a-support-request.md](../knowledge_base/sop-investigating-a-support-request.md) | Triage (severity definitions SEV1–SEV4), scope, evidence (SQL runs, runs, DLQ, findings, ResolveIQ), act (WAITING_FOR_PARTNER pauses the SLA), resolve and close |
| Investigating partner integration failures | [runbook-partner-integration-failures.md](../knowledge_base/runbook-partner-integration-failures.md) | Health states, REST pull (retries, dead-lettered pages, cursor), webhooks (signature failures), stream stalls, missing files |
| Identifying duplicate records | [runbook-duplicate-serial-numbers.md](../knowledge_base/runbook-duplicate-serial-numbers.md) | Duplicate serials (DQ-001/DQ-013, SQL-13/14/03, relabel + corrected reprocess) and duplicate events (DQ-008, SQL-15/18, stable ids) |
| Handling missing production data | [runbook-missing-production-data.md](../knowledge_base/runbook-missing-production-data.md) | Rejected vs not delivered vs partially lost vs not produced; SQL-02/16/18/06/11; partner replay |
| Performing reconciliation | [sop-performing-reconciliation.md](../knowledge_base/sop-performing-reconciliation.md) | The four reconciliation types, when to run them, how to read MATCHED / MISSING / MISMATCHED / DUPLICATE |
| Conducting RCA | [sop-conducting-a-root-cause-analysis.md](../knowledge_base/sop-conducting-a-root-cause-analysis.md) | The ten sections, evidence rules, CONFIRMED vs SUSPECTED vs UNRESOLVED, review and approval (separation of duties) |
| Validating a release | [sop-validating-a-release.md](../knowledge_base/sop-validating-a-release.md) | Tests and lint, migrations on the test database, UAT, backup, deploy, verify, post-deployment checks |
| Escalating unresolved issues | [sop-escalating-unresolved-issues.md](../knowledge_base/sop-escalating-unresolved-issues.md) | When (SLA thresholds, other teams, partner silence), how (levels 1–3 with reasons), communication cadence |

## Additional runbooks

| Runbook | Use when |
|---|---|
| [runbook-partner-schema-changes.md](../knowledge_base/runbook-partner-schema-changes.md) | A partner changed its payload or file layout (schema drift, rejected runs) |
| [runbook-delayed-data-synchronisation.md](../knowledge_base/runbook-delayed-data-synchronisation.md) | Data arrives late (stream stalls, backlogs, DQ-010) |
| [runbook-production-shipment-mismatch.md](../knowledge_base/runbook-production-shipment-mismatch.md) | A shipping notice disagrees with production (DQ-009) |
| [runbook-event-sequence-anomalies.md](../knowledge_base/runbook-event-sequence-anomalies.md) | Stages recorded out of order (clock drift, skipped stages, DQ-005/DQ-003) |
| [runbook-dead-letter-queue-operations.md](../knowledge_base/runbook-dead-letter-queue-operations.md) | Reprocessing, corrected payloads, discarding, retry policy |

## How the SOPs fit together

```mermaid
flowchart LR
    T["Ticket arrives<br/>(manual, partner, monitor, DQ)"] --> S1["SOP: Investigating<br/>a support request"]
    S1 --> R["Problem-specific runbook<br/>(missing data, schema change,<br/>duplicates, delay, shipment,<br/>sequence, integration failure,<br/>dead-letter queue)"]
    R --> REC["SOP: Performing<br/>reconciliation (validate)"]
    S1 -->|"SLA threshold / other team"| ESC["SOP: Escalating"]
    REC --> RCA["SOP: Conducting RCA<br/>(SEV1/SEV2, recurring)"]
    RCA --> CL["Resolve and close"]
    REL["SOP: Validating a release"] -.->|"before every change<br/>to ForgeOps itself"| S1
```

## Writing a new runbook

Create `knowledge_base/<slug>.md` with this front matter, then run `python -m forgeops.cli kb-load` (or
**Reload from files** on the Knowledge Base page as an administrator):

```markdown
---
title: Runbook - <what it is for>
category: PartnerSync | Data Quality | Reconciliation | Support | Platform
tags: comma, separated, keywords, rule codes
summary: One sentence that appears in search results.
---
# Runbook - ...
```

Keep runbooks actionable: symptoms, the exact queries or pages to use, the decision points, what *not* to do, and how
to validate the fix. Never put credentials or personal data in runbooks — they are shown to every role with
`kb:read`, including partner viewers.
