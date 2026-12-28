"""SLA calculations (pure functions - no database access).

Definitions (documented in docs/03_Module_ForgeOps_Core.md):

* **Response target**  - minutes from creation until the ticket is first acknowledged
  (first move out of NEW, or the first human note).
* **Resolution target** - minutes from creation until RESOLVED. Time spent in
  WAITING_FOR_PARTNER pauses the clock and extends the target by the paused time.
* **State** - MET / BREACHED for finished clocks; ON_TRACK / AT_RISK (less than 25 %
  of the window left) / BREACHED / PAUSED for running clocks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from forgeops.db.enums import Priority, Severity

AT_RISK_FRACTION = 0.25

DEFAULT_SLA_POLICIES: dict[Severity, dict[str, object]] = {
    Severity.SEV1: {
        "name": "Critical",
        "response_minutes": 15,
        "resolution_minutes": 240,
        "escalation_after_minutes": 60,
        "description": "Production data flow stopped for a facility or partner, or serial/shipment integrity "
        "risk affecting traceability across multiple facilities.",
    },
    Severity.SEV2: {
        "name": "High",
        "response_minutes": 30,
        "resolution_minutes": 480,
        "escalation_after_minutes": 240,
        "description": "Major degradation of one integration or facility; data delayed beyond its SLA or a "
        "data-integrity issue affecting at least one production batch.",
    },
    Severity.SEV3: {
        "name": "Medium",
        "response_minutes": 240,
        "resolution_minutes": 4320,
        "escalation_after_minutes": 2880,
        "description": "Limited impact with a workaround available; isolated record-level data-quality issues.",
    },
    Severity.SEV4: {
        "name": "Low",
        "response_minutes": 1440,
        "resolution_minutes": 14400,
        "escalation_after_minutes": 10080,
        "description": "Informational, cosmetic or advisory requests with no operational impact.",
    },
}

SEVERITY_TO_PRIORITY = {
    Severity.SEV1: Priority.P1,
    Severity.SEV2: Priority.P2,
    Severity.SEV3: Priority.P3,
    Severity.SEV4: Priority.P4,
}


@dataclass(frozen=True)
class SlaTargets:
    response_minutes: int
    resolution_minutes: int
    escalation_after_minutes: int


@dataclass(frozen=True)
class SlaEvaluation:
    response_state: str
    resolution_state: str
    response_minutes: float | None
    resolution_minutes: float | None
    effective_resolution_due_at: datetime
    resolution_remaining_minutes: float | None
    paused_minutes: float
    escalation_due: bool

    @property
    def breached(self) -> bool:
        return "BREACHED" in (self.response_state, self.resolution_state)


def due_dates(created_at: datetime, targets: SlaTargets) -> tuple[datetime, datetime]:
    return (
        created_at + timedelta(minutes=targets.response_minutes),
        created_at + timedelta(minutes=targets.resolution_minutes),
    )


def suggest_severity(
    *,
    data_flow_stopped: bool = False,
    integrity_risk: bool = False,
    facilities_affected: int = 1,
    affected_records: int = 0,
    workaround_available: bool = True,
) -> Severity:
    """Deterministic severity classification used for auto-created incidents."""
    if data_flow_stopped and (facilities_affected > 1 or affected_records >= 1000):
        return Severity.SEV1
    if integrity_risk and facilities_affected > 1:
        return Severity.SEV1
    if data_flow_stopped or integrity_risk or (affected_records >= 100 and not workaround_available):
        return Severity.SEV2
    if affected_records > 0 or not workaround_available:
        return Severity.SEV3
    return Severity.SEV4


def evaluate(
    *,
    created_at: datetime,
    response_due_at: datetime,
    resolution_due_at: datetime,
    first_response_at: datetime | None,
    resolved_at: datetime | None,
    paused_minutes: float,
    paused_since: datetime | None,
    escalation_after_minutes: int,
    now: datetime,
) -> SlaEvaluation:
    # Response clock
    if first_response_at is not None:
        response_minutes = (first_response_at - created_at).total_seconds() / 60
        response_state = "MET" if first_response_at <= response_due_at else "BREACHED"
    else:
        response_minutes = None
        if resolved_at is not None:
            response_state = "MET" if resolved_at <= response_due_at else "BREACHED"
        else:
            response_state = "BREACHED" if now > response_due_at else _running_state(created_at, response_due_at, now)

    # Resolution clock (pause extends the target)
    current_pause = (now - paused_since).total_seconds() / 60 if paused_since and resolved_at is None else 0.0
    total_paused = paused_minutes + current_pause
    effective_due = resolution_due_at + timedelta(minutes=total_paused)
    if resolved_at is not None:
        resolution_minutes = (resolved_at - created_at).total_seconds() / 60 - paused_minutes
        resolution_state = "MET" if resolved_at <= effective_due else "BREACHED"
        remaining = None
    else:
        resolution_minutes = None
        remaining = (effective_due - now).total_seconds() / 60
        if paused_since is not None:
            resolution_state = "PAUSED"
        elif now > effective_due:
            resolution_state = "BREACHED"
        else:
            resolution_state = _running_state(created_at, effective_due, now)

    escalation_due = (
        resolved_at is None
        and paused_since is None
        and (now - created_at).total_seconds() / 60 - total_paused >= escalation_after_minutes
    )
    return SlaEvaluation(
        response_state=response_state,
        resolution_state=resolution_state,
        response_minutes=response_minutes,
        resolution_minutes=resolution_minutes,
        effective_resolution_due_at=effective_due,
        resolution_remaining_minutes=remaining,
        paused_minutes=total_paused,
        escalation_due=escalation_due,
    )


def _running_state(start: datetime, due: datetime, now: datetime) -> str:
    window = (due - start).total_seconds()
    remaining = (due - now).total_seconds()
    if window > 0 and remaining / window < AT_RISK_FRACTION:
        return "AT_RISK"
    return "ON_TRACK"
