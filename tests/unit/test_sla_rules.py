"""SLA clock rules: response/resolution states, pause handling and escalation."""

from datetime import UTC, datetime, timedelta

import pytest

from forgeops.core.sla import DEFAULT_SLA_POLICIES, SlaTargets, due_dates, evaluate, suggest_severity
from forgeops.db.enums import Severity

pytestmark = pytest.mark.unit

T0 = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)


def _eval(now_minutes: float, **overrides):
    targets = SlaTargets(response_minutes=30, resolution_minutes=480, escalation_after_minutes=240)
    response_due, resolution_due = due_dates(T0, targets)
    params = dict(
        created_at=T0,
        response_due_at=response_due,
        resolution_due_at=resolution_due,
        first_response_at=None,
        resolved_at=None,
        paused_minutes=0.0,
        paused_since=None,
        escalation_after_minutes=targets.escalation_after_minutes,
        now=T0 + timedelta(minutes=now_minutes),
    )
    params.update(overrides)
    return evaluate(**params)


def test_due_dates_add_targets():
    response_due, resolution_due = due_dates(T0, SlaTargets(15, 240, 60))
    assert response_due == T0 + timedelta(minutes=15)
    assert resolution_due == T0 + timedelta(minutes=240)


def test_new_ticket_is_on_track():
    ev = _eval(5)
    assert ev.response_state == "ON_TRACK"
    assert ev.resolution_state == "ON_TRACK"
    assert not ev.escalation_due


def test_response_breached_when_nobody_responded_in_time():
    assert _eval(31).response_state == "BREACHED"


def test_response_met_by_first_response():
    ev = _eval(60, first_response_at=T0 + timedelta(minutes=12))
    assert ev.response_state == "MET"
    assert ev.response_minutes == pytest.approx(12)


def test_resolution_at_risk_in_last_quarter_of_window():
    ev = _eval(480 * 0.8, first_response_at=T0 + timedelta(minutes=5))
    assert ev.resolution_state == "AT_RISK"


def test_resolution_breached_after_due():
    assert _eval(481, first_response_at=T0 + timedelta(minutes=5)).resolution_state == "BREACHED"


def test_pause_extends_the_resolution_target():
    # Paused for 120 minutes in total: resolving at minute 550 is still within 480 + 120.
    ev = _eval(
        600,
        first_response_at=T0 + timedelta(minutes=5),
        resolved_at=T0 + timedelta(minutes=550),
        paused_minutes=120,
    )
    assert ev.resolution_state == "MET"
    assert ev.effective_resolution_due_at == T0 + timedelta(minutes=600)
    assert ev.resolution_minutes == pytest.approx(430)


def test_running_pause_reports_paused_and_stops_escalation():
    ev = _eval(400, first_response_at=T0 + timedelta(minutes=5), paused_since=T0 + timedelta(minutes=300))
    assert ev.resolution_state == "PAUSED"
    assert ev.paused_minutes == pytest.approx(100)
    assert not ev.escalation_due


def test_escalation_due_after_threshold():
    assert _eval(241, first_response_at=T0 + timedelta(minutes=5)).escalation_due


def test_default_policies_are_ordered_by_severity():
    order = [Severity.SEV1, Severity.SEV2, Severity.SEV3, Severity.SEV4]
    for key in ("response_minutes", "resolution_minutes", "escalation_after_minutes"):
        values = [DEFAULT_SLA_POLICIES[s][key] for s in order]
        assert values == sorted(values), key


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"data_flow_stopped": True, "facilities_affected": 2}, Severity.SEV1),
        ({"integrity_risk": True, "facilities_affected": 3}, Severity.SEV1),
        ({"data_flow_stopped": True}, Severity.SEV2),
        ({"integrity_risk": True}, Severity.SEV2),
        ({"affected_records": 500, "workaround_available": False}, Severity.SEV2),
        ({"affected_records": 50, "workaround_available": True}, Severity.SEV3),
        ({}, Severity.SEV4),
    ],
)
def test_suggest_severity(kwargs, expected):
    assert suggest_severity(**kwargs) == expected
