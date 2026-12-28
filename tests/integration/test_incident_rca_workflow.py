"""Ticket lifecycle, SLA pause, escalation, evidence, partner visibility and the RCA approval workflow."""

import re

import pytest

pytestmark = pytest.mark.integration


def _create(api, user="analyst", **overrides):
    body = {
        "title": "Test incident - KAG events delayed",
        "description": "Automated test: Kestrel production events arrive two hours late for FAC-01.",
        "ticket_type": "INCIDENT",
        "category": "DATA_SYNC",
        "severity": "SEV2",
        "partner_code": "KAG",
        "facility_code": "FAC-01",
        **overrides,
    }
    response = api.post("/api/v1/incidents", user=user, json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _transition(api, number, status, user="analyst", **extra):
    return api.post(f"/api/v1/incidents/{number}/transition", user=user, json={"to_status": status, **extra})


def test_full_incident_lifecycle(api):
    ticket = _create(api)
    number = ticket["ticket_number"]
    assert re.fullmatch(r"FOPS-INC-\d{6}", number)
    assert ticket["status"] == "NEW"
    assert ticket["sla"]["response"] in ("ON_TRACK", "AT_RISK")

    assigned = api.post(f"/api/v1/incidents/{number}/assign", json={"assignee_username": "analyst2"}).json()
    assert assigned["status"] == "ASSIGNED"
    assert assigned["assignee"] == "analyst2"
    assert assigned["first_response_at"] is not None

    assert _transition(api, number, "INVESTIGATING").json()["status"] == "INVESTIGATING"
    waiting = _transition(api, number, "WAITING_FOR_PARTNER", note="Asked Kestrel for gateway logs").json()
    assert waiting["sla"]["resolution"] == "PAUSED"
    assert _transition(api, number, "INVESTIGATING").json()["sla"]["resolution"] != "PAUSED"

    note = api.post(f"/api/v1/incidents/{number}/notes", json={"note": "Gateway logs received", "is_internal": True})
    assert note.status_code == 200
    evidence = api.post(
        f"/api/v1/incidents/{number}/evidence",
        json={"evidence_type": "SQL_QUERY_RUN", "reference": "SQL-12", "title": "Arrival delay by hour"},
    )
    assert evidence.status_code == 200, evidence.text

    # Resolving needs a resolution code and notes.
    assert _transition(api, number, "RESOLVED").status_code == 422
    resolved = _transition(
        api, number, "RESOLVED", resolution_code="PARTNER_FIXED", resolution_notes="Partner restarted the connector."
    ).json()
    assert resolved["status"] == "RESOLVED"
    assert resolved["sla"]["resolution"] in ("MET", "BREACHED")
    closed = _transition(api, number, "CLOSED").json()
    assert closed["status"] == "CLOSED"

    detail = api.get(f"/api/v1/incidents/{number}").json()
    kinds = [a["activity_type"] for a in detail["activities"]]
    assert {"STATUS_CHANGE", "ASSIGNMENT", "NOTE"} <= set(kinds)
    assert any(e["reference"] == "SQL-12" for e in detail["evidence"])
    assert _transition(api, number, "INVESTIGATING").status_code == 409  # closed is final


def test_invalid_transition_is_rejected(api):
    number = _create(api)["ticket_number"]
    response = _transition(api, number, "CLOSED")
    assert response.status_code == 409
    assert response.json()["error"]["code"]


def test_escalation_is_capped_at_level_three(api):
    number = _create(api, severity="SEV1")["ticket_number"]
    for level in (1, 2, 3):
        response = api.post(f"/api/v1/incidents/{number}/escalate", json={"reason": f"Escalation step {level}"})
        assert response.status_code == 200, response.text
        assert response.json()["escalation_level"] == level
    response = api.post(f"/api/v1/incidents/{number}/escalate", json={"reason": "One more time"})
    assert response.status_code in (409, 422)


def test_ops_viewer_can_read_but_not_change_tickets(api):
    number = _create(api)["ticket_number"]
    assert api.get(f"/api/v1/incidents/{number}", user="ops.viewer").status_code == 200
    assert _transition(api, number, "INVESTIGATING", user="ops.viewer").status_code == 403


def test_partner_viewer_raises_partner_queries_for_its_own_partner_only(api):
    created = _create(
        api,
        user="partner.acw",
        ticket_type="PARTNER_QUERY",
        category="DATA_SYNC",
        severity="SEV3",
        partner_code=None,
        facility_code=None,
        title="Line 2 totals look low",
        description="Our MES shows 40 units yesterday on FAC-03 line 2; ForgeOps shows fewer.",
    )
    assert created["ticket_type"] == "PARTNER_QUERY"
    assert created["partner_code"] == "ACW"
    number = created["ticket_number"]
    # Internal analyst notes are not visible to the partner; partner-visible notes are.
    api.post(f"/api/v1/incidents/{number}/notes", json={"note": "INTERNAL: check SQL-16", "is_internal": True})
    api.post(f"/api/v1/incidents/{number}/notes", json={"note": "We are looking into it", "is_internal": False})
    seen = [a["note"] for a in api.get(f"/api/v1/incidents/{number}", user="partner.acw").json()["activities"]]
    assert "We are looking into it" in seen
    assert "INTERNAL: check SQL-16" not in seen
    # A partner cannot raise incidents, nor queries about another partner.
    incident = api.post(
        "/api/v1/incidents",
        user="partner.acw",
        json={"title": "Partner incident", "description": "Partners cannot raise incidents", "ticket_type": "INCIDENT"},
    )
    assert incident.status_code == 403
    other = api.post(
        "/api/v1/incidents",
        user="partner.acw",
        json={
            "title": "Question about Kestrel",
            "description": "Trying to reach another partner",
            "ticket_type": "PARTNER_QUERY",
            "partner_code": "KAG",
        },
    )
    assert other.status_code in (403, 422)


RCA = {
    "incident_summary": "Kestrel events for FAC-01 arrived two hours late on the test day.",
    "business_impact": "Delayed visibility of FAC-01 output; no data loss.",
    "initial_observations": "p95 arrival delay 2 h; no rejected records.",
    "timeline": [{"at": "2026-11-29T08:00:00Z", "description": "Delay detected by the integration monitor"}],
    "evidence": [{"ref": "SQL-12", "description": "Arrival delay by event hour"}],
    "findings": [
        {"statement": "Events were delayed, not lost", "verification": "CONFIRMED", "evidence_refs": ["SQL-12"]}
    ],
    "root_cause": "The partner connector was paused during a certificate renewal.",
    "root_cause_status": "CONFIRMED",
    "root_cause_category": "INFRASTRUCTURE",
    "resolution": "Connector restarted; backlog drained within 40 minutes.",
    "preventive_actions": [{"action": "Alert on certificate expiry", "owner": "Kestrel integration team"}],
}


def test_rca_review_and_approval_with_separation_of_duties(api):
    number = _create(api)["ticket_number"]
    template = api.get(f"/api/v1/incidents/{number}/rca").json()
    assert template["rca"] is None and "template" in template

    saved = api.put(f"/api/v1/incidents/{number}/rca", json=RCA)
    assert saved.status_code == 200, saved.text
    assert saved.json()["rca"]["status"] == "DRAFT"
    assert saved.json()["approval_problems"] == []

    review = api.post(f"/api/v1/incidents/{number}/rca/status", json={"status": "IN_REVIEW"})
    assert review.json()["rca"]["status"] == "IN_REVIEW"
    # The analyst may not approve (requires rca:approve) - an administrator approves.
    assert api.post(f"/api/v1/incidents/{number}/rca/status", json={"status": "APPROVED"}).status_code == 403
    approved = api.post(
        f"/api/v1/incidents/{number}/rca/status", user="admin", json={"status": "APPROVED", "note": "Looks good"}
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["rca"]["status"] == "APPROVED"
    # Approved RCAs are immutable.
    assert api.put(f"/api/v1/incidents/{number}/rca", json=RCA).status_code == 409

    report = api.get(f"/api/v1/incidents/{number}/rca/report.md")
    assert report.status_code == 200
    assert "Root cause" in report.text and "Preventive actions" in report.text


def test_rca_author_cannot_approve_their_own_rca(api):
    """Separation of duties: even an administrator may not approve an RCA they created."""
    number = _create(api)["ticket_number"]
    assert api.put(f"/api/v1/incidents/{number}/rca", user="admin", json=RCA).status_code == 200
    api.post(f"/api/v1/incidents/{number}/rca/status", user="admin", json={"status": "IN_REVIEW"})
    response = api.post(f"/api/v1/incidents/{number}/rca/status", user="admin", json={"status": "APPROVED"})
    assert response.status_code == 403
    assert "Separation of duties" in response.json()["error"]["message"]


def test_rca_cannot_be_approved_with_gaps(api):
    number = _create(api)["ticket_number"]
    api.put(f"/api/v1/incidents/{number}/rca", json={"incident_summary": "Too short"})
    api.post(f"/api/v1/incidents/{number}/rca/status", json={"status": "IN_REVIEW"})
    response = api.post(f"/api/v1/incidents/{number}/rca/status", user="admin", json={"status": "APPROVED"})
    assert response.status_code in (409, 422)


def test_support_metrics_and_sla_views(api):
    metrics = api.get("/api/v1/incidents/metrics").json()
    assert metrics
    assert api.get("/api/v1/incidents/sla-at-risk").status_code == 200
    policies = api.get("/api/v1/incidents/sla-policies").json()
    assert {p["severity"] for p in policies} == {"SEV1", "SEV2", "SEV3", "SEV4"}
