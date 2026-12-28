"""Partner schema registry, record validation/mapping and schema-drift detection.

Each partner sends records in its own format. An :class:`IntegrationSchema` row lists
the partner's fields, their types/formats and the canonical ForgeOps field each maps
to. Validation converts a raw partner record into a *canonical* record, or returns
precise, field-level errors. Nothing invalid is ever written to production tables.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.db.enums import DriftType, EventResult, EventType, RecordType, SchemaStatus
from forgeops.db.models import IntegrationSchema, ManufacturingPartner

FieldTypeName = Literal["string", "integer", "number", "datetime", "date", "enum", "list"]


class FieldSpec(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    type: FieldTypeName
    required: bool = True
    maps_to: str = Field(min_length=1, max_length=80)
    format: str | None = None  # strptime format; ISO-8601 when omitted
    tz_field: str | None = None  # field holding a UTC offset such as "-06:00" for naive timestamps
    enum: list[str] | None = None
    min: float | None = None
    # For "list" fields: partner item key -> canonical item key (e.g. {"qty": "quantity"}).
    item_map: dict[str, str] | None = None
    description: str | None = None


CANONICAL_FIELDS: dict[RecordType, dict[str, bool]] = {
    # canonical field -> required
    RecordType.PRODUCTION_EVENT: {
        "event_uid": True,
        "partner_code": True,
        "facility_code": True,
        "line_code": True,
        "work_order_number": True,
        "batch_number": True,
        "serial_number": True,
        "sku": True,
        "stage": True,
        "result": True,
        "event_timestamp": True,
        "station_code": True,
        "firmware_version": False,
    },
    RecordType.PRODUCTION_SUMMARY: {
        "partner_code": True,
        "facility_code": True,
        "line_code": True,
        "work_order_number": True,
        "production_date": True,
        "shift": False,
        "completed_qty": True,
        "scrap_qty": False,
    },
    RecordType.SERIAL_MANIFEST: {
        "partner_code": True,
        "work_order_number": True,
        "batch_number": True,
        "serial_number": True,
        "reported_at": True,
    },
    RecordType.SHIPMENT_NOTICE: {
        "partner_code": True,
        "facility_code": True,
        "shipment_number": True,
        "destination_code": True,
        "carrier": True,
        "dispatched_at": True,
        "lines": True,
    },
}
# Canonical fields that identify a record for idempotency.
EXTERNAL_ID_FIELD = {
    RecordType.PRODUCTION_EVENT: "event_uid",
    RecordType.PRODUCTION_SUMMARY: None,
    RecordType.SERIAL_MANIFEST: None,
    RecordType.SHIPMENT_NOTICE: "shipment_number",
}
CANONICAL_ENUMS = {
    "stage": [e.value for e in EventType],
    "result": [e.value for e in EventResult],
}


@dataclass
class SchemaVersion:
    id: int
    partner_code: str
    record_type: RecordType
    version: str
    status: SchemaStatus
    fields: list[FieldSpec]

    @property
    def names(self) -> set[str]:
        return {f.name for f in self.fields}

    @property
    def required_names(self) -> set[str]:
        return {f.name for f in self.fields if f.required}

    @property
    def companion_names(self) -> set[str]:
        return {f.tz_field for f in self.fields if f.tz_field}


@dataclass
class RecordError:
    code: str
    field: str | None
    message: str
    observed: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "field": self.field, "message": self.message, "observed": self.observed}


@dataclass
class DriftIssue:
    drift_type: DriftType
    field_name: str
    expected: str | None
    observed: str | None
    affected_records: int
    sample_record_refs: list[int] = field(default_factory=list)
    suggested_mapping: str | None = None
    message: str = ""


# ----------------------------------------------------------------------------- registry access
def load_schemas(session: Session, partner_code: str, record_type: RecordType) -> list[SchemaVersion]:
    rows = session.execute(
        select(IntegrationSchema, ManufacturingPartner.partner_code)
        .join(ManufacturingPartner, ManufacturingPartner.id == IntegrationSchema.partner_id)
        .where(ManufacturingPartner.partner_code == partner_code, IntegrationSchema.record_type == record_type)
        .order_by(IntegrationSchema.created_at.desc())
    ).all()
    return [
        SchemaVersion(
            id=s.id,
            partner_code=code,
            record_type=s.record_type,
            version=s.version,
            status=s.status,
            fields=[FieldSpec.model_validate(f) for f in s.fields],
        )
        for s, code in rows
    ]


def accepted_versions(versions: list[SchemaVersion]) -> list[SchemaVersion]:
    """ACTIVE first, then DEPRECATED versions that are still accepted during a transition window."""
    order = {SchemaStatus.ACTIVE: 0, SchemaStatus.DEPRECATED: 1}
    return sorted((v for v in versions if v.status in order), key=lambda v: order[v.status])


def select_version(versions: list[SchemaVersion], keys: set[str]) -> SchemaVersion | None:
    """Pick the accepted schema version whose required fields are all present in ``keys``."""
    best: tuple[int, SchemaVersion] | None = None
    for v in accepted_versions(versions):
        if not v.required_names <= keys:
            continue
        unknown = len(keys - v.names - v.companion_names)
        if best is None or unknown < best[0]:
            best = (unknown, v)
    return best[1] if best else None


# ----------------------------------------------------------------------------- conversion
_INT_RE = re.compile(r"^[+-]?\d+(\.0+)?$")
_OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


def _parse_offset(value: str) -> timezone | None:
    m = _OFFSET_RE.match(value.strip())
    if not m:
        return None
    sign = 1 if m.group(1) == "+" else -1
    return timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3))))


def convert_value(spec: FieldSpec, value: Any, record: dict[str, Any]) -> tuple[Any, RecordError | None]:
    observed = None if value is None else str(value)[:120]
    try:
        if spec.type == "string":
            text = str(value).strip()
            if not text:
                raise ValueError("empty")
            return text, None
        if spec.type == "integer":
            if isinstance(value, bool):
                raise ValueError("boolean")
            if isinstance(value, int):
                return value, None
            if isinstance(value, float) and value.is_integer():
                return int(value), None
            if isinstance(value, str) and _INT_RE.match(value.strip()):
                return int(float(value.strip())), None
            raise ValueError("not an integer")
        if spec.type == "number":
            return float(value), None
        if spec.type == "enum":
            text = str(value).strip().upper()
            allowed = spec.enum or CANONICAL_ENUMS.get(spec.maps_to, [])
            if allowed and text not in allowed:
                return None, RecordError("INVALID_ENUM", spec.name, f"'{value}' is not one of {allowed}", observed)
            return text, None
        if spec.type == "list":
            if not isinstance(value, list):
                raise ValueError("not a list")
            if spec.item_map:
                items = []
                for item in value:
                    if not isinstance(item, dict):
                        raise ValueError("list item is not an object")
                    mapped = {spec.item_map.get(k, k): v for k, v in item.items()}
                    if (
                        "quantity" in mapped
                        and isinstance(mapped["quantity"], str)
                        and _INT_RE.match(mapped["quantity"])
                    ):
                        mapped["quantity"] = int(float(mapped["quantity"]))
                    items.append(mapped)
                return items, None
            return value, None
        if spec.type == "date":
            text = str(value).strip()
            return (datetime.strptime(text, spec.format).date() if spec.format else date.fromisoformat(text)), None
        if spec.type == "datetime":
            text = str(value).strip()
            if spec.format:
                dt = datetime.strptime(text, spec.format)
            else:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                tz = None
                if spec.tz_field:
                    tz = _parse_offset(str(record.get(spec.tz_field, "")))
                if tz is None:
                    return None, RecordError(
                        "FORMAT_MISMATCH", spec.name, "Timestamp has no timezone/UTC offset", observed
                    )
                dt = dt.replace(tzinfo=tz)
            return dt.astimezone(UTC), None
    except (ValueError, TypeError):
        code = "FORMAT_MISMATCH" if spec.type in ("datetime", "date") else "TYPE_MISMATCH"
        expected = spec.format or ("ISO-8601" if spec.type in ("datetime", "date") else spec.type)
        return None, RecordError(code, spec.name, f"Expected {spec.type} ({expected})", observed)
    return value, None  # pragma: no cover


def map_record(
    schema: SchemaVersion, record: dict[str, Any], *, context: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[RecordError]]:
    """Validate a raw partner record against ``schema`` and map it to canonical fields."""
    errors: list[RecordError] = []
    canonical: dict[str, Any] = {}
    for spec in schema.fields:
        raw = record.get(spec.name)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if spec.required:
                code = "MISSING_PARTNER_IDENTIFIER" if spec.maps_to == "partner_code" else "MISSING_REQUIRED_FIELD"
                errors.append(RecordError(code, spec.name, f"Required field '{spec.name}' is missing or empty"))
            continue
        value, err = convert_value(spec, raw, record)
        if err:
            errors.append(err)
            continue
        if spec.min is not None and isinstance(value, int | float) and value < spec.min:
            code = "NEGATIVE_QUANTITY" if spec.min == 0 else "VALUE_OUT_OF_RANGE"
            errors.append(RecordError(code, spec.name, f"Value {value} is below the minimum {spec.min:g}", str(raw)))
            continue
        canonical[spec.maps_to] = value

    # Partner identity: implicit (from the integration) or explicit and verified.
    expected_partner = context.get("partner_code")
    if "partner_code" in canonical:
        if expected_partner and canonical["partner_code"] != expected_partner:
            errors.append(
                RecordError(
                    "PARTNER_MISMATCH",
                    "partner_code",
                    f"Record claims partner '{canonical['partner_code']}' but arrived on the "
                    f"'{expected_partner}' integration",
                    str(canonical["partner_code"]),
                )
            )
    elif not any(s.maps_to == "partner_code" for s in schema.fields):
        canonical["partner_code"] = expected_partner

    required = CANONICAL_FIELDS[schema.record_type]
    for name, is_required in required.items():
        if (
            is_required
            and name not in canonical
            and not any(e.field and _maps(schema, e.field) == name for e in errors)
        ):
            errors.append(RecordError("MISSING_REQUIRED_FIELD", name, f"Canonical field '{name}' could not be mapped"))
    return (None if errors else canonical), errors


def _maps(schema: SchemaVersion, partner_field: str) -> str | None:
    for s in schema.fields:
        if s.name == partner_field:
            return s.maps_to
    return partner_field


# ----------------------------------------------------------------------------- drift detection
def similarity(a: str, b: str) -> float:
    a_n, b_n = a.lower().replace("-", "_"), b.lower().replace("-", "_")
    ratio = difflib.SequenceMatcher(None, a_n, b_n).ratio()
    if a_n in b_n or b_n in a_n:
        ratio = max(ratio, 0.75)
    return ratio


def detect_drift(expected: SchemaVersion, records: list[Any], *, rename_threshold: float = 0.6) -> list[DriftIssue]:
    """Compare a batch of raw records with the expected schema (pure function)."""
    issues: list[DriftIssue] = []
    dict_records = [(i, r) for i, r in enumerate(records) if isinstance(r, dict)]
    malformed = [i for i, r in enumerate(records) if not isinstance(r, dict)]
    if malformed:
        issues.append(
            DriftIssue(
                DriftType.MALFORMED_PAYLOAD,
                "<record>",
                "JSON object",
                "non-object value",
                len(malformed),
                malformed[:5],
                message=f"{len(malformed)} record(s) are not JSON objects and cannot be parsed.",
            )
        )
    if not dict_records:
        return issues
    total = len(dict_records)
    presence: dict[str, list[int]] = {}
    for idx, rec in dict_records:
        for key, value in rec.items():
            if value is not None and not (isinstance(value, str) and not value.strip()):
                presence.setdefault(key, []).append(idx)
    expected_names = expected.names | expected.companion_names
    missing = [f for f in expected.fields if f.required and len(presence.get(f.name, [])) < total]
    unexpected = sorted(k for k in presence if k not in expected_names)

    used_unexpected: set[str] = set()
    for spec in missing:
        present = set(presence.get(spec.name, []))
        absent = [idx for idx, _ in dict_records if idx not in present]
        candidates = sorted(
            ((similarity(spec.name, u), u) for u in unexpected if u not in used_unexpected), reverse=True
        )
        if candidates and candidates[0][0] >= rename_threshold:
            score, new_name = candidates[0]
            used_unexpected.add(new_name)
            issues.append(
                DriftIssue(
                    DriftType.POSSIBLE_RENAME,
                    spec.name,
                    spec.name,
                    new_name,
                    len(absent),
                    absent[:5],
                    suggested_mapping=f"{new_name} -> {spec.maps_to} (was {spec.name})"[:80],
                    message=(
                        f"Required field '{spec.name}' is missing in {len(absent)}/{total} records while a new field "
                        f"'{new_name}' appeared (name similarity {score:.2f}). Likely a rename by the partner."
                    ),
                )
            )
        else:
            issues.append(
                DriftIssue(
                    DriftType.MISSING_REQUIRED_FIELD,
                    spec.name,
                    f"{spec.type} (required)",
                    None,
                    len(absent),
                    absent[:5],
                    message=f"Required field '{spec.name}' is missing in {len(absent)}/{total} records.",
                )
            )
    for name in unexpected:
        if name in used_unexpected:
            continue
        idxs = presence[name]
        issues.append(
            DriftIssue(
                DriftType.UNEXPECTED_FIELD,
                name,
                None,
                _sample(dict_records, name),
                len(idxs),
                idxs[:5],
                message=f"Field '{name}' is not part of schema v{expected.version} ({len(idxs)} records).",
            )
        )
    # Type / format drift on fields that are present in most records.
    for spec in expected.fields:
        idxs = presence.get(spec.name, [])
        if not idxs:
            continue
        failures, sample = [], None
        index_map = dict(dict_records)
        for idx in idxs:
            _, err = convert_value(spec, index_map[idx][spec.name], index_map[idx])
            if err and err.code in ("TYPE_MISMATCH", "FORMAT_MISMATCH"):
                failures.append(idx)
                sample = sample or err.observed
        if failures and len(failures) / len(idxs) >= 0.5:
            dtype = DriftType.FORMAT_MISMATCH if spec.type in ("datetime", "date") else DriftType.TYPE_MISMATCH
            expected_desc = spec.format or (
                "ISO-8601 with UTC offset" if spec.type in ("datetime", "date") else spec.type
            )
            issues.append(
                DriftIssue(
                    dtype,
                    spec.name,
                    expected_desc,
                    sample,
                    len(failures),
                    failures[:5],
                    message=f"Field '{spec.name}' does not match the expected {spec.type} format ({expected_desc}) in "
                    f"{len(failures)}/{len(idxs)} records, e.g. '{sample}'.",
                )
            )
    return issues


def _sample(records: list[tuple[int, dict[str, Any]]], key: str) -> str | None:
    for _, r in records:
        if r.get(key) is not None:
            return str(r[key])[:120]
    return None


def drift_summary_message(issues: list[DriftIssue], partner_code: str, record_type: RecordType, version: str) -> str:
    if not issues:
        return ""
    lines = [f"Schema drift detected for {partner_code} {record_type.value} (expected schema v{version}):"]
    lines += [f"- {i.message}" for i in issues]
    lines.append(
        "Affected records were quarantined in the dead-letter queue; nothing was written to production "
        "tables. Next steps: confirm the change with the partner, register and approve a new schema "
        "version (or ask the partner to revert), then reprocess the dead-letter items."
    )
    return "\n".join(lines)
