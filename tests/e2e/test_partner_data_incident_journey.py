"""End-to-end business journey (the headline demonstration scenario), executed through the public API:

partner reports missing Facility 04 data -> analyst triages -> SQL evidence -> ResolveIQ investigation ->
administrator approves the new partner schema -> quarantined records are reprocessed -> reconciliation and
SQL validate the fix -> RCA drafted by ResolveIQ, completed and approved -> ticket resolved and closed ->
the partner sees the outcome -> every step is in the audit trail.
"""

import json

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.integration]

TARGET_DAY = "2026-11-29"  # "yesterday" for the partner ticket raised on the anchor date 2026-11-30


def test_missing_partner_data_journey(api, scenario):
    ticket = scenario["tickets"]["S3_QUERY"]
    s3_run = scenario["s3_run"]

    # 1. The partner's query is in the queue; the analyst takes it.
    seen_by_partner = api.get(f"/api/v1/incidents/{ticket}", user="partner.acw").json()
    assert "Facility 04" in seen_by_partner["title"]
    assert api.post(f"/api/v1/incidents/{ticket}/assign", json={"assignee_username": "analyst"}).status_code == 200
    status = api.post(f"/api/v1/incidents/{ticket}/transition", json={"to_status": "INVESTIGATING"}).json()["status"]
    assert status == "INVESTIGATING"

    # 2. SQL evidence: the batch planned for the day has no events, and why (field comparison of the run).
    empty = api.post(
        "/api/v1/sqllab/queries/SQL-02/execute",
        json={"parameters": {"production_date": TARGET_DAY}, "ticket_number": ticket},
    ).json()
    fac04_before = [r for r in empty["rows"] if "FAC-04" in json.dumps(r)]
    assert fac04_before, empty
    fields = api.post(
        "/api/v1/sqllab/queries/SQL-20/execute", json={"parameters": {"run_uid": s3_run}, "ticket_number": ticket}
    )
    assert fields.status_code == 200, fields.text

    # 3. ResolveIQ (offline engine) explains it with evidence.
    investigation = api.post(
        "/api/v1/resolveiq/investigations",
        json={
            "question": "Facility 04 production data from yesterday is missing. Investigate.",
            "ticket_number": ticket,
        },
    ).json()
    findings = json.dumps(investigation["report"]["findings"])
    assert s3_run in findings and "serial_number" in findings

    # 4. The administrator approves a schema version drafted from the observed drift.
    proposal = api.post(
        "/api/v1/partnersync/schemas/from-drift", user="admin", json={"run_uid": s3_run, "partner_code": "ACW"}
    )
    assert proposal.status_code in (200, 201), proposal.text
    schema = proposal.json()
    names = {f["name"] for f in schema["fields"]}
    assert {"serial_number", "event_timestamp", "station_id"} <= names
    approved = api.post(f"/api/v1/partnersync/schemas/{schema['id']}/approve", user="admin", json={"note": "Confirmed"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "ACTIVE"
    versions = api.get("/api/v1/partnersync/schemas?partner_code=ACW").json()
    statuses = {(v["record_type"], v["version"]): v["status"] for v in versions}
    assert statuses[("PRODUCTION_EVENT", "2.0")] == "DEPRECATED"  # older facilities keep working

    # 5. Quarantined records are replayed through full validation.
    replay = api.post("/api/v1/partnersync/dlq/reprocess-batch", json={"run_uid": s3_run})
    assert replay.status_code == 200, replay.text
    outcome = replay.json()
    assert outcome["attempted"] == scenario["s3_dlq"], outcome
    assert outcome["succeeded"] == outcome["attempted"] and outcome["still_failing"] == 0, outcome
    left = api.get(f"/api/v1/partnersync/dlq?run_uid={s3_run}&status=OPEN").json()["total"]
    assert left == 0

    # 6. Validation: no empty FAC-04 batch for the day, and the partner totals reconcile.
    after = api.post(
        "/api/v1/sqllab/queries/SQL-02/execute", json={"parameters": {"production_date": TARGET_DAY}}
    ).json()
    assert not [r for r in after["rows"] if "FAC-04" in json.dumps(r)]
    recon = api.post(
        "/api/v1/reconciliation/runs",
        json={
            "recon_type": "PARTNER_VS_INTERNAL_PRODUCTION",
            "period_start": TARGET_DAY,
            "period_end": TARGET_DAY,
            "partner_code": "ACW",
            "facility_code": "FAC-04",
        },
    ).json()
    assert float(recon["reconciliation_pct"]) == 100.0, recon
    api.post(
        f"/api/v1/incidents/{ticket}/evidence",
        json={"evidence_type": "RECONCILIATION_RUN", "reference": recon["run_uid"], "title": "Post-fix reconciliation"},
    )

    # 7. RCA: ResolveIQ draft (human-confirmed), completed by the analyst, approved by an administrator.
    uid = investigation["investigation_uid"]
    draft = api.post(f"/api/v1/resolveiq/investigations/{uid}/save-rca-draft", json={"confirm": True})
    assert draft.status_code == 200, draft.text
    doc = api.get(f"/api/v1/incidents/{ticket}/rca").json()["rca"]["document"]
    doc["evidence"].append({"ref": recon["run_uid"], "description": "FAC-04 reconciles at 100% after reprocessing"})
    doc["findings"] = [
        {
            "statement": f"Run {s3_run} rejected every record because three columns were renamed",
            "verification": "CONFIRMED",
            "evidence_refs": [doc["evidence"][0]["ref"]],
        },
    ]
    doc["root_cause"] = "Altamira deployed MES export v3 (renamed columns, new date format) without notice."
    doc["root_cause_status"] = "CONFIRMED"
    doc["root_cause_category"] = "PARTNER_CHANGE"
    doc["resolution"] = "Schema v3 approved; quarantined records reprocessed; reconciliation at 100%."
    doc["timeline"] = doc["timeline"] or [{"at": "2026-11-30T08:52:00Z", "description": "Partner query raised"}]
    saved = api.put(f"/api/v1/incidents/{ticket}/rca", json=doc)
    assert saved.status_code == 200, saved.text
    assert saved.json()["approval_problems"] == [], saved.json()["approval_problems"]
    api.post(f"/api/v1/incidents/{ticket}/rca/status", json={"status": "IN_REVIEW"})
    rca = api.post(f"/api/v1/incidents/{ticket}/rca/status", user="admin", json={"status": "APPROVED"})
    assert rca.json()["rca"]["status"] == "APPROVED", rca.text

    # 8. Resolve (human), tell the partner, close.
    api.post(
        f"/api/v1/incidents/{ticket}/notes",
        json={"note": "Your v3 export is now accepted and the 29 Nov data is complete.", "is_internal": False},
    )
    resolved = api.post(
        f"/api/v1/incidents/{ticket}/transition",
        json={
            "to_status": "RESOLVED",
            "resolution_code": "CONFIGURATION_CHANGE",
            "resolution_notes": "New partner schema approved and records reprocessed.",
        },
    ).json()
    assert resolved["status"] == "RESOLVED"
    partner_view = api.get(f"/api/v1/incidents/{ticket}", user="partner.acw").json()
    assert partner_view["status"] == "RESOLVED"
    assert any("now accepted" in (a["note"] or "") for a in partner_view["activities"])
    closed = api.post(f"/api/v1/incidents/{ticket}/transition", json={"to_status": "CLOSED"}).json()
    assert closed["status"] == "CLOSED"

    # 9. The audit trail records the journey.
    actions = {a["action"] for a in api.get("/api/v1/audit/logs?limit=1000", user="admin").json()}
    for expected in (
        "partnersync.schema.approve",
        "partnersync.dlq.bulk_reprocess",
        "ticket.transition",
        "rca.status",
        "resolveiq.investigate",
    ):
        assert any(a.startswith(expected) for a in actions), (expected, sorted(actions)[:80])
