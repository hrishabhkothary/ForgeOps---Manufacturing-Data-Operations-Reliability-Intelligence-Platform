"""ResolveIQ AI copilot endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from forgeops.api.deps import get_db, require
from forgeops.api.schemas import InvestigationRequest, SaveRcaDraftRequest
from forgeops.common.errors import ValidationFailedError
from forgeops.resolveiq import agent
from forgeops.resolveiq.tools import TOOLS, anthropic_tool_definitions
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/resolveiq", tags=["ResolveIQ AI copilot"])
USE = require(Permission.RESOLVEIQ_USE)

SAMPLE_QUESTIONS = [
    "Production records from Facility 04 have not synchronised with the central platform. The manufacturing partner "
    "reports that yesterday's production data is missing. Investigate the issue.",
    "Nordhavn submitted serial numbers that ForgeOps says are already registered. Investigate the duplicate serials.",
    "Altamira reports more completed units at FAC-03 than ForgeOps shows. Find the missing production events.",
    "Sundara (SPA) FAC-07 production appeared hours late in ForgeOps. What happened?",
    "The Kestrel API integration had a burst of errors. How bad was it and was any data lost?",
    "A shipment from FAC-06 declares more units than the batch completed. Investigate.",
    "FAC-08 shows test events recorded before assembly. Investigate the event sequence problem.",
]


class AttachRequest(BaseModel):
    ticket_number: str = Field(pattern=r"^FOPS-[A-Z]{3}-\d{6}$")


@router.get("/status", summary="Which engine is active (live provider or offline) - no secrets")
def status(_: Principal = Depends(USE)) -> dict[str, Any]:
    return agent.provider_status()


@router.get("/tools", summary="Approved tool catalog with JSON input schemas")
def tools(_: Principal = Depends(USE)) -> list[dict[str, Any]]:
    defs = {d["name"]: d for d in anthropic_tool_definitions()}
    return [
        {
            "name": s.name,
            "description": s.description,
            "permission": s.permission.value,
            "read_only": s.read_only,
            "input_schema": defs[s.name]["input_schema"],
        }
        for s in TOOLS.values()
    ]


@router.get("/sample-questions", summary="Sample investigation questions")
def sample_questions(_: Principal = Depends(USE)) -> list[str]:
    return SAMPLE_QUESTIONS


@router.post("/investigations", summary="Run an investigation (offline engine or live LLM)")
def investigate(
    body: InvestigationRequest, principal: Principal = Depends(USE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    return agent.investigate(session, principal, body.question, ticket_number=body.ticket_number, mode=body.mode)


@router.get("/investigations", summary="List recent investigations")
def investigations(
    limit: int = Query(30, le=200), principal: Principal = Depends(USE), session: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    return agent.list_investigations(session, principal, limit)


@router.get("/investigations/{uid}", summary="Get an investigation with its tool calls and report")
def investigation(uid: str, principal: Principal = Depends(USE), session: Session = Depends(get_db)):
    return agent.get_investigation(session, principal, uid)


@router.post("/investigations/{uid}/save-rca-draft", summary="Human-confirmed: store the AI RCA draft on the ticket")
def save_rca_draft(
    uid: str, body: SaveRcaDraftRequest, principal: Principal = Depends(USE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    if not body.confirm:
        raise ValidationFailedError("Set confirm=true to save the AI-generated draft (it will be a DRAFT RCA)")
    return agent.save_rca_draft(session, principal, uid, body.ticket_number)


@router.post("/investigations/{uid}/attach", summary="Attach the investigation to a ticket as evidence")
def attach(
    uid: str, body: AttachRequest, principal: Principal = Depends(USE), session: Session = Depends(get_db)
) -> dict[str, Any]:
    return agent.attach_to_ticket(session, principal, uid, body.ticket_number)
