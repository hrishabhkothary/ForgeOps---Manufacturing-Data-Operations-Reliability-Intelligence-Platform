"""JWT access tokens (HS256) with issuer/audience checks and a jti for revocation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt

from forgeops.common.errors import AuthenticationError
from forgeops.common.timeutils import utcnow
from forgeops.config import get_settings

ISSUER = "forgeops"
AUDIENCE = "forgeops-api"


@dataclass(frozen=True)
class TokenClaims:
    user_id: int
    username: str
    role: str
    partner_id: int | None
    jti: str
    expires_at: datetime


def create_access_token(*, user_id: int, username: str, role: str, partner_id: int | None) -> tuple[str, TokenClaims]:
    settings = get_settings()
    now = utcnow()
    expires = now + timedelta(minutes=settings.jwt_expire_minutes)
    jti = uuid.uuid4().hex
    payload = {
        "sub": str(user_id),
        "usr": username,
        "rol": role,
        "pid": partner_id,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        "iss": ISSUER,
        "aud": AUDIENCE,
    }
    token = jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm)
    return token, TokenClaims(user_id, username, role, partner_id, jti, expires)


def decode_access_token(token: str) -> TokenClaims:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "sub", "jti", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Session expired - please sign in again", code="token_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Invalid authentication token", code="invalid_token") from exc
    from datetime import UTC

    return TokenClaims(
        user_id=int(payload["sub"]),
        username=str(payload.get("usr", "")),
        role=str(payload.get("rol", "")),
        partner_id=payload.get("pid"),
        jti=str(payload["jti"]),
        expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
    )
