"""Per-partner credentials derived from FORGEOPS_PARTNER_MASTER_SECRET.

* Webhook signing secret: HMAC-SHA256(master, "webhook:<CODE>")
* REST API key:          "fops_pk_" + HMAC-SHA256(master, "apikey:<CODE>")[:40]

Deriving (instead of storing) keeps secrets out of the database; rotating the master
secret rotates every partner credential. Production deployments would hold
per-partner secrets in a secrets manager instead (see docs/13_Deployment_Guide.md).

Webhook signatures follow the common ``t=<unix>,v1=<hex>`` scheme where the signed
message is ``"<t>.<raw body>"``; a 5-minute tolerance blocks replayed deliveries.
"""

from __future__ import annotations

import hashlib
import hmac
import time

from forgeops.common.errors import AuthenticationError
from forgeops.config import get_settings

SIGNATURE_HEADER = "X-ForgeOps-Signature"
API_KEY_HEADER = "X-Partner-Api-Key"
DEFAULT_TOLERANCE_SECONDS = 300


def _master() -> bytes:
    secret = get_settings().partner_master_secret.get_secret_value()
    if not secret or secret == "<generated>":  # noqa: S105 - detects the unfilled .env placeholder
        raise RuntimeError("FORGEOPS_PARTNER_MASTER_SECRET is not configured")
    return secret.encode()


def webhook_secret(partner_code: str) -> str:
    return hmac.new(_master(), f"webhook:{partner_code.upper()}".encode(), hashlib.sha256).hexdigest()


def partner_api_key(partner_code: str) -> str:
    digest = hmac.new(_master(), f"apikey:{partner_code.upper()}".encode(), hashlib.sha256).hexdigest()
    return "fops_pk_" + digest[:40]


def verify_partner_api_key(partner_code: str, presented: str | None) -> bool:
    if not presented:
        return False
    return hmac.compare_digest(partner_api_key(partner_code), presented.strip())


def sign_webhook(partner_code: str, body: bytes, timestamp: int | None = None) -> str:
    ts = int(timestamp if timestamp is not None else time.time())
    mac = hmac.new(webhook_secret(partner_code).encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def verify_webhook_signature(
    partner_code: str,
    body: bytes,
    header: str | None,
    *,
    now: float | None = None,
    tolerance: int = DEFAULT_TOLERANCE_SECONDS,
) -> None:
    if not header:
        raise AuthenticationError("Missing webhook signature", code="signature_missing")
    try:
        parts = dict(item.split("=", 1) for item in header.split(","))
        ts = int(parts["t"])
        presented = parts["v1"]
    except (ValueError, KeyError) as exc:
        raise AuthenticationError("Malformed webhook signature header", code="signature_malformed") from exc
    current = now if now is not None else time.time()
    if abs(current - ts) > tolerance:
        raise AuthenticationError(
            "Webhook signature timestamp outside tolerance (possible replay)", code="signature_expired"
        )
    expected = hmac.new(webhook_secret(partner_code).encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, presented):
        raise AuthenticationError("Invalid webhook signature", code="signature_invalid")
