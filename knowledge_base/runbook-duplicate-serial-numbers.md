---
title: Runbook - Identifying and resolving duplicate serial numbers
category: Data Quality
tags: serial, duplicate, allocation, overlap, relabel, DQ-001, DQ-013
summary: How ForgeOps detects serials claimed by two batches, how to find the root cause and how to correct it safely.
---
# Runbook - Duplicate serial numbers

## How ForgeOps protects the registry
`devices.serial_number` is unique. A partner event that carries a serial already registered to **another batch** is rejected with `SERIAL_ALREADY_REGISTERED` and quarantined - the existing registration is never overwritten. **DQ-001** groups these conflicts per batch pair; **DQ-013** detects overlapping serial allocations (the usual root cause).

## Investigation
1. Run **SQL-13** (serials claimed by more than one batch) - it stacks the registry, partner manifests and rejected ingestion records.
2. Run **SQL-14** (overlapping allocations) - range-type intersection shows exactly which serials overlap and who allocated the later block.
3. Trace one serial with **SQL-03** / the Device traceability tab to confirm which physical unit owns it (registration time, shipment).

## Resolution
1. **Stop new collisions:** revoke or trim the overlapping allocation (serial planning), and issue a corrected, non-overlapping block.
2. **Correct the units:** the partner re-labels the affected physical units; their events are resubmitted with the new serials by reprocessing the dead-letter entries **with a corrected payload** (the before/after hashes are audited).
3. **Validate:** SQL-13 returns no rows for the batch, the serial manifest reconciliation shows MATCHED, and DQ-001 is verified as resolved.

## Typical root cause
An allocation block was closed out using the manifest count instead of the registry, releasing a range that still contained used serials.
