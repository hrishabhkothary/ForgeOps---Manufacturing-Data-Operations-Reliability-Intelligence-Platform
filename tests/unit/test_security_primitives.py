"""Password hashing and policy, JWT handling and secret masking."""

from datetime import timedelta

import jwt
import pytest

from forgeops.common.errors import AuthenticationError
from forgeops.common.masking import MASK, mask_data, mask_email, mask_text
from forgeops.common.timeutils import frozen_time, utcnow
from forgeops.config import get_settings
from forgeops.security.passwords import hash_password, password_policy_problems, verify_password
from forgeops.security.tokens import AUDIENCE, ISSUER, create_access_token, decode_access_token

pytestmark = pytest.mark.unit


def test_password_hash_roundtrip_uses_argon2id():
    hashed = hash_password("Correct-Horse-42")
    assert hashed.startswith("$argon2id$")
    assert "Correct-Horse-42" not in hashed
    assert verify_password(hashed, "Correct-Horse-42")
    assert not verify_password(hashed, "correct-horse-42")
    assert not verify_password(None, "anything")


@pytest.mark.parametrize(
    ("password", "ok"),
    [("Short-1a", False), ("alllowercaseletters", False), ("NoDigitsButLong!", True), ("Valid-Passw0rd", True)],
)
def test_password_policy(password, ok):
    assert (password_policy_problems(password) == []) is ok


def test_token_roundtrip_carries_identity_and_unique_jti():
    token, claims = create_access_token(user_id=7, username="analyst", role="TECHNICAL_ANALYST", partner_id=None)
    decoded = decode_access_token(token)
    assert (decoded.user_id, decoded.username, decoded.role) == (7, "analyst", "TECHNICAL_ANALYST")
    assert decoded.jti == claims.jti
    other, _ = create_access_token(user_id=7, username="analyst", role="TECHNICAL_ANALYST", partner_id=None)
    assert decode_access_token(other).jti != decoded.jti


def test_expired_token_is_rejected():
    with frozen_time(utcnow() - timedelta(days=2)):
        token, _ = create_access_token(user_id=1, username="admin", role="ADMIN", partner_id=None)
    with pytest.raises(AuthenticationError) as excinfo:
        decode_access_token(token)
    assert excinfo.value.code == "token_expired"


@pytest.mark.parametrize("claim_override", [{"aud": "someone-else"}, {"iss": "attacker"}])
def test_wrong_audience_or_issuer_is_rejected(claim_override):
    secret = get_settings().jwt_secret.get_secret_value()
    now = int(utcnow().timestamp())
    payload = {"sub": "1", "jti": "x", "iat": now, "exp": now + 600, "iss": ISSUER, "aud": AUDIENCE}
    token = jwt.encode({**payload, **claim_override}, secret, algorithm="HS256")
    with pytest.raises(AuthenticationError):
        decode_access_token(token)


def test_token_signed_with_another_key_is_rejected():
    now = int(utcnow().timestamp())
    payload = {"sub": "1", "jti": "x", "iat": now, "exp": now + 600, "iss": ISSUER, "aud": AUDIENCE}
    forged = jwt.encode(payload, "not-the-server-secret-but-long-enough-0123456789", algorithm="HS256")
    with pytest.raises(AuthenticationError):
        decode_access_token(forged)


@pytest.mark.parametrize(
    "text",
    [
        "connecting with password=hunter2!",
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz.123",
        "key sk-ant-api03-ABCDEFGHIJKLMNOP",
        "postgresql+psycopg://forgeops_app:s3cr3t@localhost:5432/forgeops",
    ],
)
def test_secrets_are_masked_in_text(text):
    masked = mask_text(text)
    assert MASK in masked
    for secret in ("hunter2", "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOP", "s3cr3t"):
        assert secret not in masked


def test_sensitive_keys_are_masked_recursively():
    data = {"user": "analyst", "password": "x", "nested": [{"api_key": "k", "note": "token=abc123"}]}
    masked = mask_data(data)
    assert masked["user"] == "analyst"
    assert masked["password"] == MASK
    assert masked["nested"][0]["api_key"] == MASK
    assert masked["nested"][0]["note"] == f"token={MASK}"


def test_email_masking():
    assert mask_email("lucia.romero@altamira.example") == "l***@altamira.example"
    assert mask_email(None) is None


def test_log_handler_masks_secrets_and_follows_the_current_stderr(monkeypatch):
    """Records go to whatever sys.stderr is now - also after the previous stream was closed (as test runners do)."""
    import io
    import logging
    import sys

    from forgeops.logging_config import CurrentStderrHandler, SensitiveDataFilter

    handler = CurrentStderrHandler()
    handler.addFilter(SensitiveDataFilter())
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("forgeops.tests.stderr")
    logger.propagate = False
    logger.addHandler(handler)
    try:
        first, second = io.StringIO(), io.StringIO()
        monkeypatch.setattr(sys, "stderr", first)
        logger.warning("first record")
        assert "first record" in first.getvalue()
        first.close()
        monkeypatch.setattr(sys, "stderr", second)
        logger.warning("connecting with password=hunter2!")
    finally:
        logger.removeHandler(handler)
    assert MASK in second.getvalue()
    assert "hunter2" not in second.getvalue()
