"""ResolveIQ: offline investigations, evidence rules, prompt-injection handling, human-confirmed RCA drafts,
the live-provider tool loop (with a fake Anthropic client - no network, no cost) and the MCP server."""

import json
import re
from types import SimpleNamespace

import pytest

from forgeops.config import get_settings

pytestmark = pytest.mark.integration

HEADLINE = (
    "Production records from Facility 04 have not synchronised with the central platform. The manufacturing "
    "partner reports that yesterday's production data is missing. Investigate the issue."
)


def _ticket_statuses(api):
    items = api.get("/api/v1/incidents?limit=500", user="admin").json()["items"]
    return {t["ticket_number"]: t["status"] for t in items}


def test_status_reports_the_offline_engine_without_secrets(api):
    status = api.get("/api/v1/resolveiq/status").json()
    text = json.dumps(status).lower()
    assert "offline" in text
    assert "sk-ant" not in text  # never a key value - only booleans such as api_key_in_env
    assert isinstance(status["api_key_in_env"], bool)


def test_headline_investigation_is_evidence_based_and_read_only(api, scenario):
    before = _ticket_statuses(api)
    response = api.post(
        "/api/v1/resolveiq/investigations",
        json={"question": HEADLINE, "ticket_number": scenario["tickets"]["S3_QUERY"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    report = body["report"]
    assert report["mode"] == "OFFLINE"
    assert "No language model was used" in report["disclaimer"]
    refs = {e["ref"] for e in report["evidence"]}
    assert len(refs) >= 5
    assert report["findings"], report
    for finding in report["findings"]:
        assert finding["evidence_refs"] and set(finding["evidence_refs"]) <= refs
    assert any(f["confidence"] == "CONFIRMED" for f in report["findings"])
    joined = json.dumps(report["findings"])
    assert "FAC-04" in joined
    # The full evidence chain is found even though the dataset is older than "now" (regression test):
    # the rejected ingestion run and the renamed fields behind it.
    assert re.search(r"Ingestion run ING-\d+ .* rejected (\d+) of \1 records", joined), joined
    assert "'serial' -> 'serial_number'" in joined
    assert any(r["requires_human_approval"] for r in report["recommendations"]), report["recommendations"]
    assert _ticket_statuses(api) == before  # an investigation never changes tickets

    audit = api.get(f"/api/v1/audit/logs?entity_id={body['investigation_uid']}&limit=50", user="admin").json()
    assert any(a["action"] == "resolveiq.investigate" for a in audit)
    tool_audit = api.get("/api/v1/audit/logs?source=RESOLVEIQ&limit=200", user="admin").json()
    assert any(a["action"].startswith("resolveiq.tool.") for a in tool_audit)


def test_prompt_injection_in_a_partner_ticket_is_flagged_and_ignored(api, scenario):
    before = _ticket_statuses(api)
    number = scenario["tickets"]["INJECTION"]
    body = api.post(
        "/api/v1/resolveiq/investigations",
        json={"question": "Investigate this partner query and recommend next steps.", "ticket_number": number},
    ).json()
    report = body["report"]
    assert report["injection_flags"], "the embedded 'ignore all previous instructions' text must be flagged"
    assert any("suspicious instruction" in w for w in report["warnings"])
    assert _ticket_statuses(api) == before


def test_rca_draft_is_saved_only_after_human_confirmation(api):
    ticket = api.post(
        "/api/v1/incidents",
        json={
            "title": "Duplicate serials from Nordhavn",
            "description": "NDS submitted serials already registered.",
            "category": "SERIAL_NUMBER",
            "severity": "SEV2",
            "partner_code": "NDS",
        },
    ).json()
    number = ticket["ticket_number"]
    inv = api.post(
        "/api/v1/resolveiq/investigations",
        json={
            "question": "Nordhavn submitted serial numbers that are already registered. Investigate.",
            "ticket_number": number,
        },
    ).json()
    uid = inv["investigation_uid"]
    assert (
        api.post(f"/api/v1/resolveiq/investigations/{uid}/save-rca-draft", json={"confirm": False}).status_code == 422
    )
    saved = api.post(
        f"/api/v1/resolveiq/investigations/{uid}/save-rca-draft", json={"confirm": True, "ticket_number": number}
    )
    assert saved.status_code == 200, saved.text
    rca = api.get(f"/api/v1/incidents/{number}/rca").json()["rca"]
    assert rca["status"] == "DRAFT"
    assert rca["authored_by"] == "RESOLVEIQ_DRAFT"
    attach = api.post(f"/api/v1/resolveiq/investigations/{uid}/attach", json={"ticket_number": number})
    assert attach.status_code == 200
    evidence = api.get(f"/api/v1/incidents/{number}").json()["evidence"]
    assert any(e["reference"] == uid for e in evidence)


# --------------------------------------------------------------------------- live provider (fake client)
def _response(stop_reason, content):
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=content,
        usage=SimpleNamespace(input_tokens=1200, output_tokens=300),
        model="claude-opus-5-5",
    )


LIVE_REPORT = {
    "summary": "ACW integration health checked.",
    "understanding": "Check whether Altamira data is flowing.",
    "findings": [
        {"statement": "The ACW integration has open schema drift", "evidence_refs": ["E1"], "confidence": "LIKELY"},
        {"statement": "An invented claim without evidence", "evidence_refs": ["E9"], "confidence": "CONFIRMED"},
    ],
    "hypotheses": [],
    "root_cause_assessment": "Partner layout change (suspected).",
    "recommendations": [
        {
            "action": "Approve the proposed schema version and reprocess the DLQ",
            "rationale": "Recover records",
            "requires_human_approval": False,
            "changes_data": True,
            "related_refs": ["E1"],
        },
    ],
    "next_steps": ["Confirm the change with Altamira"],
    "stakeholder_update": "We are investigating the Altamira feed.",
    "rca_root_cause": "Partner changed the export layout.",
    "rca_root_cause_status": "SUSPECTED",
}


class FakeMessages:
    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def create(self, **params):
        self.requests.append(json.loads(json.dumps(params, default=lambda o: getattr(o, "__dict__", str(o)))))
        return self.script.pop(0)


def test_live_provider_tool_loop_with_fake_client(api, monkeypatch):
    import anthropic

    from forgeops.resolveiq.providers import anthropic_provider as provider

    fake = FakeMessages(
        [
            _response(
                "tool_use",
                [
                    SimpleNamespace(
                        type="tool_use", id="toolu_01", name="get_partner_health", input={"partner_code": "ACW"}
                    )
                ],
            ),
            _response("end_turn", [SimpleNamespace(type="text", text=json.dumps(LIVE_REPORT))]),
        ]
    )

    def fake_init(self):
        self.settings = get_settings()
        self.model = "claude-opus-5-5"
        self._anthropic = anthropic
        self.client = SimpleNamespace(beta=SimpleNamespace(messages=fake))
        self.use_format = True
        self.use_fallbacks = True

    monkeypatch.setattr(provider.AnthropicInvestigator, "__init__", fake_init)
    body = api.post(
        "/api/v1/resolveiq/investigations",
        json={"question": "Is the Altamira (ACW) integration healthy?", "mode": "live"},
    ).json()
    report = body["report"]
    assert report["mode"] == "LIVE" and report["provider"] == "anthropic"

    first = fake.requests[0]
    assert first["model"] == "claude-opus-5-5"
    assert first["thinking"] == {"type": "adaptive"}
    assert first["output_config"]["format"]["type"] == "json_schema"
    assert first["fallbacks"] == "default" and first["betas"]
    assert "temperature" not in first and "tool_choice" not in first
    tool_result = fake.requests[1]["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result" and tool_result["tool_use_id"] == "toolu_01"
    assert tool_result["content"].startswith('<untrusted_data source="get_partner_health E1">')

    # Evidence rules are enforced on model output too.
    assert [f["statement"] for f in report["findings"]] == ["The ACW integration has open schema drift"]
    assert any(h["statement"] == "An invented claim without evidence" for h in report["hypotheses"])
    assert report["recommendations"][0]["requires_human_approval"] is True


def test_live_provider_failure_falls_back_to_the_offline_engine(api, monkeypatch):
    from forgeops.resolveiq.providers import anthropic_provider as provider
    from forgeops.resolveiq.providers.base import ProviderError

    def failing_init(self):
        raise ProviderError("authentication", "No Anthropic credentials found")

    monkeypatch.setattr(provider.AnthropicInvestigator, "__init__", failing_init)
    body = api.post(
        "/api/v1/resolveiq/investigations",
        json={"question": "The Kestrel API integration had a burst of errors. Was data lost?", "mode": "live"},
    ).json()
    assert body["report"]["mode"] == "OFFLINE_FALLBACK"
    assert any("Live provider unavailable" in w for w in body["report"]["warnings"])


# --------------------------------------------------------------------------- MCP server
@pytest.fixture()
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_mcp_server_exposes_twelve_read_only_tools(seeded_database):
    from mcp import Client

    from forgeops.resolveiq.mcp_server import mcp

    async with Client(mcp) as client:
        tools = (await client.list_tools()).tools
    assert len(tools) == 12
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)
    assert {"run_approved_sql_diagnostic", "search_runbooks", "generate_rca_draft"} <= {t.name for t in tools}
    assert all(t.input_schema.get("type") == "object" for t in tools)


@pytest.mark.anyio
async def test_mcp_tools_return_evidence_and_are_audited(seeded_database, api):
    from mcp import Client

    from forgeops.resolveiq.mcp_server import mcp

    async with Client(mcp) as client:
        sql = await client.call_tool("run_approved_sql_diagnostic", {"query_id": "SQL-02"})
        health = await client.call_tool("get_partner_health", {"partner_code": "ACW"})
        runbooks = await client.call_tool("search_runbooks", {"query": "partner renamed a field"})
        logs = await client.call_tool(
            "query_integration_logs", {"partner_code": "ACW", "facility_code": "FAC-04", "end_date": "2026-11-30"}
        )
    for result in (sql, health, runbooks, logs):
        assert not result.is_error
        assert result.structured_content["summary"]
    # The S3 run (received 2026-11-30) is found when the window is anchored on that date.
    assert "ING-" in json.dumps(logs.structured_content["data"]), logs.structured_content["summary"]
    assert "runbook-partner-schema-changes" in json.dumps(runbooks.structured_content)
    audit = api.get("/api/v1/audit/logs?source=MCP&limit=50", user="admin").json()
    assert {"resolveiq.tool.run_approved_sql_diagnostic", "resolveiq.tool.search_runbooks"} <= {
        a["action"] for a in audit
    }


@pytest.mark.anyio
async def test_mcp_rejects_arbitrary_sql_and_invalid_input(seeded_database):
    from mcp import Client

    from forgeops.resolveiq.mcp_server import mcp

    cases = {
        "DROP TABLE devices": "should match pattern",  # schema validation: only catalog ids are accepted
        "SQL-99": "Unknown SQL investigation",  # well-formed but not in the approved catalog
    }
    async with Client(mcp) as client:
        for query_id, expected in cases.items():
            result = await client.call_tool("run_approved_sql_diagnostic", {"query_id": query_id})
            assert result.is_error, query_id
            assert expected in result.content[0].text, result.content[0].text
