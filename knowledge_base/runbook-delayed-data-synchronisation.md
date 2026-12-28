---
title: Runbook - Delayed data synchronisation
category: PartnerSync
tags: delay, late, lag, backlog, stream, sla, DQ-010
summary: Measure arrival delay, confirm events were delayed rather than lost, and set preventive alerts.
---
# Runbook - Delayed data synchronisation

**Arrival delay** = `received_at - event_timestamp`. Each integration has a latency SLA (stream 30 min, webhooks 15 min, REST pull 30 min, daily files 27 h).

1. Run **SQL-12** for the partner: p50 / p95 / max delay per event hour. A block of hours with multi-hour p95 followed by normal values is a stalled-then-drained backlog.
2. Check the integration traffic for a **gap in deliveries** during the same window.
3. Confirm completeness with **SQL-18** (expected vs received events) - if nothing is missing, the data was delayed, not lost.
4. DQ-010 flags line-days with at least 10 events above the SLA; resolve it with the explanation once confirmed.
5. Preventive actions: partner monitors connector health and certificate expiry; ForgeOps alerts when p95 delay exceeds the SLA.

Note: events whose timestamps come from a station clock that is *behind* can also look "late" - check SQL-09 before blaming the connector.
