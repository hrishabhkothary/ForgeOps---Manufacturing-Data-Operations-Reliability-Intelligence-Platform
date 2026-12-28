---
title: Runbook - Handling partner schema changes (schema drift)
category: PartnerSync
tags: schema, drift, renamed field, format change, dead-letter, reprocess, approval
summary: What to do when a partner changes its payload or file layout and ingestion rejects records.
---
# Runbook - Handling partner schema changes

## Symptoms
- An ingestion run is **FAILED** or **COMPLETED_WITH_ERRORS** with `SCHEMA_MISMATCH`, `MISSING_REQUIRED_FIELD`, `FORMAT_MISMATCH` or `TYPE_MISMATCH` errors.
- **Schema drift** observations appear (Partner Integrations -> Schema drift & registry), e.g. *POSSIBLE_RENAME 'serial' -> 'serial_number'*.
- The partner reports "our data is missing", while ForgeOps shows zero events for the affected batches (SQL-02).
- An incident may have been raised automatically when more than half of a run was rejected.

## Why nothing is lost
Rejected records are **quarantined in the dead-letter queue** with their raw payload. No invalid record reaches production tables. Once the change is understood and approved, the records are replayed through full validation.

## Procedure
1. **Quantify:** open the run (Ingestion runs tab) and the drift list. Run **SQL-20** with the run id to compare every payload field with the active schema.
2. **Confirm with the partner** that the new layout is intentional, permanent, and from which date/facility it applies. Do not approve a schema on a guess.
3. **Draft a schema version from the drift** (button *Draft schema*). ForgeOps applies the suggested renames and infers changed date formats (e.g. `%d/%m/%Y %H:%M:%S` with a companion `tz_offset` field). Review the field list.
4. **Administrator approval:** the new version becomes ACTIVE; the previous version becomes **DEPRECATED but still accepted**, so facilities that have not migrated keep working.
5. **Bulk reprocess** the dead-letter entries of the run (Dead-letter queue tab, filter by run). Each record is validated again; duplicates are ignored; valid existing records are never overwritten.
6. **Validate:** re-run *PARTNER_VS_INTERNAL_PRODUCTION* reconciliation for the facility and day and **verify** the DQ-002 findings.
7. Resolve the incident; record a preventive action (change-notification SLA, schema version header in files).

## Do not
- Edit production tables manually.
- Reprocess before the schema is approved - records will simply fail again (attempts are counted).
- Delete dead-letter entries; discard only with a documented reason.
