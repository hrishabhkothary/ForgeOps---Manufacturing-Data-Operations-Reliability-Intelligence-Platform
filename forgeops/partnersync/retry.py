"""Retry policy with exponential backoff and jitter.

delay(attempt) = min(max_delay, base_delay * multiplier ** (attempt - 1)) * (1 +/- jitter)

A server-supplied ``Retry-After`` value (seconds) takes precedence when larger.
Only transient failures are retried: timeouts, connection errors and HTTP
408/425/429/500/502/503/504. Client errors (400/401/403/404/422) are never retried -
repeating a bad request cannot succeed.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 0.5
    max_delay: float = 30.0
    multiplier: float = 2.0
    jitter: float = 0.2
    retry_on_status: frozenset[int] = field(default=RETRYABLE_STATUS)

    def should_retry_status(self, status_code: int | None) -> bool:
        return status_code is None or status_code in self.retry_on_status

    def delay_for(self, attempt: int, *, retry_after: float | None = None, rng: random.Random | None = None) -> float:
        """Delay to wait *after* failed attempt number ``attempt`` (1-based)."""
        if attempt < 1:
            raise ValueError("attempt is 1-based")
        raw = min(self.max_delay, self.base_delay * (self.multiplier ** (attempt - 1)))
        r = rng or random
        jittered = raw * (1 + r.uniform(-self.jitter, self.jitter)) if self.jitter else raw
        if retry_after is not None:
            jittered = max(jittered, min(retry_after, self.max_delay))
        return max(0.0, jittered)

    def schedule(self, attempts_so_far: int, now: datetime) -> datetime:
        """Next retry time for an asynchronous (dead-letter) retry, without jitter."""
        raw = min(self.max_delay, self.base_delay * (self.multiplier ** max(0, attempts_so_far - 1)))
        return now + timedelta(seconds=raw)


# Dead-letter retries are slower: 1 min, 2 min, 4 min ... capped at 1 hour.
DLQ_RETRY_POLICY = RetryPolicy(max_attempts=5, base_delay=60.0, max_delay=3600.0, jitter=0.0)
