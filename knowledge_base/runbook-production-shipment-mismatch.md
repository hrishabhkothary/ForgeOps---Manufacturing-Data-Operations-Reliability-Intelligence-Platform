---
title: Runbook - Production and shipment quantity mismatch
category: Reconciliation
tags: shipment, asn, over-shipment, dispatch, scrap, DQ-009
summary: Investigate shipments that declare more or fewer units than a batch completed.
---
# Runbook - Production vs shipment mismatch

DQ-009 compares units dispatched per batch (advance shipping notices) with units completed in production. Over-shipment is CRITICAL: the receiving distribution centre expects units that do not exist.

1. Run **SQL-17**: shipped vs completed vs scrapped vs planned per batch, plus the number of devices actually linked to the shipment.
2. **shipped = planned while completed = planned - scrap** almost always means the ASN was generated from the work-order plan instead of the packed quantity.
3. Check the scrap events for the batch (SQL-06 / batch detail) to explain the difference.
4. Ask the partner for a corrected ASN; inform the distribution centre to hold the difference.
5. Validate with the PRODUCTION_VS_SHIPMENT reconciliation once the corrected ASN is received.

Preventive action: the partner derives ASN quantities from closed packing scans; ForgeOps can block ASNs where shipped > completed.
