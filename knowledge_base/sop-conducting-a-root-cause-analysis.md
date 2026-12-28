---
title: SOP - Conducting a root cause analysis
category: Support
tags: rca, root cause, five whys, evidence, preventive action, approval
summary: The ten-section RCA template, evidence rules and the review/approval workflow.
---
# SOP - Conducting a root cause analysis (RCA)

Required for SEV1 and SEV2 incidents and for any incident fingerprint that recurs.

## Sections
1. Incident summary - what happened, when, where, who noticed.
2. Business and operational impact - units, records, facilities, downstream effects.
3. Initial observations - the first facts, before interpretation.
4. Investigation timeline (UTC).
5. Evidence collected - references to runs, findings, logs, SQL runs.
6. SQL queries executed - catalog id or SQL, purpose, result.
7. Findings - each marked **CONFIRMED**, **SUSPECTED** or **NEEDS VERIFICATION**, with evidence references.
8. Root cause - and its status: **CONFIRMED** (proven by evidence), **SUSPECTED** (supported, not proven) or **UNRESOLVED** (working hypothesis).
9. Resolution.
10. Preventive actions - owner, due date, status.

## Rules
- A confirmed finding must cite evidence; a confirmed root cause needs at least one confirmed finding.
- A suspected/unresolved root cause needs an open follow-up action.
- Ask "why" until you reach a cause you can act on (process, configuration, partner change) rather than a symptom.

## Workflow
DRAFT -> IN_REVIEW (analyst submits) -> APPROVED (administrator; separation of duties). Approved RCAs are immutable; re-open to revise. ResolveIQ may draft an RCA, but a human saves it, edits it and submits it.
