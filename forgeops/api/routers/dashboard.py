"""Operational dashboard metrics."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from forgeops.api.deps import get_db, require
from forgeops.common.errors import ValidationFailedError
from forgeops.core import dashboard
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard"])


@router.get("/overview", summary="KPIs, production analytics, quality, integration and support metrics")
def overview(
    start: date | None = Query(None),
    end: date | None = Query(None),
    partner_code: str | None = None,
    facility_code: str | None = None,
    principal: Principal = Depends(require(Permission.DASHBOARD_READ)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    default_start, default_end = dashboard.default_period(session)
    start, end = start or default_start, end or default_end
    if end < start or (end - start).days > 92:
        raise ValidationFailedError("Choose a period of at most 92 days with end on or after start")
    return dashboard.overview(session, principal, start, end, partner_code=partner_code, facility_code=facility_code)


@router.get("/metric-definitions", summary="Definition and data source of every dashboard metric")
def definitions(_: Principal = Depends(require(Permission.DASHBOARD_READ))) -> dict[str, Any]:
    return dashboard.METRIC_DEFINITIONS
