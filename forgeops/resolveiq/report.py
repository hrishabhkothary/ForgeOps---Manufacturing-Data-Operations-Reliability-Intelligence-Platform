"""Investigation report model shared by the offline engine and the live LLM provider."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class EvidenceItem(BaseModel):
    ref: str
    tool: str
    status: str
    summary: str
    references: list[str] = Field(default_factory=list)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ReportFinding(BaseModel):
    statement: str
    evidence_refs: list[str] = Field(default_factory=list)
    confidence: Literal["CONFIRMED", "LIKELY", "POSSIBLE"] = "CONFIRMED"


class Hypothesis(BaseModel):
    statement: str
    status: Literal["SUSPECTED", "NEEDS_VERIFICATION", "RULED_OUT"] = "SUSPECTED"
    supporting_refs: list[str] = Field(default_factory=list)
    verification_steps: list[str] = Field(default_factory=list)


class Recommendation(BaseModel):
    action: str
    rationale: str = ""
    requires_human_approval: bool = False
    changes_data: bool = False
    related_refs: list[str] = Field(default_factory=list)


class InvestigationReport(BaseModel):
    summary: str
    understanding: str = ""
    intent: str = "GENERAL"
    entities: dict[str, Any] = Field(default_factory=dict)
    findings: list[ReportFinding] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    root_cause_assessment: str = ""
    recommendations: list[Recommendation] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    similar_incidents: list[dict[str, Any]] = Field(default_factory=list)
    runbooks: list[dict[str, Any]] = Field(default_factory=list)
    rca_draft: dict[str, Any] | None = None
    stakeholder_update: str = ""
    evidence: list[EvidenceItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    injection_flags: list[dict[str, Any]] = Field(default_factory=list)
    mode: str = "OFFLINE"
    provider: str = "offline-deterministic"
    model: str | None = None
    disclaimer: str = ""


# JSON schema the live model must follow for its final answer (kept deliberately flat).
LLM_REPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "summary",
        "understanding",
        "findings",
        "hypotheses",
        "root_cause_assessment",
        "recommendations",
        "next_steps",
        "stakeholder_update",
        "rca_root_cause",
        "rca_root_cause_status",
    ],
    "properties": {
        "summary": {"type": "string"},
        "understanding": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["statement", "evidence_refs", "confidence"],
                "properties": {
                    "statement": {"type": "string"},
                    "evidence_refs": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "string", "enum": ["CONFIRMED", "LIKELY", "POSSIBLE"]},
                },
            },
        },
        "hypotheses": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["statement", "status", "supporting_refs", "verification_steps"],
                "properties": {
                    "statement": {"type": "string"},
                    "status": {"type": "string", "enum": ["SUSPECTED", "NEEDS_VERIFICATION", "RULED_OUT"]},
                    "supporting_refs": {"type": "array", "items": {"type": "string"}},
                    "verification_steps": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "root_cause_assessment": {"type": "string"},
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["action", "rationale", "requires_human_approval", "changes_data", "related_refs"],
                "properties": {
                    "action": {"type": "string"},
                    "rationale": {"type": "string"},
                    "requires_human_approval": {"type": "boolean"},
                    "changes_data": {"type": "boolean"},
                    "related_refs": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "next_steps": {"type": "array", "items": {"type": "string"}},
        "stakeholder_update": {"type": "string"},
        "rca_root_cause": {"type": "string"},
        "rca_root_cause_status": {"type": "string", "enum": ["CONFIRMED", "SUSPECTED", "UNRESOLVED"]},
    },
}
