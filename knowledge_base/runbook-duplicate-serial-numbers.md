---
title: Runbook - Identifying and resolving duplicate records (serial numbers and events)
category: Data Quality
tags: serial, duplicate, allocation, overlap, relabel, duplicate events, idempotency, DQ-001, DQ-008, DQ-013
summary: How ForgeOps detects duplicate serials and duplicate production events, how to find the root cause and how to correct them safely.
---
# Runbook - Duplicate records

Two kinds of duplicates matter: the **same serial number** used for two physical units (an integrity problem) and
the **same production event** received more than once (a counting problem).

## How ForgeOps protects the data
- `devices.serial_number` is unique. A partner event that carries a serial already registered to **another batch** is rejected with `SERIAL_ALREADY_REGISTERED` and quarantined - the existing registration is never overwritten. **DQ-001** groups these conflicts per batch pair; **DQ-013** detects overlapping serial allocations (the usual root cause).
- Events are idempotent by `event_uid`: an identical re-delivery is ignored; the same id with different content is rejected as `EVENT_UID_CONFLICT`. Whole files and webhook bodies are recognised by content hash (`DUPLICATE` run).
- **DQ-008** catches what idempotency cannot: the same device, stage and timestamp received under **different** event ids (for example after a stream reconnect replays a window with regenerated ids).

## Duplicate serial numbers
### Investigation
1. Run **SQL-13** (serials claimed by more than one batch) - it stacks the registry, partner manifests and rejected ingestion records.
2. Run **SQL-14** (overlapping allocations) - range-type intersection shows exactly which serials overlap and who allocated the later block.
3. Trace one serial with **SQL-03** / the Device traceability tab to confirm which physical unit owns it (registration time, shipment).

### Resolution
1. **Stop new collisions:** revoke or trim the overlapping allocation (serial planning), and issue a corrected, non-overlapping block.
2. **Correct the units:** the partner re-labels the affected physical units; their events are resubmitted with the new serials by reprocessing the dead-letter entries **with a corrected payload** (the before/after hashes are audited).
3. **Validate:** SQL-13 returns no rows for the batch, the serial manifest reconciliation shows MATCHED, and DQ-001 is verified as resolved.

### Typical root cause
An allocation block was closed out using the manifest count instead of the registry, releasing a range that still contained used serials.

## Duplicate production events
### Investigation
1. Open the **DQ-008** finding (Data Quality page) - it lists the device/stage/timestamp groups with more than one event.
2. Run **SQL-15** (duplicate production events) - `ROW_NUMBER()` over the natural key (device, stage, timestamp) shows every copy, its event id, channel and ingestion run.
3. Run **SQL-18** for the batch - the `duplicate_events` column shows how much the counts are inflated; the EXPECTED_VS_RECEIVED reconciliation marks the batch DUPLICATE.
4. Check the integration (Partner Integrations > Ingestion runs) around the first duplicate: a reconnect, a replayed file or a partner retry without stable ids.

### Resolution
1. Ask the partner to keep event ids stable across retries and replays (the root cause in almost every case).
2. Raise a DATA_CORRECTION ticket for the surplus copies; corrections are applied by an approved, audited process - never by editing tables by hand, and never by ResolveIQ.
3. Validate: SQL-15 returns no rows for the window and DQ-008 is verified as resolved.
