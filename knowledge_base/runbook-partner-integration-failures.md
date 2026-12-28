---
title: Runbook - Investigating partner integration failures
category: PartnerSync
tags: integration, api, 503, retries, backoff, webhook, signature, stale, down
summary: Diagnose DOWN, DEGRADED or STALE integrations - API error bursts, webhook signature failures and silent partners.
---
# Runbook - Investigating partner integration failures

## Health states
| State | Meaning |
|---|---|
| DOWN | >= 50 % of requests failed in the last hour |
| STALE | no successful exchange for max(3 x expected frequency, 60 min) |
| DEGRADED | error rate >= 10 %, p95 latency > 2 s, data later than SLA, open schema drift or new dead-letter entries |
| HEALTHY | within all thresholds |

## REST pull (Kestrel / KAG)
1. Open the integration's traffic chart and run **SQL-19** for the burst window.
2. 5xx with high latency and no client errors = partner-side problem. 401 = credential problem (check the partner API key).
3. The connector retries transient errors (408/425/429/500/502/503/504, timeouts) with **exponential backoff and jitter**, honouring `Retry-After`. Pages that exhaust retries are dead-lettered as `FETCH_FAILURE` and the **cursor is not advanced**, so no events are skipped.
4. After recovery, the next successful poll returns the missed window; replay any remaining `FETCH_FAILURE` entries (they are retryable and also retried on schedule).

## Webhooks (Nordhavn / NDS)
- `401 Invalid webhook signature` for every delivery usually means the partner rotated a secret on only some senders.
- `signature_expired` means the partner's clock or a replayed delivery (5-minute tolerance).
- Duplicate deliveries (same body) are acknowledged and ignored (idempotent).

## Event stream (Sundara / SPA)
- STALE with no deliveries during shift hours = connector stalled. Ask the partner to check the connector; events usually arrive later with delay (see *Delayed data synchronisation*).
- Unprocessed queue > 0 = run **Process queue** (or wait for the processor).

## Files (Altamira / ACW)
- Missing daily file: check the drop folder and partner job. Late file: compare `started_at` with the 27 h SLA.

Record the window, impact and partner confirmation on the ticket; link the API-burst evidence.
