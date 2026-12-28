"""Request dependencies: database sessions, authentication, permission checks."""

from __future__ import annotations

from collections.abc import Callable, Iterator

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit_now
from forgeops.common.errors import AuthenticationError, PermissionDeniedError
from forgeops.db.enums import AuditOutcome, AuditSource
from forgeops.db.session import app_session, readonly_session
from forgeops.security.auth_service import authenticate_token
from forgeops.security.rbac import Permission, Principal

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)
UI_CLIENT_HEADER = "X-ForgeOps-Client"


def get_db() -> Iterator[Session]:
    with app_session() as session:
        yield session


def get_ro_db() -> Iterator[Session]:
    with readonly_session() as session:
        yield session


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_current_principal(
    request: Request, token: str | None = Depends(oauth2_scheme), session: Session = Depends(get_db)
) -> Principal:
    if not token:
        raise AuthenticationError("Not authenticated - sign in to obtain a bearer token")
    source = AuditSource.UI if request.headers.get(UI_CLIENT_HEADER) == "streamlit-ui" else AuditSource.API
    principal = authenticate_token(session, token, source=source)
    request.state.principal = principal
    request.state.token = token
    return principal


def require(permission: Permission) -> Callable[..., Principal]:
    def dependency(request: Request, principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.can(permission):
            record_audit_now(
                actor=principal,
                action="authz.denied",
                outcome=AuditOutcome.DENIED,
                entity_type="endpoint",
                entity_id=request.url.path[:80],
                details={"permission": permission.value, "method": request.method},
                client_ip=client_ip(request),
            )
            raise PermissionDeniedError(
                f"Your role ({principal.role.value}) is not allowed to perform this action",
                details={"required_permission": permission.value},
            )
        return principal

    dependency.required_permission = permission  # type: ignore[attr-defined]  # read by forgeops.docsgen
    return dependency
