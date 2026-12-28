---
title: Runbook - Dead-letter queue operations
category: PartnerSync
tags: dead-letter, dlq, reprocess, discard, retry, backoff, corrected payload
summary: Inspect, reprocess, correct or discard dead-lettered records safely and auditably.
---
# Runbook - Dead-letter queue (DLQ)

Every record that fails validation, reference checks, business rules or idempotency conflict lands in the DLQ with its raw payload, error code and attempt count. Page fetches that exhausted retries land as `FETCH_FAILURE`.

## Retry policy
- Transient failures (`FETCH_FAILURE`, processing errors) are **retryable**: retried on a backoff schedule (1, 2, 4 ... minutes, capped at 1 hour) by the scheduler, up to the maximum attempts.
- Validation failures are **not** retried automatically - the payload or the schema must change first.

## Operations (technical analysts)
- **Reprocess** - replays the stored payload through the full pipeline. Success marks the entry REPROCESSED; failure updates the error and attempt count (no duplicate entries).
- **Reprocess with corrected payload** - only for an approved correction; the original and corrected payload hashes are written to the audit trail.
- **Bulk reprocess** - by run, partner or error code (e.g. after approving a schema version).
- **Discard** - requires a reason (>= 5 characters); the entry is kept for audit, never deleted.

Reprocessing can never overwrite a valid record: identical records are ignored as duplicates and conflicting ones are rejected again as `DUPLICATE_CONFLICT`.
