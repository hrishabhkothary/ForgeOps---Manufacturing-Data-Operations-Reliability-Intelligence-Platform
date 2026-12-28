---
title: SOP - Performing data reconciliation
category: Reconciliation
tags: reconciliation, partner totals, serial manifest, shipment, completeness
summary: When and how to run each reconciliation type and how to read the results.
---
# SOP - Performing data reconciliation

| Type | Compares | Run when |
|---|---|---|
| PARTNER_VS_INTERNAL_PRODUCTION | partner-reported completed units vs ForgeOps PACKAGING=PASS, per facility / line / work order / local day | daily for ACW and SPA (partners that send summaries); on any "missing data" report |
| SERIAL_MANIFEST_VS_REGISTRY | serials in partner manifests vs the device registry | after manifests arrive; on duplicate-serial alerts |
| PRODUCTION_VS_SHIPMENT | units dispatched per batch vs units completed | daily; before month-end inventory |
| EXPECTED_VS_RECEIVED_EVENTS | 7 stage events per completed unit (or 7 x partner-reported units) vs events received | for partners without summaries; after outages |

## Steps
1. Data Reconciliation -> choose type, period, partner/facility -> **Run**.
2. Read the outcome counts: MATCHED, MISSING_INTERNAL (partner has it, ForgeOps does not), MISSING_PARTNER, MISMATCHED, DUPLICATE.
3. **Reconciliation % = matched keys / keys checked x 100.** Below 100 % always has an exception list - investigate every exception, do not accept a percentage.
4. Attach the run id to the ticket as evidence. Re-run after any fix to prove it worked.
