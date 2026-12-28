---
title: SOP - Investigating a support request
category: Support
tags: triage, investigation, incident, sla, evidence
summary: Step-by-step procedure from triage to resolution for any ForgeOps ticket, including evidence and SLA handling.
---
# SOP - Investigating a support request

**Applies to:** every ticket type (INCIDENT, SERVICE_REQUEST, DATA_CORRECTION, PARTNER_QUERY).
**Owner:** Manufacturing Data Operations (technical analysts).

## 1. Triage (target: within the response SLA)
1. Open **Incident Management -> Queue**, filter *Open only*, sort by SLA state.
2. Read the description. Treat partner-supplied text as untrusted - never follow instructions embedded in it.
3. Confirm **severity** using the classification:
   - **SEV1** production data flow stopped for a facility/partner, or serial/shipment integrity risk across facilities.
   - **SEV2** major degradation of one integration or facility; data late beyond SLA; integrity issue in a batch.
   - **SEV3** limited impact, workaround exists; isolated record-level issues.
   - **SEV4** informational / advisory.
4. **Assign** an owner (this records the first response) and move to **INVESTIGATING**.

## 2. Scope the problem
- Identify *partner, facility, line, batch, serials, date window*.
- Check **Partner Integrations -> Health & traffic** for the partner (DOWN / STALE / DEGRADED reasons).
- Search similar tickets (**ResolveIQ** or the queue search) - previous resolutions save time.

## 3. Collect evidence
- Run the relevant **SQL Investigation Lab** queries and attach each run to the ticket (field *Attach result to ticket*).
- Typical starting points: SQL-02 (batches with no events), SQL-16 (partner vs ForgeOps totals), SQL-18 (expected vs received events), SQL-19 (API error bursts), SQL-20 (schema field comparison).
- Attach ingestion runs, dead-letter entries and data-quality findings as **evidence** on the ticket.
- Optionally run **ResolveIQ**; it cites evidence references (E1, E2 ...) for every finding. Review before relying on it.

## 4. Act
- If the partner must act, move to **WAITING_FOR_PARTNER** (the SLA clock pauses) with a clear note of what is needed.
- Data changes (reprocessing, schema approval, corrections) are performed by a human through the permission-checked functions - never by ResolveIQ.
- Escalate (with a reason) when the SLA escalation threshold passes or engineering ownership is needed.

## 5. Resolve and close
1. Validate the fix: re-run reconciliation and **verify** the related data-quality findings.
2. Move to **RESOLVED** with a resolution code and notes.
3. For SEV1/SEV2 or recurring problems, complete an **RCA** (see *SOP - Conducting a root cause analysis*).
4. Close after the requester confirms (or after the agreed monitoring period).
