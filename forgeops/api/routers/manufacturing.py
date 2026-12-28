"""Manufacturing data explorer endpoints."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from forgeops.api.deps import get_ro_db, require
from forgeops.core import manufacturing as mf
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/manufacturing", tags=["Manufacturing data"])
READ = require(Permission.MANUFACTURING_READ)


@router.get("/partners", summary="List manufacturing partners")
def partners(principal: Principal = Depends(READ), session: Session = Depends(get_ro_db)) -> list[dict[str, Any]]:
    return mf.partners(session, principal)


@router.get("/facilities", summary="List facilities")
def facilities(principal: Principal = Depends(READ), session: Session = Depends(get_ro_db)) -> list[dict[str, Any]]:
    return mf.facilities(session, principal)


@router.get("/lines", summary="List production lines")
def lines(
    facility_code: str | None = None, principal: Principal = Depends(READ), session: Session = Depends(get_ro_db)
) -> list[dict[str, Any]]:
    return mf.lines(session, principal, facility_code)


@router.get("/products", summary="List product models")
def products(_: Principal = Depends(READ), session: Session = Depends(get_ro_db)) -> list[dict[str, Any]]:
    return mf.products(session)


@router.get("/work-orders", summary="List work orders")
def work_orders(
    facility_code: str | None = None,
    status: str | None = None,
    limit: int = Query(200, le=1000),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_ro_db),
) -> list[dict[str, Any]]:
    return mf.work_orders(session, principal, facility_code=facility_code, status=status, limit=limit)


@router.get("/batches", summary="List production batches")
def batches(
    facility_code: str | None = None,
    line_code: str | None = None,
    status: str | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int = Query(300, le=2000),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_ro_db),
) -> list[dict[str, Any]]:
    return mf.batches(
        session,
        principal,
        facility_code=facility_code,
        line_code=line_code,
        status=status,
        start=start,
        end=end,
        limit=limit,
    )


@router.get("/batches/{batch_number}", summary="Batch detail: devices, event completeness and duplicate events")
def batch_detail(
    batch_number: str, principal: Principal = Depends(READ), session: Session = Depends(get_ro_db)
) -> dict[str, Any]:
    return mf.batch_detail(session, principal, batch_number)


@router.get("/devices/{serial_number}", summary="Full traceability for a serial number")
def device(
    serial_number: str, principal: Principal = Depends(READ), session: Session = Depends(get_ro_db)
) -> dict[str, Any]:
    return mf.device_trace(session, principal, serial_number)


@router.get("/events", summary="List production events")
def events(
    facility_code: str | None = None,
    line_code: str | None = None,
    batch_number: str | None = None,
    serial_number: str | None = None,
    event_type: str | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int = Query(500, le=5000),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_ro_db),
) -> list[dict[str, Any]]:
    return mf.events(
        session,
        principal,
        facility_code=facility_code,
        line_code=line_code,
        batch_number=batch_number,
        serial_number=serial_number,
        event_type=event_type,
        start=start,
        end=end,
        limit=limit,
    )


@router.get("/shipments", summary="List shipments")
def shipments(
    facility_code: str | None = None,
    limit: int = Query(200, le=1000),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_ro_db),
) -> list[dict[str, Any]]:
    return mf.shipments(session, principal, facility_code=facility_code, limit=limit)


@router.get("/component-lots/{lot_number}/trace", summary="Downstream impact of a component lot (recursive)")
def lot_trace(
    lot_number: str, principal: Principal = Depends(READ), session: Session = Depends(get_ro_db)
) -> dict[str, Any]:
    return mf.lot_trace(session, principal, lot_number)
