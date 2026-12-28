"""Login / logout / token validation and user administration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit, record_audit_now
from forgeops.common.errors import AuthenticationError, ConflictError, NotFoundError, ValidationFailedError
from forgeops.common.timeutils import utcnow
from forgeops.config import get_settings
from forgeops.db.enums import AuditOutcome, AuditSource, Role
from forgeops.db.models import RevokedToken, User
from forgeops.security.passwords import hash_password, needs_rehash, password_policy_problems, verify_password
from forgeops.security.rbac import Principal
from forgeops.security.tokens import TokenClaims, create_access_token, decode_access_token

GENERIC_LOGIN_ERROR = "Invalid username or password"


@dataclass
class LoginResult:
    access_token: str
    claims: TokenClaims
    user: User


def principal_for_user(user: User, source: AuditSource = AuditSource.API, jti: str | None = None) -> Principal:
    return Principal(
        user_id=user.id,
        username=user.username,
        full_name=user.full_name,
        role=Role(user.role),
        partner_id=user.partner_id,
        source=source,
        token_jti=jti,
    )


def login(session: Session, username: str, password: str, *, client_ip: str | None = None) -> LoginResult:
    settings = get_settings()
    now = utcnow()
    user = session.scalar(select(User).where(User.username == username.strip().lower()))
    if user is None or user.is_service_account or not user.is_active:
        # Same message for unknown/disabled accounts: no username enumeration.
        verify_password(None, password)
        record_audit_now(
            actor=None,
            action="auth.login",
            outcome=AuditOutcome.FAILURE,
            entity_type="user",
            entity_id=username[:64],
            details={"reason": "unknown_or_disabled_account"},
            client_ip=client_ip,
        )
        raise AuthenticationError(GENERIC_LOGIN_ERROR)
    if user.locked_until and user.locked_until > now:
        record_audit_now(
            actor=principal_for_user(user),
            action="auth.login",
            outcome=AuditOutcome.DENIED,
            entity_type="user",
            entity_id=user.id,
            details={"reason": "account_locked"},
            client_ip=client_ip,
        )
        raise AuthenticationError(
            "Account temporarily locked after repeated failed sign-ins. Try again later.", code="account_locked"
        )
    if not verify_password(user.password_hash, password):
        user.failed_login_count += 1
        reason = "bad_password"
        if user.failed_login_count >= settings.max_failed_logins:
            user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
            user.failed_login_count = 0
            reason = "bad_password_account_locked"
        session.commit()
        record_audit_now(
            actor=principal_for_user(user),
            action="auth.login",
            outcome=AuditOutcome.FAILURE,
            entity_type="user",
            entity_id=user.id,
            details={"reason": reason},
            client_ip=client_ip,
        )
        raise AuthenticationError(GENERIC_LOGIN_ERROR)

    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    token, claims = create_access_token(
        user_id=user.id, username=user.username, role=user.role.value, partner_id=user.partner_id
    )
    record_audit(
        session,
        actor=principal_for_user(user, jti=claims.jti),
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
        client_ip=client_ip,
        details={"token_expires_at": claims.expires_at.isoformat()},
    )
    session.commit()
    return LoginResult(access_token=token, claims=claims, user=user)


def authenticate_token(session: Session, token: str, source: AuditSource = AuditSource.API) -> Principal:
    claims = decode_access_token(token)
    if session.get(RevokedToken, claims.jti) is not None:
        raise AuthenticationError("Session has been signed out", code="token_revoked")
    user = session.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Account is disabled", code="account_disabled")
    return principal_for_user(user, source=source, jti=claims.jti)


def logout(session: Session, principal: Principal, token: str) -> None:
    claims = decode_access_token(token)
    if session.get(RevokedToken, claims.jti) is None:
        session.add(RevokedToken(jti=claims.jti, user_id=claims.user_id, expires_at=claims.expires_at))
    # Opportunistic purge of expired denylist rows keeps the table small.
    session.execute(delete(RevokedToken).where(RevokedToken.expires_at < utcnow()))
    record_audit(session, actor=principal, action="auth.logout", entity_type="user", entity_id=principal.user_id)
    session.commit()


def service_principal(session: Session, username: str, source: AuditSource) -> Principal:
    """Principal for a non-interactive service account (e.g. the MCP server)."""
    user = session.scalar(select(User).where(User.username == username))
    if user is None or not user.is_active:
        raise NotFoundError(f"Service account '{username}' not found or inactive. Seed the database first.")
    return principal_for_user(user, source=source)


# ----------------------------------------------------------------------------- administration
def create_user(
    session: Session,
    actor: Principal,
    *,
    username: str,
    full_name: str,
    email: str,
    role: Role,
    password: str,
    partner_id: int | None = None,
) -> User:
    username = username.strip().lower()
    problems = password_policy_problems(password)
    if problems:
        raise ValidationFailedError("Password does not meet the policy: " + "; ".join(problems))
    if role == Role.PARTNER_VIEWER and partner_id is None:
        raise ValidationFailedError("Partner viewers must be linked to a manufacturing partner")
    if session.scalar(select(User.id).where((User.username == username) | (User.email == email))):
        raise ConflictError("A user with this username or e-mail already exists")
    user = User(
        username=username,
        full_name=full_name,
        email=email,
        role=role,
        partner_id=partner_id if role == Role.PARTNER_VIEWER else None,
        password_hash=hash_password(password),
    )
    session.add(user)
    session.flush()
    record_audit(
        session,
        actor=actor,
        action="user.create",
        entity_type="user",
        entity_id=user.id,
        details={"username": username, "role": role.value, "partner_id": partner_id},
    )
    return user


def update_user(
    session: Session,
    actor: Principal,
    user_id: int,
    *,
    role: Role | None = None,
    is_active: bool | None = None,
    password: str | None = None,
    partner_id: int | None = None,
    unlock: bool = False,
) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found")
    changes: dict[str, object] = {}
    if role is not None and role != user.role:
        if role == Role.PARTNER_VIEWER and (partner_id or user.partner_id) is None:
            raise ValidationFailedError("Partner viewers must be linked to a manufacturing partner")
        changes["role"] = [user.role.value, role.value]
        user.role = role
    if partner_id is not None:
        changes["partner_id"] = [user.partner_id, partner_id]
        user.partner_id = partner_id
    if is_active is not None and is_active != user.is_active:
        if actor.user_id == user.id and not is_active:
            raise ValidationFailedError("You cannot deactivate your own account")
        changes["is_active"] = [user.is_active, is_active]
        user.is_active = is_active
    if password:
        problems = password_policy_problems(password)
        if problems:
            raise ValidationFailedError("Password does not meet the policy: " + "; ".join(problems))
        user.password_hash = hash_password(password)
        changes["password"] = "changed"  # noqa: S105 - audit marker; the password is never recorded
    if unlock:
        user.locked_until = None
        user.failed_login_count = 0
        changes["unlocked"] = True
    record_audit(session, actor=actor, action="user.update", entity_type="user", entity_id=user.id, details=changes)
    return user
