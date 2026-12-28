"""Data Quality Engine: rules, runs, findings, trends."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from forgeops.api import serializers as ser
from forgeops.api.deps import get_db, require
from forgeops.api.schemas import DqRunRequest, FindingUpdate, RuleUpdate
from forgeops.audit.service import record_audit
from forgeops.common.errors import NotFoundError
from forgeops.core.incidents import lookup_names
from forgeops.db.enums import DqSeverity, FindingStatus
from forgeops.db.models import (
    DataQualityFinding,
    DataQualityRule,
    DataQualityRun,
    Facility,
    ManufacturingPartner,
    SupportTicket,
)
from forgeops.quality import engine
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/data-quality", tags=["Data quality"])
READ = require(Permission.DQ_READ)


@router.get("/rules", summary="List data-quality rules")
def rules(_: Principal = Depends(READ), session: Session = Depends(get_db)) -> list[dict[str, Any]]:
    engine.sync_rule_catalog(session)
    session.commit()
    open_counts = dict(
        session.execute(
            select(DataQualityFinding.rule_id, func.count())
            .where(DataQualityFinding.status.in_(["OPEN", "ACKNOWLEDGED", "IN_PROGRESS"]))
            .group_by(DataQualityFinding.rule_id)
        ).all()
    )
    return [
        {
            "rule_code": r.rule_code,
            "name": r.name,
            "description": r.description,
            "entity_type": r.entity_type,
            "default_severity": r.default_severity.value,
            "is_enabled": r.is_enabled,
            "parameters": r.parameters,
            "auto_create_incident": r.auto_create_incident,
            "open_findings": open_counts.get(r.id, 0),
            "updated_at": r.updated_at,
            "updated_by": r.updated_by,
        }
        for r in session.scalars(select(DataQualityRule).order_by(DataQualityRule.rule_code))
    ]


@router.patch("/rules/{rule_code}", summary="Enable/disable a rule or tune its thresholds (administrators)")
def update_rule(
    rule_code: str,
    body: RuleUpdate,
    principal: Principal = Depends(require(Permission.SETTINGS_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    rule = session.scalar(select(DataQualityRule).where(DataQualityRule.rule_code == rule_code))
    if rule is None:
        raise NotFoundError(f"Rule {rule_code} not found")
    changes = body.model_dump(exclude_none=True)
    for key, value in changes.items():
        setattr(rule, key, {**rule.parameters, **value} if key == "parameters" else value)
    rule.updated_by = principal.username
    record_audit(
        session, actor=principal, action="dq.rule.update", entity_type="dq_rule", entity_id=rule_code, details=changes
    )
    session.commit()
    return {
        "rule_code": rule.rule_code,
        "is_enabled": rule.is_enabled,
        "parameters": rule.parameters,
        "auto_create_incident": rule.auto_create_incident,
    }


@router.post("/runs", summary="Run data-quality rules now (persists findings)")
def run(
    body: DqRunRequest, principal: Principal = Depends(require(Permission.DQ_RUN)), session: Session = Depends(get_db)
) -> dict[str, Any]:
    result = engine.run_data_quality(
        session, rule_codes=body.rule_codes, triggered_by=principal.username, actor=principal
    )
    session.commit()
    return result


@router.get("/runs", summary="List data-quality runs")
def runs(limit: int = Query(30, le=200), _: Principal = Depends(READ), session: Session = Depends(get_db)):
    return [
        {
            "run_uid": r.run_uid,
            "started_at": r.started_at,
            "finished_at": r.finished_at,
            "triggered_by": r.triggered_by,
            "status": r.status.value,
            "rules_executed": r.rules_executed,
            "findings_new": r.findings_new,
            "findings_reopened": r.findings_reopened,
            "findings_still_open": r.findings_still_open,
            "details": r.details,
        }
        for r in session.scalars(select(DataQualityRun).order_by(DataQualityRun.id.desc()).limit(limit))
    ]


@router.get("/findings", summary="List data-quality findings")
def findings(
    status: list[FindingStatus] | None = Query(None),
    severity: list[DqSeverity] | None = Query(None),
    rule_code: str | None = None,
    partner_code: str | None = None,
    facility_code: str | None = None,
    open_only: bool = False,
    limit: int = Query(200, le=1000),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(DataQualityFinding, DataQualityRule).join(
        DataQualityRule, DataQualityRule.id == DataQualityFinding.rule_id
    )
    conds = []
    if principal.partner_scope is not None:
        conds.append(DataQualityFinding.partner_id == principal.partner_scope)
    if status:
        conds.append(DataQualityFinding.status.in_(status))
    if open_only:
        conds.append(DataQualityFinding.status.in_(["OPEN", "ACKNOWLEDGED", "IN_PROGRESS"]))
    if severity:
        conds.append(DataQualityFinding.severity.in_(severity))
    if rule_code:
        conds.append(DataQualityRule.rule_code == rule_code)
    if partner_code:
        conds.append(
            DataQualityFinding.partner_id
            == select(ManufacturingPartner.id)
            .where(ManufacturingPartner.partner_code == partner_code)
            .scalar_subquery()
        )
    if facility_code:
        conds.append(
            DataQualityFinding.facility_id
            == select(Facility.id).where(Facility.facility_code == facility_code).scalar_subquery()
        )
    if conds:
        stmt = stmt.where(and_(*conds))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.execute(stmt.order_by(DataQualityFinding.detected_at.desc()).limit(limit).offset(offset)).all()
    names = lookup_names(session)
    tickets = dict(session.execute(select(SupportTicket.id, SupportTicket.ticket_number)).all())
    return {"total": total, "items": [ser.finding(f, r, names, tickets) for f, r in rows]}


@router.get("/findings/{finding_number}", summary="Get one data-quality finding")
def finding(
    finding_number: str, principal: Principal = Depends(READ), session: Session = Depends(get_db)
) -> dict[str, Any]:
    f = engine.get_finding(session, principal, finding_number)
    rule = session.get(DataQualityRule, f.rule_id)
    tickets = dict(session.execute(select(SupportTicket.id, SupportTicket.ticket_number)).all())
    out = ser.finding(f, rule, lookup_names(session), tickets)
    out["rule_description"] = rule.description
    out["allowed_transitions"] = sorted(s.value for s in engine.FINDING_TRANSITIONS[FindingStatus(f.status)])
    return out


@router.patch("/findings/{finding_number}", summary="Acknowledge / resolve / mark false positive")
def update_finding(
    finding_number: str,
    body: FindingUpdate,
    principal: Principal = Depends(require(Permission.DQ_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    engine.update_finding(session, principal, finding_number, body.status, body.note)
    session.commit()
    return finding(finding_number, principal, session)


@router.post("/findings/{finding_number}/verify", summary="Re-run the rule; resolve only if no longer reproduced")
def verify(
    finding_number: str,
    principal: Principal = Depends(require(Permission.DQ_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = engine.verify_finding(session, principal, finding_number)
    session.commit()
    return result


@router.post("/findings/{finding_number}/incident", summary="Raise (or link) an incident for a finding")
def raise_incident(
    finding_number: str,
    principal: Principal = Depends(require(Permission.INCIDENTS_WRITE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    f = engine.get_finding(session, principal, finding_number)
    rule = session.get(DataQualityRule, f.rule_id)
    if f.ticket_id:
        number = session.get(SupportTicket, f.ticket_id).ticket_number
        return {"ticket_number": number, "created": False}
    number = engine._raise_incident(session, rule, f)
    session.commit()
    return {"ticket_number": number, "created": True}


@router.get("/trends", summary="Findings detected per day and rule")
def trends(
    days: int = Query(30, ge=1, le=90), principal: Principal = Depends(READ), session: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return engine.finding_trend(session, principal, days)
