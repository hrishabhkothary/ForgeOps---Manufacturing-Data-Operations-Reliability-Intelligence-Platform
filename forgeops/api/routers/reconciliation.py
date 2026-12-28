"""Data reconciliation runs."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.api import serializers as ser
from forgeops.api.deps import get_db, require
from forgeops.api.schemas import ReconRequest
from forgeops.common.errors import NotFoundError
from forgeops.core.incidents import lookup_names
from forgeops.db.enums import ReconType
from forgeops.db.models import ReconciliationItem, ReconciliationRun
from forgeops.partnersync import reconciliation
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/reconciliation", tags=["Reconciliation"])
READ = require(Permission.RECONCILIATION_READ)


@router.get("/types", summary="List reconciliation types and what each compares")
def types(_: Principal = Depends(READ)) -> list[dict[str, str]]:
    return [{"recon_type": t.value, "description": reconciliation.RECON_DESCRIPTIONS[t]} for t in ReconType]


@router.post("/runs", status_code=201, summary="Run a reconciliation and persist its exceptions")
def run(
    body: ReconRequest,
    principal: Principal = Depends(require(Permission.RECONCILIATION_RUN)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    partner = body.partner_code
    if principal.partner_scope is not None:
        partner = ser.partner_codes(session)[principal.partner_scope]
    result = reconciliation.run_reconciliation(
        session,
        principal,
        body.recon_type,
        body.period_start,
        body.period_end,
        partner_code=partner,
        facility_code=body.facility_code,
    )
    session.commit()
    return get_run(result.run_uid, principal, session)


@router.get("/runs", summary="List reconciliation runs")
def runs(
    recon_type: ReconType | None = None,
    limit: int = Query(50, le=500),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(ReconciliationRun).order_by(ReconciliationRun.executed_at.desc()).limit(limit)
    if recon_type:
        stmt = stmt.where(ReconciliationRun.recon_type == recon_type)
    if principal.partner_scope is not None:
        stmt = stmt.where(ReconciliationRun.partner_id == principal.partner_scope)
    names = lookup_names(session)
    return [ser.recon_run(r, names["partners"], names["facilities"]) for r in session.scalars(stmt)]


@router.get("/runs/{run_uid}", summary="Get a reconciliation run with its exceptions")
def get_run(run_uid: str, principal: Principal = Depends(READ), session: Session = Depends(get_db)) -> dict[str, Any]:
    run_row = session.scalar(select(ReconciliationRun).where(ReconciliationRun.run_uid == run_uid))
    if run_row is None or (principal.partner_scope is not None and run_row.partner_id != principal.partner_scope):
        raise NotFoundError(f"Reconciliation run {run_uid} not found")
    items = list(
        session.scalars(
            select(ReconciliationItem)
            .where(ReconciliationItem.run_id == run_row.id)
            .order_by(ReconciliationItem.outcome, ReconciliationItem.item_key)
        )
    )
    names = lookup_names(session)
    return ser.recon_run(run_row, names["partners"], names["facilities"], items)


@router.get("/preview", summary="Compute a reconciliation without persisting it")
def preview(
    recon_type: ReconType,
    days: int = Query(7, ge=1, le=92),
    partner_code: str | None = None,
    facility_code: str | None = None,
    principal: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    from forgeops.core.dashboard import default_period

    _, end = default_period(session)
    if principal.partner_scope is not None:
        partner_code = ser.partner_codes(session)[principal.partner_scope]
    return reconciliation.compute(
        session, recon_type, end - timedelta(days=days - 1), end, partner_code=partner_code, facility_code=facility_code
    )
