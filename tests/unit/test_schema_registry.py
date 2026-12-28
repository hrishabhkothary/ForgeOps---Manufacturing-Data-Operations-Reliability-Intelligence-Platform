"""Partner payload validation, canonical mapping and schema-drift detection (pure functions)."""

from datetime import UTC, datetime

import pytest

from forgeops.db.enums import DriftType, RecordType, SchemaStatus
from forgeops.partnersync import partner_formats as fmt
from forgeops.partnersync.schema_registry import (
    FieldSpec,
    SchemaVersion,
    detect_drift,
    map_record,
    select_version,
)

pytestmark = pytest.mark.unit


def schema(partner: str, record_type: RecordType, version: str, status=SchemaStatus.ACTIVE) -> SchemaVersion:
    spec = fmt.SCHEMAS[(partner, record_type, version)]
    return SchemaVersion(
        id=1,
        partner_code=partner,
        record_type=record_type,
        version=version,
        status=status,
        fields=[FieldSpec(**f) for f in spec["fields"]],
    )


CANONICAL_EVENT = {
    "event_uid": "ACW-EV-00000000000001",
    "facility_code": "FAC-04",
    "line_code": "FAC04-L01",
    "work_order_number": "WO-04-2611-01",
    "batch_number": "B-04-261103-L01",
    "serial_number": "HT1-000000001",
    "sku": "HLT-11",
    "stage": "FUNCTIONAL_TEST",
    "result": "PASS",
    "event_timestamp": datetime(2026, 11, 3, 6, 30, tzinfo=UTC),
    "station_code": "FAC04-L01-FT01",
    "firmware_version": "",
}


@pytest.fixture()
def acw_v2():
    return schema("ACW", RecordType.PRODUCTION_EVENT, "2.0")


def test_valid_v2_record_maps_to_canonical_fields(acw_v2):
    record = fmt.acw_event_v2(CANONICAL_EVENT, offset_minutes=-360)  # Monterrey local time, UTC-6
    canonical, errors = map_record(acw_v2, record, context={"partner_code": "ACW"})
    assert errors == []
    assert canonical["serial_number"] == "HT1-000000001"
    assert canonical["stage"] == "FUNCTIONAL_TEST"
    assert canonical["partner_code"] == "ACW"  # implicit partner identity from the integration
    # Local timestamp with offset is normalised to UTC.
    assert canonical["event_timestamp"] == CANONICAL_EVENT["event_timestamp"]


def test_missing_required_field_is_reported(acw_v2):
    record = fmt.acw_event_v2(CANONICAL_EVENT, offset_minutes=0)
    record["serial"] = ""
    canonical, errors = map_record(acw_v2, record, context={"partner_code": "ACW"})
    assert canonical is None
    assert [e.code for e in errors] == ["MISSING_REQUIRED_FIELD"]
    assert errors[0].field == "serial"


def test_invalid_enum_and_timestamp_are_rejected(acw_v2):
    record = fmt.acw_event_v2(CANONICAL_EVENT, offset_minutes=0)
    record["stage"] = "TELEPORTATION"
    record["event_time"] = "yesterday afternoon"
    canonical, errors = map_record(acw_v2, record, context={"partner_code": "ACW"})
    assert canonical is None
    assert {e.field for e in errors} == {"stage", "event_time"}


def test_v2_batch_has_no_drift(acw_v2):
    records = [fmt.acw_event_v2(CANONICAL_EVENT, offset_minutes=60) for _ in range(5)]
    assert detect_drift(acw_v2, records) == []


def test_v3_layout_is_detected_as_renames_plus_new_fields(acw_v2):
    records = [fmt.acw_event_v3(CANONICAL_EVENT, offset_minutes=60, operator_badge="OB-1") for _ in range(4)]
    issues = detect_drift(acw_v2, records)
    renames = {i.field_name: i.observed for i in issues if i.drift_type == DriftType.POSSIBLE_RENAME}
    assert renames == {"serial": "serial_number", "event_time": "event_timestamp", "station": "station_id"}
    unexpected = {i.field_name for i in issues if i.drift_type == DriftType.UNEXPECTED_FIELD}
    assert unexpected == {"tz_offset", "operator_badge"}
    rename = next(i for i in issues if i.field_name == "serial")
    assert rename.affected_records == 4
    assert rename.suggested_mapping.startswith("serial_number -> serial_number")


def test_non_object_records_are_reported_as_malformed(acw_v2):
    issues = detect_drift(acw_v2, ["not a record", fmt.acw_event_v2(CANONICAL_EVENT, offset_minutes=0)])
    assert issues[0].drift_type == DriftType.MALFORMED_PAYLOAD
    assert issues[0].affected_records == 1


def test_version_selection_prefers_active_then_deprecated():
    active = schema("ACW", RecordType.PRODUCTION_EVENT, "2.0", SchemaStatus.ACTIVE)
    v2_keys = set(fmt.acw_event_v2(CANONICAL_EVENT, offset_minutes=0))
    assert select_version([active], v2_keys) is active
    v3_keys = set(fmt.acw_event_v3(CANONICAL_EVENT, offset_minutes=0, operator_badge="x"))
    assert select_version([active], v3_keys) is None


def test_explicit_partner_field_must_match_the_integration():
    spa = schema("SPA", RecordType.PRODUCTION_EVENT, "1.0")
    record = fmt.spa_event({**CANONICAL_EVENT, "facility_code": "FAC-07"})
    ok, errors = map_record(spa, record, context={"partner_code": "SPA"})
    assert errors == [] and ok["partner_code"] == "SPA"

    record["partner"] = "ACW"  # a record claiming to be another partner's data
    canonical, errors = map_record(spa, record, context={"partner_code": "SPA"})
    assert canonical is None
    assert "PARTNER_MISMATCH" in {e.code for e in errors}

    del record["partner"]
    canonical, errors = map_record(spa, record, context={"partner_code": "SPA"})
    assert canonical is None
    assert "MISSING_PARTNER_IDENTIFIER" in {e.code for e in errors}
