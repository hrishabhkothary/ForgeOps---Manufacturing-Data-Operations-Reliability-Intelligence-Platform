"""Pure business rules: integration health, reconciliation outcomes, ticket lifecycle, RCA approval,
CSV parsing and the integrity of the SQL investigation catalog."""

from datetime import UTC, datetime

import pytest

from forgeops.core.incidents import ALLOWED_TRANSITIONS, can_transition
from forgeops.core.rca import (
    EvidenceItem,
    PreventiveAction,
    RcaDocument,
    RcaFinding,
    TimelineEntry,
    approval_problems,
)
from forgeops.db.enums import FindingVerification, ReconOutcome, RootCauseStatus, TicketStatus
from forgeops.partnersync.monitoring import HealthInputs, classify_health
from forgeops.partnersync.parsers import MalformedRow, parse_csv, parse_json_records, record_hash
from forgeops.partnersync.reconciliation import classify_quantity
from forgeops.sqllab.catalog import CATALOG, CATALOG_BY_ID, load_sql

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- integration health
@pytest.mark.parametrize(
    ("inputs", "status"),
    [
        (HealthInputs(), "UNKNOWN"),
        (HealthInputs(requests_window=100, minutes_since_success=5, expected_frequency_minutes=15), "HEALTHY"),
        (HealthInputs(requests_1h=10, errors_1h=6, requests_window=50, minutes_since_success=70), "DOWN"),
        (HealthInputs(requests_window=20, minutes_since_success=300, expected_frequency_minutes=15), "STALE"),
        (HealthInputs(requests_window=100, errors_window=15, minutes_since_success=1), "DEGRADED"),
        (HealthInputs(requests_window=10, minutes_since_success=1, p95_latency_ms=4500), "DEGRADED"),
        (HealthInputs(requests_window=10, minutes_since_success=1, open_drift=2), "DEGRADED"),
        (
            HealthInputs(requests_window=10, minutes_since_success=1, lag_p95_minutes=90, expected_latency_minutes=30),
            "DEGRADED",
        ),
    ],
)
def test_integration_health_classification(inputs, status):
    result = classify_health(inputs)
    assert result.status == status
    assert result.reasons  # every status explains itself


def test_worst_condition_wins_and_all_reasons_are_kept():
    result = classify_health(
        HealthInputs(
            requests_1h=10,
            errors_1h=9,
            requests_window=40,
            errors_window=20,
            minutes_since_success=2,
            p95_latency_ms=9000,
        )
    )
    assert result.status == "DOWN"
    assert len(result.reasons) == 3


# --------------------------------------------------------------------------- reconciliation
@pytest.mark.parametrize(
    ("partner", "internal", "outcome"),
    [
        (38, 38, ReconOutcome.MATCHED),
        (0, 0, ReconOutcome.MATCHED),
        (38, 0, ReconOutcome.MISSING_INTERNAL),
        (38, None, ReconOutcome.MISSING_INTERNAL),
        (None, 12, ReconOutcome.MISSING_PARTNER),
        (0, 12, ReconOutcome.MISSING_PARTNER),
        (40, 38, ReconOutcome.MISMATCHED),
    ],
)
def test_quantity_classification(partner, internal, outcome):
    assert classify_quantity(partner, internal) == outcome


def test_quantity_classification_needs_one_side():
    with pytest.raises(ValueError):
        classify_quantity(None, None)


# --------------------------------------------------------------------------- ticket lifecycle
def test_closed_is_terminal_and_resolution_can_be_reopened():
    assert ALLOWED_TRANSITIONS[TicketStatus.CLOSED] == frozenset()
    assert can_transition(TicketStatus.RESOLVED, TicketStatus.INVESTIGATING)
    assert can_transition(TicketStatus.RESOLVED, TicketStatus.CLOSED)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TicketStatus.NEW, TicketStatus.CLOSED),  # cannot close without resolving
        (TicketStatus.INVESTIGATING, TicketStatus.NEW),
        (TicketStatus.WAITING_FOR_PARTNER, TicketStatus.CLOSED),
        (TicketStatus.CLOSED, TicketStatus.INVESTIGATING),
    ],
)
def test_invalid_transitions(current, target):
    assert not can_transition(current, target)


def test_every_status_has_transition_rules():
    assert set(ALLOWED_TRANSITIONS) == set(TicketStatus)


# --------------------------------------------------------------------------- RCA approval rules
def _rca(**overrides) -> RcaDocument:
    base = dict(
        incident_summary="Facility 04 events rejected after an unannounced export layout change.",
        timeline=[TimelineEntry(at=datetime(2026, 11, 29, 8, 0, tzinfo=UTC), description="Partner reported gap")],
        evidence=[EvidenceItem(ref="ING-001093", description="Run rejected 266 of 266 records")],
        findings=[
            RcaFinding(
                statement="All records failed schema validation",
                verification=FindingVerification.CONFIRMED,
                evidence_refs=["ING-001093"],
            )
        ],
        root_cause="Partner changed the CSV layout (v3) without notice.",
        root_cause_status=RootCauseStatus.CONFIRMED,
        resolution="Schema v3 approved, 266 quarantined records reprocessed, reconciliation back to 100%.",
    )
    base.update(overrides)
    return RcaDocument(**base)


def test_complete_rca_has_no_approval_problems():
    assert approval_problems(_rca()) == []


def test_confirmed_root_cause_needs_confirmed_evidence_backed_finding():
    doc = _rca(findings=[RcaFinding(statement="Layout changed", verification=FindingVerification.SUSPECTED)])
    assert any("confirmed finding" in p for p in approval_problems(doc))


def test_findings_must_cite_known_evidence():
    doc = _rca(
        findings=[
            RcaFinding(statement="x happened", verification=FindingVerification.CONFIRMED, evidence_refs=["NOPE-1"])
        ]
    )
    assert any("unknown evidence" in p for p in approval_problems(doc))


def test_unproven_root_cause_needs_an_open_follow_up_action():
    doc = _rca(root_cause_status=RootCauseStatus.SUSPECTED)
    assert any("open follow-up action" in p for p in approval_problems(doc))
    doc.preventive_actions.append(PreventiveAction(action="Confirm the change with the partner", owner="analyst"))
    assert approval_problems(doc) == []


def test_empty_rca_lists_every_gap():
    problems = approval_problems(RcaDocument())
    assert "Resolution section is empty" in problems
    assert len(problems) >= 4


# --------------------------------------------------------------------------- parsers
def test_csv_parser_flags_malformed_rows_instead_of_failing():
    content = b"serial,stage,result\nHB2-000000001,ASSEMBLY,PASS\nHB2-000000002,ASSEMBLY\n"
    rows, header = parse_csv(content)
    assert header == ["serial", "stage", "result"]
    assert rows[0] == {"serial": "HB2-000000001", "stage": "ASSEMBLY", "result": "PASS"}
    assert isinstance(rows[1], MalformedRow)


def test_json_parser_accepts_lists_and_envelopes():
    assert len(parse_json_records(b'[{"a": 1}, {"a": 2}]')) == 2
    assert parse_json_records(b'{"records": [{"a": 1}]}') == [{"a": 1}]


def test_record_hash_is_key_order_independent():
    assert record_hash({"a": 1, "b": 2}) == record_hash({"b": 2, "a": 1})
    assert record_hash({"a": 1}) != record_hash({"a": 2})


# --------------------------------------------------------------------------- SQL catalog integrity
def test_catalog_has_at_least_twenty_unique_investigations():
    ids = [q.id for q in CATALOG]
    assert len(ids) >= 20
    assert len(set(ids)) == len(ids)
    assert set(CATALOG_BY_ID) == set(ids)


@pytest.mark.parametrize("query", CATALOG, ids=lambda q: q.id)
def test_catalog_entry_is_documented_and_read_only(query):
    sql = load_sql(query.id)
    assert sql.strip()
    assert query.business_question and query.explanation and query.interpretation
    assert query.expected_output and query.concepts and query.tables
    lowered = f" {sql.lower()} "
    for verb in (" insert ", " update ", " delete ", " drop ", " alter ", " truncate ", " grant "):
        assert verb not in lowered, f"{query.id} contains '{verb.strip()}'"
    for param in query.params:
        assert f":{param.name}" in sql, f"{query.id} declares :{param.name} but does not use it"
