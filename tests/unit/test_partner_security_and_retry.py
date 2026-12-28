"""Webhook signatures, partner API keys and the retry/backoff policy."""

import random
import time
from datetime import UTC, datetime, timedelta

import pytest

from forgeops.common.errors import AuthenticationError
from forgeops.partnersync.credentials import (
    partner_api_key,
    sign_webhook,
    verify_partner_api_key,
    verify_webhook_signature,
    webhook_secret,
)
from forgeops.partnersync.retry import DLQ_RETRY_POLICY, RetryPolicy

pytestmark = pytest.mark.unit

BODY = b'{"event": "production.event", "data": []}'


def test_valid_signature_is_accepted():
    verify_webhook_signature("NDS", BODY, sign_webhook("NDS", BODY))


@pytest.mark.parametrize(
    ("header_factory", "code"),
    [
        (lambda: None, "signature_missing"),
        (lambda: "garbage", "signature_malformed"),
        (lambda: sign_webhook("NDS", BODY + b" "), "signature_invalid"),  # body tampered after signing
        (lambda: sign_webhook("KAG", BODY), "signature_invalid"),  # another partner's secret
        (lambda: sign_webhook("NDS", BODY, timestamp=int(time.time()) - 3600), "signature_expired"),  # replay
    ],
)
def test_invalid_signatures_are_rejected(header_factory, code):
    with pytest.raises(AuthenticationError) as excinfo:
        verify_webhook_signature("NDS", BODY, header_factory())
    assert excinfo.value.code == code


def test_secrets_are_per_partner_and_deterministic():
    assert webhook_secret("NDS") == webhook_secret("nds")
    assert webhook_secret("NDS") != webhook_secret("KAG")
    assert partner_api_key("KAG").startswith("fops_pk_")
    assert verify_partner_api_key("KAG", partner_api_key("KAG"))
    assert not verify_partner_api_key("KAG", partner_api_key("ACW"))
    assert not verify_partner_api_key("KAG", None)


def test_backoff_grows_exponentially_and_is_capped():
    policy = RetryPolicy(base_delay=1.0, max_delay=8.0, multiplier=2.0, jitter=0.0)
    assert [policy.delay_for(n) for n in range(1, 6)] == [1.0, 2.0, 4.0, 8.0, 8.0]


def test_jitter_stays_within_bounds():
    policy = RetryPolicy(base_delay=2.0, max_delay=30.0, jitter=0.2)
    rng = random.Random(7)
    delays = [policy.delay_for(1, rng=rng) for _ in range(200)]
    assert min(delays) >= 2.0 * 0.8 - 1e-9
    assert max(delays) <= 2.0 * 1.2 + 1e-9
    assert len(set(delays)) > 1


def test_retry_after_header_is_honoured():
    policy = RetryPolicy(base_delay=0.5, max_delay=30.0, jitter=0.0)
    assert policy.delay_for(1, retry_after=7) == 7


@pytest.mark.parametrize(("status", "retry"), [(429, True), (503, True), (504, True), (400, False), (401, False)])
def test_only_transient_statuses_are_retried(status, retry):
    assert RetryPolicy().should_retry_status(status) is retry


def test_dlq_retry_schedule_is_bounded():
    now = datetime(2026, 11, 3, tzinfo=UTC)
    first = DLQ_RETRY_POLICY.schedule(1, now) - now
    late = DLQ_RETRY_POLICY.schedule(20, now) - now
    assert timedelta(seconds=30) <= first <= timedelta(minutes=2)
    assert late <= timedelta(hours=1, minutes=15)
