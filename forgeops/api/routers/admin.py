"""Administration: users, SLA policies, system information (secrets masked)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from forgeops import __version__
from forgeops.api import serializers as ser
from forgeops.api.deps import get_db, require
from forgeops.api.schemas import SlaPolicyUpdate, UserCreate, UserUpdate
from forgeops.audit.service import record_audit
from forgeops.common.errors import NotFoundError, ValidationFailedError
from forgeops.config import get_settings
from forgeops.db.enums import Severity
from forgeops.db.models import ManufacturingPartner, SeedMetadata, SlaPolicy, User
from forgeops.security import auth_service
from forgeops.security.rbac import ROLE_DESCRIPTIONS, ROLE_PERMISSIONS, Permission, Principal

router = APIRouter(prefix="/api/v1/admin", tags=["Administration"])


def _partner_id(session: Session, code: str | None) -> int | None:
    if not code:
        return None
    pid = session.scalar(select(ManufacturingPartner.id).where(ManufacturingPartner.partner_code == code))
    if pid is None:
        raise ValidationFailedError(f"Unknown partner '{code}'")
    return pid


@router.get("/users", summary="List users")
def users(
    _: Principal = Depends(require(Permission.USERS_MANAGE)), session: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    codes = ser.partner_codes(session)
    return [ser.user(u, codes, reveal_email=True) for u in session.scalars(select(User).order_by(User.username))]


@router.post("/users", status_code=201, summary="Create a user")
def create_user(
    body: UserCreate,
    principal: Principal = Depends(require(Permission.USERS_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    user = auth_service.create_user(
        session,
        principal,
        username=body.username,
        full_name=body.full_name,
        email=body.email,
        role=body.role,
        password=body.password,
        partner_id=_partner_id(session, body.partner_code),
    )
    session.commit()
    return ser.user(user, ser.partner_codes(session), reveal_email=True)


@router.patch("/users/{username}", summary="Update a user (role, active flag, password reset, unlock)")
def update_user(
    username: str,
    body: UserUpdate,
    principal: Principal = Depends(require(Permission.USERS_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        raise NotFoundError(f"User {username} not found")
    auth_service.update_user(
        session,
        principal,
        user.id,
        role=body.role,
        is_active=body.is_active,
        password=body.password,
        partner_id=_partner_id(session, body.partner_code),
        unlock=body.unlock,
    )
    session.commit()
    return ser.user(user, ser.partner_codes(session), reveal_email=True)


@router.get("/roles", summary="List roles and their permissions")
def roles(_: Principal = Depends(require(Permission.USERS_MANAGE))) -> list[dict[str, Any]]:
    return [
        {"role": r.value, "description": ROLE_DESCRIPTIONS[r], "permissions": sorted(p.value for p in perms)}
        for r, perms in ROLE_PERMISSIONS.items()
    ]


@router.put("/sla-policies/{severity}", summary="Update the SLA targets of one severity")
def update_sla(
    severity: Severity,
    body: SlaPolicyUpdate,
    principal: Principal = Depends(require(Permission.SETTINGS_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    if body.resolution_minutes <= body.response_minutes:
        raise ValidationFailedError("Resolution target must be longer than the response target")
    policy = session.scalar(select(SlaPolicy).where(SlaPolicy.severity == severity))
    if policy is None:
        raise NotFoundError(f"No SLA policy for {severity.value}")
    before = {
        "response": policy.response_minutes,
        "resolution": policy.resolution_minutes,
        "escalation": policy.escalation_after_minutes,
    }
    policy.response_minutes = body.response_minutes
    policy.resolution_minutes = body.resolution_minutes
    policy.escalation_after_minutes = body.escalation_after_minutes
    policy.updated_by = principal.username
    record_audit(
        session,
        actor=principal,
        action="sla.policy.update",
        entity_type="sla_policy",
        entity_id=severity.value,
        details={"before": before, "after": body.model_dump()},
    )
    session.commit()
    return {
        "severity": severity.value,
        **body.model_dump(),
        "note": "New targets apply to tickets created (or re-classified) from now on.",
    }


@router.get("/system", summary="Versions, configuration summary (secrets masked) and data volumes")
def system(
    _: Principal = Depends(require(Permission.SETTINGS_MANAGE)), session: Session = Depends(get_db)
) -> dict[str, Any]:
    settings = get_settings()
    seed = session.scalar(select(SeedMetadata).order_by(SeedMetadata.id.desc()).limit(1))
    volumes = {
        t: session.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
        for t in (
            "production_events",
            "devices",
            "production_batches",
            "work_orders",
            "support_tickets",
            "dq_findings",
            "dead_letter_events",
            "ingestion_records",
            "api_request_logs",
            "audit_logs",
        )
    }
    pg = session.execute(text("SHOW server_version")).scalar()
    revision = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    return {
        "version": __version__,
        "postgresql": pg,
        "schema_revision": revision,
        "configuration": settings.safe_summary(),
        "configuration_problems": settings.configuration_problems(),
        "seed": None
        if seed is None
        else {
            "profile": seed.profile,
            "seed": seed.seed,
            "anchor_date": seed.anchor_date,
            "generated_at": seed.generated_at,
            "generator_version": seed.generator_version,
        },
        "volumes": volumes,
    }
