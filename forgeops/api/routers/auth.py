"""Authentication: login (OAuth2 password flow -> JWT), logout (token revocation), current user."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from forgeops.api import serializers as ser
from forgeops.api.deps import client_ip, get_current_principal, get_db
from forgeops.api.schemas import TokenResponse
from forgeops.db.models import User
from forgeops.security import auth_service
from forgeops.security.rbac import ROLE_DESCRIPTIONS, Principal

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


@router.post("/login", response_model=TokenResponse, summary="Sign in and obtain a bearer token")
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), session: Session = Depends(get_db)):
    result = auth_service.login(session, form.username, form.password, client_ip=client_ip(request))
    codes = ser.partner_codes(session)
    return {
        "access_token": result.access_token,
        "token_type": "bearer",
        "expires_at": result.claims.expires_at,
        "user": ser.user(result.user, codes),
    }


@router.post("/logout", summary="Revoke the current token")
def logout(
    request: Request, principal: Principal = Depends(get_current_principal), session: Session = Depends(get_db)
) -> dict[str, str]:
    auth_service.logout(session, principal, request.state.token)
    return {"status": "signed_out"}


@router.get("/me", summary="Current user, role and permissions")
def me(principal: Principal = Depends(get_current_principal), session: Session = Depends(get_db)) -> dict[str, Any]:
    user = session.get(User, principal.user_id)
    out = ser.user(user, ser.partner_codes(session), reveal_email=True)
    out["role_description"] = ROLE_DESCRIPTIONS[principal.role]
    return out
