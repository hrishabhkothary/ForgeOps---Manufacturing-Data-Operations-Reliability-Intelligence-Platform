"""Authentication, role-based access control, partner data scoping, audit trail and error envelopes."""

import uuid

import pytest

from forgeops.config import get_settings

pytestmark = pytest.mark.integration


def _login(api, username, password):
    return api.client.post("/api/v1/auth/login", data={"username": username, "password": password})


def test_login_returns_token_and_identity(api):
    response = _login(api, "analyst", get_settings().demo_user_password.get_secret_value())
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["username"] == "analyst"
    me = api.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}).json()
    assert me["role"] == "TECHNICAL_ANALYST"
    assert "incidents:write" in me["permissions"]
    assert "audit:read" not in me["permissions"]


def test_failed_login_does_not_reveal_whether_the_user_exists(api):
    wrong_password = _login(api, "analyst", "Wrong-Password-123")
    unknown_user = _login(api, "nobody.here", "Wrong-Password-123")
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json()["error"]["message"] == unknown_user.json()["error"]["message"]


def test_repeated_failures_lock_the_account_until_an_admin_unlocks_it(api):
    username = f"lock.{uuid.uuid4().hex[:8]}"
    password = "Temp-Passw0rd-xyz"
    created = api.post(
        "/api/v1/admin/users",
        user="admin",
        json={
            "username": username,
            "full_name": "Lockout Test",
            "email": f"{username}@example.com",
            "role": "OPERATIONS_VIEWER",
            "password": password,
        },
    )
    assert created.status_code in (200, 201), created.text
    for _ in range(get_settings().max_failed_logins):
        assert _login(api, username, "Not-The-Password-1").status_code == 401
    locked = _login(api, username, password)  # even the correct password is refused while locked
    assert locked.status_code == 401
    assert locked.json()["error"]["code"] == "account_locked"
    assert api.patch(f"/api/v1/admin/users/{username}", user="admin", json={"unlock": True}).status_code == 200
    assert _login(api, username, password).status_code == 200


def test_logout_revokes_the_token(api):
    token = _login(api, "ops.viewer", get_settings().demo_user_password.get_secret_value()).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert api.client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert api.client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    assert api.client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_requests_without_a_token_are_rejected(api):
    response = api.get("/api/v1/incidents", user=None)
    assert response.status_code == 401
    assert response.json()["error"]["code"]


@pytest.mark.parametrize(
    ("user", "method", "path", "body"),
    [
        ("ops.viewer", "POST", "/api/v1/incidents", {"title": "Viewer ticket", "description": "Should not work"}),
        ("ops.viewer", "POST", "/api/v1/partnersync/pull/KAG", {"max_pages": 1}),
        ("ops.viewer", "POST", "/api/v1/sqllab/adhoc", {"sql": "SELECT 1"}),
        ("ops.viewer", "POST", "/api/v1/data-quality/runs", {}),
        ("analyst", "GET", "/api/v1/audit/logs", None),
        ("analyst", "GET", "/api/v1/admin/users", None),
        ("ops.viewer", "PUT", "/api/v1/partnersync/simulator", {"outage": True}),
        ("analyst", "POST", "/api/v1/partnersync/schemas/1/approve", {}),
        ("partner.acw", "POST", "/api/v1/resolveiq/investigations", {"question": "What happened to our data?"}),
        ("partner.acw", "GET", "/api/v1/sqllab/queries", None),
        ("partner.acw", "POST", "/api/v1/partnersync/dlq/reprocess-batch", {"partner_code": "ACW"}),
        (
            "partner.acw",
            "POST",
            "/api/v1/reconciliation/runs",
            {"recon_type": "PRODUCTION_VS_SHIPMENT", "period_start": "2026-11-20", "period_end": "2026-11-29"},
        ),
    ],
)
def test_role_restrictions(api, user, method, path, body):
    response = api.request(method, path, user=user, json=body)
    assert response.status_code == 403, response.text
    assert response.json()["error"]["details"]["required_permission"]


def test_partner_viewer_only_sees_its_own_partner(api):
    tickets = api.get("/api/v1/incidents?limit=500", user="partner.acw").json()["items"]
    assert tickets
    assert {t["partner_code"] for t in tickets} == {"ACW"}
    other = api.get("/api/v1/incidents?limit=500&partner_code=NDS", user="analyst").json()["items"][0]
    assert api.get(f"/api/v1/incidents/{other['ticket_number']}", user="partner.acw").status_code == 404
    partners = api.get("/api/v1/manufacturing/partners", user="partner.acw").json()
    assert [p["partner_code"] for p in partners] == ["ACW"]
    # Partners may inspect their own rejected records (to fix their feed), never another partner's.
    dlq = api.get("/api/v1/partnersync/dlq?limit=1000", user="partner.acw").json()
    assert {item["partner_code"] for item in dlq["items"]} <= {"ACW"}
    assert {row["partner"] for row in dlq["summary"]} <= {"ACW"}
    assert api.get("/api/v1/partnersync/dlq?partner_code=NDS", user="partner.acw").json()["items"] == []


def test_denied_access_is_audited(api):
    api.get("/api/v1/audit/logs", user="analyst")
    logs = api.get("/api/v1/audit/logs?action=authz.denied&limit=20", user="admin").json()
    entries = logs["items"] if isinstance(logs, dict) else logs
    assert any(e["outcome"] == "DENIED" and e["actor_username"] == "analyst" for e in entries)


def test_error_envelope_has_no_internal_details(api):
    response = api.get("/api/v1/incidents/FOPS-INC-999999")
    assert response.status_code == 404
    error = response.json()["error"]
    assert set(error) >= {"code", "message", "request_id"}
    assert "Traceback" not in response.text
    assert response.headers.get("X-Request-ID")


def test_validation_errors_use_the_same_envelope(api):
    response = api.post("/api/v1/incidents", json={"title": "x"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "request_validation_failed"
    assert error["details"]["problems"]


def test_security_headers_are_set(api):
    response = api.get("/api/v1/health", user=None)
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "X-Frame-Options" in response.headers
