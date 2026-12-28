"""SQL Investigation Lab (every catalog query executes), ad-hoc SQL safety, knowledge-base search and the
generated documentation references."""

import pytest

from forgeops.sqllab.catalog import CATALOG

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("query_id", [q.id for q in CATALOG])
def test_every_catalog_investigation_executes_on_the_read_only_role(api, query_id):
    response = api.post(f"/api/v1/sqllab/queries/{query_id}/execute", json={"parameters": {}})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["columns"], f"{query_id} returned no columns"
    assert result["run_uid"].startswith("SQLR-")
    assert result["duration_ms"] >= 0


def test_explain_analyze_comparison_returns_plans(api):
    for query_id in ("SQL-24", "SQL-25"):
        result = api.post(f"/api/v1/sqllab/queries/{query_id}/execute", json={"parameters": {}, "explain": True})
        assert result.status_code == 200, result.text
        assert result.json()["plan"], query_id
        assert result.json()["plan_summary"]


def test_parameters_are_validated(api):
    response = api.post(
        "/api/v1/sqllab/queries/SQL-02/execute",
        json={"parameters": {"start_date": "2026-01-01", "end_date": "2026-11-30"}},
    )
    assert response.status_code == 422  # ranges are capped to protect the database


def test_ops_viewer_can_run_catalog_queries_but_not_ad_hoc_sql(api):
    assert (
        api.post("/api/v1/sqllab/queries/SQL-01/execute", user="ops.viewer", json={"parameters": {}}).status_code == 200
    )
    assert api.post("/api/v1/sqllab/adhoc", user="ops.viewer", json={"sql": "SELECT 1"}).status_code == 403


def test_ad_hoc_select_returns_rows_and_is_capped(api):
    ok = api.post("/api/v1/sqllab/adhoc", json={"sql": "SELECT facility_code, city FROM facilities ORDER BY 1"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["columns"] == ["facility_code", "city"]
    big = api.post("/api/v1/sqllab/adhoc", json={"sql": "SELECT g FROM generate_series(1, 100000) AS g"}).json()
    assert big["truncated"] is True
    assert len(big["rows"]) < 100000


def test_ad_hoc_writes_are_rejected_and_logged(api):
    rejected = api.post("/api/v1/sqllab/adhoc", json={"sql": "DELETE FROM audit_logs"})
    assert rejected.status_code == 422
    runs = api.get("/api/v1/sqllab/runs?limit=20").json()
    assert any(r["status"] == "REJECTED" and "DELETE" in (r.get("sql_text") or r.get("sql") or "") for r in runs)


def test_database_permissions_back_up_the_guard(api):
    """Even a syntactically harmless SELECT cannot read credential columns: the role has no grant."""
    response = api.post("/api/v1/sqllab/adhoc", json={"sql": "SELECT username, password_hash FROM users"})
    assert response.status_code in (400, 403, 422), response.text
    assert "permission denied" in response.text.lower()
    assert "$argon2" not in response.text


def test_knowledge_base_search_finds_the_right_runbook(api):
    results = api.get("/api/v1/kb/articles?q=partner renamed a field in the export").json()
    items = results["items"] if isinstance(results, dict) else results
    assert items[0]["slug"] == "runbook-partner-schema-changes"
    article = api.get(f"/api/v1/kb/articles/{items[0]['slug']}").json()
    assert "Do not" in article["content"]


def test_generated_reference_documents_are_up_to_date():
    from forgeops.docsgen import render

    for path, expected in render("all").items():
        assert path.exists(), f"{path} missing - run: python -m forgeops.cli docs all"
        assert path.read_text(encoding="utf-8") == expected, (
            f"{path.name} is out of date - run: python -m forgeops.cli docs all"
        )
