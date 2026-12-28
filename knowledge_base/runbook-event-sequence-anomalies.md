---
title: Runbook - Production event sequence anomalies
category: Data Quality
tags: sequence, out of order, clock, ntp, station, timestamp, DQ-005, DQ-003
summary: Diagnose events recorded out of stage order - station clock drift, skipped stages and timezone mistakes.
---
# Runbook - Event sequence anomalies

The required stage order is KITTING -> SMT_PLACEMENT -> ASSEMBLY -> FIRMWARE_FLASH -> FUNCTIONAL_TEST -> FINAL_QA -> PACKAGING (SCRAP may follow any stage).

1. **SQL-09** lists pairs where a later stage is timestamped before an earlier one, with the station that recorded it.
2. If all violations come from **one station** with a **constant offset** (e.g. -120 min), the station clock is wrong (NTP). If several stations are involved, review the process flow.
3. **SQL-08** shows negative stage-to-stage durations on the line.
4. **DQ-003** flags timestamps *later than their receipt* (clock ahead).
5. Packaged devices with a missing stage are a **quality escape** (DQ-005 marks them CRITICAL) - escalate to quality engineering immediately.

Correcting timestamps is a **data correction**: raise a DATA_CORRECTION ticket, get approval, apply it through an audited process. ResolveIQ will never change timestamps.
