---
title: Runbook - Handling missing production data
category: Data Quality
tags: missing, not synchronised, gap, replay, completeness, DQ-002, reconciliation
summary: Distinguish "not produced", "not delivered", "rejected" and "partially lost" production data and recover it.
---
# Runbook - Missing production data

When a partner says "our production is missing in ForgeOps", decide which of four situations applies:

| Situation | Evidence | Next step |
|---|---|---|
| **Rejected** by validation | Run with rejected records, DLQ entries, schema drift | Schema-change runbook, then reprocess |
| **Not delivered** | No run at all, integration STALE | Partner resends; check connector |
| **Partially lost** | Devices have early stages but no test/QA/pack events | Partner replays the window |
| **Not produced** | No events and partner confirms no production | Close as no fault found |

## Queries
- **SQL-02** - batches planned for the day with zero events.
- **SQL-16** - partner-reported vs ForgeOps-recorded completions (FULL OUTER JOIN reconciliation).
- **SQL-18** - expected vs received events per batch.
- **SQL-06** - latest stage of every device in the batch (which units are incomplete).
- **SQL-11** - hourly profile of the line: hours with early-stage events but no late-stage events locate the outage window.

## Partner replay
Ask the partner for a replay file covering the window (same layout as their normal export). Upload it (Partner Integrations -> Ingest data). Events already received are recognised as duplicates and ignored; only missing events are added. Then re-run reconciliation and verify DQ-002.
