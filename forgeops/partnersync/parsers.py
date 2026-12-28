"""Parsers for partner file formats (CSV and JSON)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from typing import Any

from forgeops.common.errors import ValidationFailedError

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_RECORDS = 50_000


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def record_hash(record: Any) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()


class MalformedRow(str):
    """Marker for a CSV row that could not be mapped onto the header."""


def parse_csv(content: bytes) -> tuple[list[Any], list[str]]:
    if len(content) > MAX_FILE_BYTES:
        raise ValidationFailedError(f"File exceeds the {MAX_FILE_BYTES // (1024 * 1024)} MB limit")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationFailedError("CSV file is not valid UTF-8") from exc
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip() for h in next(reader)]
    except StopIteration as exc:
        raise ValidationFailedError("CSV file is empty") from exc
    if not header or any(not h for h in header):
        raise ValidationFailedError("CSV header row is missing or contains empty column names")
    rows: list[Any] = []
    for line_no, values in enumerate(reader, start=2):
        if not values or all(not v.strip() for v in values):
            continue
        if len(values) != len(header):
            rows.append(MalformedRow(f"line {line_no}: expected {len(header)} columns, found {len(values)}"))
        else:
            rows.append({h: (v.strip() if v.strip() != "" else None) for h, v in zip(header, values, strict=True)})
        if len(rows) > MAX_RECORDS:
            raise ValidationFailedError(f"File has more than {MAX_RECORDS} records")
    return rows, header


def parse_json_records(content: bytes | str | Any) -> list[Any]:
    if isinstance(content, bytes | str):
        if isinstance(content, bytes) and len(content) > MAX_FILE_BYTES:
            raise ValidationFailedError("JSON payload exceeds the size limit")
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValidationFailedError(f"Malformed JSON: {exc.msg} at line {exc.lineno} column {exc.colno}") from exc
    else:
        data = content
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        data = data["records"]
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValidationFailedError("JSON payload must be an object, a list of objects or {\"records\": [...]}")
    if len(data) > MAX_RECORDS:
        raise ValidationFailedError(f"Payload has more than {MAX_RECORDS} records")
    return data
