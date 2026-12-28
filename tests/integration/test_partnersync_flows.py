"""PartnerSync: file uploads and idempotency, schema drift, partner REST push, signed webhooks, REST polling
with failure injection, the dead-letter queue, reconciliation, data quality and integration monitoring."""

import json
from datetime import date, timedelta

import pytest

from forgeops.partnersync import partner_formats as fmt
from forgeops.partnersync.credentials import partner_api_key, sign_webhook

pytestmark = pytest.mark.integration

ANCHOR = date(2026, 11, 30)


def _live_events(partner: str, n: int, facility: str | None = None):
    """Realistic events for new devices in an open batch (nothing is written)."""
    from forgeops.db.session import app_session
    from forgeops.partnersync.simulator import generate_live_devices

    with app_session() as session:
        events, batch = generate_live_devices(session, partner, n, facility_code=facility)
        session.rollback()
    assert events, f"no open {partner} batch with capacity"
    return events, batch


def _upload(api, partner: str, filename: str, content: bytes, user="analyst"):
    return api.post(
        "/api/v1/partnersync/uploads",
        user=user,
        files={"file": (filename, content, "text/csv" if filename.endswith(".csv") else "application/json")},
        data={"partner_code": partner},
    )


def test_csv_upload_is_validated_ingested_and_idempotent(api):
    events, batch = _live_events("ACW", 2, facility="FAC-03")
    content = fmt.to_csv([fmt.acw_event_v2(e, -360) for e in events], fmt.ACW_EVENT_V2_HEADER)

    first = _upload(api, "ACW", "ACW_FAC-03_test_events.csv", content)
    assert first.status_code == 200, first.text
    outcome = first.json()
    assert outcome["status"] == "COMPLETED", outcome
    assert outcome["accepted"] == len(events) and outcome["rejected"] == 0

    again = _upload(api, "ACW", "ACW_FAC-03_test_events_copy.csv", content)  # same bytes, new name
    assert again.status_code == 200
    assert again.json()["status"] == "DUPLICATE"
    assert again.json()["accepted"] == 0

    trace = api.get(f"/api/v1/manufacturing/devices/{events[0]['serial_number']}")
    assert trace.status_code == 200
    assert batch.batch_number in trace.text


def test_renamed_column_is_quarantined_and_reported_as_drift(api):
    events, _ = _live_events("ACW", 1, facility="FAC-03")
    rows = [fmt.acw_event_v2(e, -360) for e in events]
    for row in rows:
        row["test_result"] = row.pop("result")
    header = [("test_result" if h == "result" else h) for h in fmt.ACW_EVENT_V2_HEADER]
    response = _upload(api, "ACW", "ACW_FAC-03_renamed_events.csv", fmt.to_csv(rows, header))
    outcome = response.json()
    assert outcome["accepted"] == 0 and outcome["rejected"] == len(rows)
    assert len(outcome["dlq_uids"]) == len(rows)
    drift = api.get(f"/api/v1/partnersync/schema-drift?run_uid={outcome['run_uid']}").json()
    items = drift["items"] if isinstance(drift, dict) else drift
    assert any("test_result" in json.dumps(item) for item in items), items

    # Analysts may draft a version from the drift; only administrators approve or reject it. A rejected
    # proposal leaves the active version untouched (and keeps its version number).
    def draft():
        response = api.post(
            "/api/v1/partnersync/schemas/from-drift", json={"run_uid": outcome["run_uid"], "partner_code": "ACW"}
        )
        assert response.status_code in (200, 201), response.text
        assert response.json()["status"] == "PROPOSED"
        return response.json()

    first = draft()
    url = f"/api/v1/partnersync/schemas/{first['id']}/reject"
    assert api.post(url, json={"note": "analyst cannot decide"}).status_code == 403
    assert api.post(url, user="admin", json={"note": "test"}).json()["status"] == "REJECTED"
    second = draft()  # a new proposal after a rejection gets the next version number
    assert float(second["version"]) > float(first["version"])
    api.post(f"/api/v1/partnersync/schemas/{second['id']}/reject", user="admin", json={"note": "test"})


def test_partner_rest_push_requires_the_partner_api_key(api):
    events, _ = _live_events("KAG", 1)
    body = {"record_type": "PRODUCTION_EVENT", "records": [fmt.kag_event(e) for e in events]}
    url = "/api/v1/partnersync/partners/KAG/records"
    assert api.post(url, user=None, json=body).status_code == 401
    wrong = api.post(url, user=None, json=body, headers={"X-Partner-Api-Key": partner_api_key("ACW")})
    assert wrong.status_code == 401
    ok = api.post(url, user=None, json=body, headers={"X-Partner-Api-Key": partner_api_key("KAG")})
    assert ok.status_code == 200, ok.text
    assert ok.json()["accepted"] == len(events)


def test_signed_webhooks_are_verified_and_deduplicated(api):
    events, _ = _live_events("NDS", 1)
    envelope = fmt.nds_envelope(
        "wh_test_0001", "production.event", [fmt.nds_event(e) for e in events], events[-1]["event_timestamp"]
    )
    body = json.dumps(envelope).encode()
    url = "/api/v1/partnersync/webhooks/NDS"

    forged = api.post(url, user=None, content=body, headers={"X-ForgeOps-Signature": "t=1,v1=deadbeef"})
    assert forged.status_code == 401
    good = api.post(url, user=None, content=body, headers={"X-ForgeOps-Signature": sign_webhook("NDS", body)})
    assert good.status_code == 200, good.text
    assert good.json()["accepted"] == len(events)
    replay = api.post(url, user=None, content=body, headers={"X-ForgeOps-Signature": sign_webhook("NDS", body)})
    assert replay.status_code == 200
    assert replay.json()["accepted"] == 0


def test_stream_messages_are_queued_and_processed(api):
    response = api.post("/api/v1/partnersync/stream/SPA/simulate", json={"devices": 2, "process": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("events", 0) > 0 or "nothing to stream" in body.get("message", "")


def test_rest_poll_outage_dead_letters_pages_and_recovers(api, seeded_database):
    from forgeops.db.session import app_session
    from forgeops.partnersync.connectors import pull_rest_events
    from forgeops.partnersync.simulator import update_config
    from forgeops.security.rbac import SYSTEM_PRINCIPAL

    update_config("KAG", outage=True)
    with app_session() as session:
        failed = pull_rest_events(session, SYSTEM_PRINCIPAL, "KAG", max_pages=1, sleep=lambda _s: None)
        session.commit()
    assert failed.failed_pages == 1
    assert failed.retries >= 1  # exponential backoff retries happened before giving up
    assert failed.dlq_uids, "exhausted page must be dead-lettered for replay"
    entry = api.get(f"/api/v1/partnersync/dlq/{failed.dlq_uids[0]}").json()
    assert entry["failure_category"] == "FETCH_FAILURE"
    assert entry["error_code"] == "HTTP_503"
    assert entry["is_retryable"] is True

    update_config("KAG", outage=False)
    replay = api.post(f"/api/v1/partnersync/dlq/{failed.dlq_uids[0]}/reprocess", json={"note": "partner recovered"})
    assert replay.status_code == 200, replay.text
    assert api.get(f"/api/v1/partnersync/dlq/{failed.dlq_uids[0]}").json()["status"] == "REPROCESSED"


def test_dead_letter_reprocess_correction_and_discard_rules(api):
    """SPA records that arrived without the mandatory partner identifier (DQ-004 scenario)."""
    items = api.get("/api/v1/partnersync/dlq?error_code=MISSING_PARTNER_IDENTIFIER&status=OPEN").json()["items"]
    assert len(items) >= 2, items
    first, second = items[0]["dlq_uid"], items[1]["dlq_uid"]

    # Replaying an invalid record unchanged fails again: it is never silently accepted.
    entry = api.get(f"/api/v1/partnersync/dlq/{first}").json()
    assert api.post(f"/api/v1/partnersync/dlq/{first}/reprocess", json={}).status_code == 200
    after = api.get(f"/api/v1/partnersync/dlq/{first}").json()
    assert after["status"] in ("OPEN", "RETRY_SCHEDULED")
    assert after["attempts"] == entry["attempts"] + 1

    # An approved correction (partner confirmed the identifier) is replayed through full validation.
    corrected = {**entry["payload"], "partner": "SPA"}
    fixed = api.post(
        f"/api/v1/partnersync/dlq/{first}/reprocess",
        json={"corrected_payload": corrected, "note": "Partner confirmed the records are theirs"},
    )
    assert fixed.status_code == 200, fixed.text
    assert api.get(f"/api/v1/partnersync/dlq/{first}").json()["status"] == "REPROCESSED"
    assert api.post(f"/api/v1/partnersync/dlq/{first}/reprocess", json={}).status_code == 409  # already done

    # Discarding needs a real reason, and the entry is kept (status DISCARDED) for the audit trail.
    assert api.post(f"/api/v1/partnersync/dlq/{second}/discard", json={"reason": "no"}).status_code == 422
    discarded = api.post(f"/api/v1/partnersync/dlq/{second}/discard", json={"reason": "Test record, not real data"})
    assert discarded.status_code == 200
    assert api.get(f"/api/v1/partnersync/dlq/{second}").json()["status"] == "DISCARDED"

    audit = api.get(f"/api/v1/audit/logs?entity_id={first}&limit=20", user="admin").json()
    assert any("corrected" in json.dumps(a["details"]).lower() or "hash" in json.dumps(a["details"]) for a in audit)


def test_bulk_reprocess_needs_a_filter(api):
    assert api.post("/api/v1/partnersync/dlq/reprocess-batch", json={}).status_code == 422


@pytest.mark.parametrize(
    "recon_type",
    [
        "PARTNER_VS_INTERNAL_PRODUCTION",
        "SERIAL_MANIFEST_VS_REGISTRY",
        "PRODUCTION_VS_SHIPMENT",
        "EXPECTED_VS_RECEIVED_EVENTS",
    ],
)
def test_reconciliation_runs(api, recon_type):
    body = {
        "recon_type": recon_type,
        "period_start": (ANCHOR - timedelta(days=7)).isoformat(),
        "period_end": (ANCHOR - timedelta(days=1)).isoformat(),
    }
    response = api.post("/api/v1/reconciliation/runs", json=body)
    assert response.status_code in (200, 201), response.text
    run = response.json()
    assert 0 <= float(run["reconciliation_pct"]) <= 100
    detail = api.get(f"/api/v1/reconciliation/runs/{run['run_uid']}").json()
    assert detail["run_uid"] == run["run_uid"]
    if float(run["reconciliation_pct"]) < 100:
        assert detail["items"], "a reconciliation below 100% must list its exceptions"


def test_shipment_reconciliation_finds_the_over_shipment(api, scenario):
    body = {
        "recon_type": "PRODUCTION_VS_SHIPMENT",
        "period_start": (ANCHOR - timedelta(days=7)).isoformat(),
        "period_end": ANCHOR.isoformat(),
    }
    run = api.post("/api/v1/reconciliation/runs", json=body).json()
    detail = api.get(f"/api/v1/reconciliation/runs/{run['run_uid']}").json()
    assert any(item["outcome"] == "MISMATCHED" for item in detail["items"]), detail["items"]


def test_reconciliation_period_is_bounded(api):
    body = {"recon_type": "PRODUCTION_VS_SHIPMENT", "period_start": "2026-01-01", "period_end": "2026-11-30"}
    assert api.post("/api/v1/reconciliation/runs", json=body).status_code == 422


def test_data_quality_run_does_not_duplicate_findings(api):
    def open_findings():
        return api.get("/api/v1/data-quality/findings?limit=1000").json()["total"]

    first = api.post("/api/v1/data-quality/runs", json={})
    assert first.status_code == 200, first.text
    before = open_findings()
    second = api.post("/api/v1/data-quality/runs", json={})
    assert second.status_code == 200
    assert open_findings() == before  # same problems -> same findings (fingerprints), no duplicates


def test_finding_triage_lifecycle(api):
    finding = api.get("/api/v1/data-quality/findings?status=OPEN&limit=1").json()["items"][0]
    number = finding["finding_number"]
    ack = api.patch(f"/api/v1/data-quality/findings/{number}", json={"status": "ACKNOWLEDGED", "note": "Looking"})
    assert ack.status_code == 200, ack.text
    assert ack.json()["status"] == "ACKNOWLEDGED"
    verified = api.post(f"/api/v1/data-quality/findings/{number}/verify")
    assert verified.status_code == 200, verified.text


def test_integration_health_covers_every_integration(api):
    integrations = api.get("/api/v1/partnersync/integrations").json()
    items = integrations["items"] if isinstance(integrations, dict) else integrations
    codes = {i["integration_code"] for i in items}
    assert codes == {"KAG-REST-PULL", "ACW-CSV-BATCH", "NDS-WEBHOOK", "SPA-EVENT-STREAM", "SPA-JSON-UPLOAD"}
    assert all(i["health"] in {"HEALTHY", "DEGRADED", "STALE", "DOWN", "UNKNOWN"} for i in items)
    assert all(i["health_reasons"] for i in items)  # every status explains itself
    series = api.get("/api/v1/partnersync/integrations/KAG-REST-PULL/timeseries").json()
    assert series
