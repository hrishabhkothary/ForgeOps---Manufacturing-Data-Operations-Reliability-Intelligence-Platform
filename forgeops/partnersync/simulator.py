"""Simulated partner systems (clearly labelled - there are no real partners).

* :func:`generate_live_devices` produces plausible new production for an open batch of a
  partner (next serial numbers from the partner's allocation, approved firmware, realistic
  stage timings) as canonical events.
* :class:`PartnerApiSimulator` plays the role of Kestrel's (KAG) REST production-events API.
  It is invoked through an ``httpx.MockTransport`` for ``simulator://`` endpoints, so the
  REST connector's real retry/backoff/logging code runs against genuine HTTP semantics
  (status codes, ``Retry-After``, timeouts) without network access. Failure injection
  (5xx bursts, 429s, timeouts, outages) is configurable at runtime for demonstrations.
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from forgeops.common.timeutils import utcnow
from forgeops.db.enums import (
    PRODUCTION_STAGES,
    AllocationStatus,
    BatchStatus,
    EventResult,
    EventType,
    FirmwareStatus,
)
from forgeops.db.models import (
    Device,
    Facility,
    FirmwareRelease,
    ProductionBatch,
    ProductionLine,
    ProductModel,
    SerialAllocation,
    WorkOrder,
)
from forgeops.partnersync import partner_formats
from forgeops.partnersync.credentials import partner_api_key

STAGE_MINUTES: dict[EventType, tuple[int, int]] = {
    EventType.KITTING: (3, 6),
    EventType.SMT_PLACEMENT: (9, 14),
    EventType.ASSEMBLY: (12, 18),
    EventType.FIRMWARE_FLASH: (4, 7),
    EventType.FUNCTIONAL_TEST: (7, 11),
    EventType.FINAL_QA: (3, 6),
    EventType.PACKAGING: (2, 4),
}
STATION_PREFIX = {
    EventType.KITTING: "KT",
    EventType.SMT_PLACEMENT: "SMT",
    EventType.ASSEMBLY: "AS",
    EventType.FIRMWARE_FLASH: "FW",
    EventType.FUNCTIONAL_TEST: "FT",
    EventType.FINAL_QA: "QA",
    EventType.PACKAGING: "PK",
    EventType.SCRAP: "QA",
}


def station_code(line_code: str, stage: EventType, index: int) -> str:
    return f"{line_code}-{STATION_PREFIX[stage]}{(index % 3) + 1:02d}"


def event_uid(partner_code: str, serial: str, stage: EventType, salt: str = "") -> str:
    digest = hashlib.sha1(f"{serial}|{stage.value}|{salt}".encode(), usedforsecurity=False).hexdigest()[:14].upper()
    return f"{partner_code}-EV-{digest}"


def serial_for(prefix: str, sequence: int) -> str:
    return f"{prefix}-{sequence:09d}"


def device_events(
    *,
    partner_code: str,
    facility_code: str,
    line_code: str,
    work_order: str,
    batch: str,
    serial: str,
    sku: str,
    firmware: str,
    start: datetime,
    rng: random.Random,
    fail_stage: EventType | None = None,
    device_index: int = 0,
) -> list[dict[str, Any]]:
    """Canonical events for one device flowing through every stage (optionally failing and scrapped)."""
    events: list[dict[str, Any]] = []
    t = start
    for stage in PRODUCTION_STAGES:
        lo, hi = STAGE_MINUTES[stage]
        t = t + timedelta(minutes=rng.uniform(lo, hi))
        failed = fail_stage == stage
        events.append(
            {
                "event_uid": event_uid(partner_code, serial, stage),
                "partner_code": partner_code,
                "facility_code": facility_code,
                "line_code": line_code,
                "work_order_number": work_order,
                "batch_number": batch,
                "serial_number": serial,
                "sku": sku,
                "stage": stage.value,
                "result": (EventResult.FAIL if failed else EventResult.PASS).value,
                "event_timestamp": t,
                "station_code": station_code(line_code, stage, device_index),
                "firmware_version": firmware if stage == EventType.FIRMWARE_FLASH else None,
            }
        )
        if failed:
            t = t + timedelta(minutes=rng.uniform(2, 6))
            events.append(
                {
                    "event_uid": event_uid(partner_code, serial, EventType.SCRAP),
                    "partner_code": partner_code,
                    "facility_code": facility_code,
                    "line_code": line_code,
                    "work_order_number": work_order,
                    "batch_number": batch,
                    "serial_number": serial,
                    "sku": sku,
                    "stage": EventType.SCRAP.value,
                    "result": EventResult.FAIL.value,
                    "event_timestamp": t,
                    "station_code": station_code(line_code, EventType.SCRAP, device_index),
                    "firmware_version": None,
                }
            )
            break
    return events


@dataclass
class OpenBatch:
    batch_id: int
    batch_number: str
    work_order: str
    line_code: str
    facility_code: str
    timezone: str
    sku: str
    product_id: int
    serial_prefix: str
    remaining: int


def find_open_batch(session: Session, partner_code: str, facility_code: str | None = None) -> OpenBatch | None:
    from forgeops.db.models import ManufacturingPartner

    devices = select(func.count(Device.id)).where(Device.batch_id == ProductionBatch.id).scalar_subquery()
    stmt = (
        select(ProductionBatch, WorkOrder, ProductionLine, Facility, ProductModel, devices.label("built"))
        .join(WorkOrder, WorkOrder.id == ProductionBatch.work_order_id)
        .join(ProductionLine, ProductionLine.id == ProductionBatch.production_line_id)
        .join(Facility, Facility.id == ProductionLine.facility_id)
        .join(ProductModel, ProductModel.id == WorkOrder.product_model_id)
        .join(ManufacturingPartner, ManufacturingPartner.id == Facility.partner_id)
        .where(
            ManufacturingPartner.partner_code == partner_code,
            ProductionBatch.status.in_([BatchStatus.PLANNED, BatchStatus.IN_PROGRESS]),
        )
        .order_by(ProductionBatch.id.desc())
    )
    if facility_code:
        stmt = stmt.where(Facility.facility_code == facility_code)
    for batch, wo, line, fac, product, built in session.execute(stmt):
        remaining = batch.planned_quantity - int(built or 0)
        if remaining > 0:
            return OpenBatch(
                batch.id,
                batch.batch_number,
                wo.work_order_number,
                line.line_code,
                fac.facility_code,
                fac.timezone,
                product.sku,
                product.id,
                product.serial_prefix,
                remaining,
            )
    return None


def next_serial_sequences(session: Session, batch: OpenBatch, count: int) -> list[int]:
    alloc = session.scalar(
        select(SerialAllocation)
        .join(Facility, Facility.id == SerialAllocation.facility_id)
        .where(
            Facility.facility_code == batch.facility_code,
            SerialAllocation.product_model_id == batch.product_id,
            SerialAllocation.status == AllocationStatus.ACTIVE,
        )
        .order_by(SerialAllocation.allocated_at.desc())
    )
    if alloc is None:
        return []
    used = session.execute(
        text(
            "SELECT max(substring(serial_number FROM 5)::bigint) FROM devices "
            "WHERE serial_number LIKE :prefix AND substring(serial_number FROM 5)::bigint BETWEEN :lo AND :hi"
        ),
        {"prefix": f"{batch.serial_prefix}-%", "lo": alloc.range_start, "hi": alloc.range_end},
    ).scalar()
    start = (used + 1) if used is not None else alloc.range_start
    return [s for s in range(start, start + count) if s <= alloc.range_end]


def approved_firmware(session: Session, product_id: int) -> str:
    version = session.scalar(
        select(FirmwareRelease.version)
        .where(FirmwareRelease.product_model_id == product_id, FirmwareRelease.status == FirmwareStatus.APPROVED)
        .order_by(FirmwareRelease.released_at.desc())
        .limit(1)
    )
    return version or "1.0.0"


def generate_live_devices(
    session: Session,
    partner_code: str,
    n_devices: int,
    *,
    end: datetime | None = None,
    rng: random.Random | None = None,
    facility_code: str | None = None,
) -> tuple[list[dict[str, Any]], OpenBatch | None]:
    rng = rng or random.Random()
    end = end or utcnow()
    batch = find_open_batch(session, partner_code, facility_code)
    if batch is None:
        return [], None
    sequences = next_serial_sequences(session, batch, min(n_devices, batch.remaining))
    firmware = approved_firmware(session, batch.product_id)
    events: list[dict[str, Any]] = []
    for i, seq in enumerate(sequences):
        # Each device finishes packaging shortly before "end"; flows take ~45-65 minutes.
        start = end - timedelta(minutes=rng.uniform(62, 75)) + timedelta(minutes=i * 0.6)
        fail = EventType.FUNCTIONAL_TEST if rng.random() < 0.03 else None
        evs = device_events(
            partner_code=partner_code,
            facility_code=batch.facility_code,
            line_code=batch.line_code,
            work_order=batch.work_order,
            batch=batch.batch_number,
            serial=serial_for(batch.serial_prefix, seq),
            sku=batch.sku,
            firmware=firmware,
            start=start,
            rng=rng,
            fail_stage=fail,
            device_index=i,
        )
        events.extend(e for e in evs if e["event_timestamp"] <= end)
    return events, batch


# ----------------------------------------------------------------------------- REST API simulator
@dataclass
class SimulatorConfig:
    failure_rate: float = 0.0  # probability of an HTTP 5xx per request
    timeout_rate: float = 0.0  # probability of a simulated read timeout
    rate_limit_every: int = 0  # every Nth request answers 429 + Retry-After (0 = never)
    outage: bool = False  # hard outage: every request answers 503
    latency_min_ms: int = 40
    latency_max_ms: int = 160
    devices_per_pull: int = 4
    page_size: int = 20


_STATE: dict[str, SimulatorConfig] = {"KAG": SimulatorConfig()}
_STATE_LOCK = threading.Lock()
_COUNTER: dict[str, int] = {}
_WINDOWS: dict[tuple[str, str], list[dict[str, Any]]] = {}


def get_config(partner_code: str = "KAG") -> SimulatorConfig:
    with _STATE_LOCK:
        return _STATE.setdefault(partner_code, SimulatorConfig())


def update_config(partner_code: str = "KAG", **changes: Any) -> SimulatorConfig:
    with _STATE_LOCK:
        cfg = _STATE.setdefault(partner_code, SimulatorConfig())
        for key, value in changes.items():
            if value is not None and hasattr(cfg, key):
                setattr(cfg, key, value)
        cfg.failure_rate = min(max(cfg.failure_rate, 0.0), 1.0)
        cfg.timeout_rate = min(max(cfg.timeout_rate, 0.0), 1.0)
        return cfg


def config_dict(partner_code: str = "KAG") -> dict[str, Any]:
    return {"partner_code": partner_code, "simulated": True, **asdict(get_config(partner_code))}


class PartnerApiSimulator:
    """Request handler for ``simulator://<PARTNER>/v2/production-events``."""

    def __init__(self, session_factory, *, sleep=time.sleep, rng: random.Random | None = None):
        self._session_factory = session_factory
        self._sleep = sleep
        self._rng = rng or random.Random()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        partner = request.url.host.upper() or "KAG"
        cfg = get_config(partner)
        with _STATE_LOCK:
            _COUNTER[partner] = _COUNTER.get(partner, 0) + 1
            n = _COUNTER[partner]
        degraded = cfg.failure_rate > 0 or cfg.outage
        lo, hi = cfg.latency_min_ms, cfg.latency_max_ms
        latency = self._rng.uniform(lo * (4 if degraded else 1), hi * (6 if degraded else 1)) / 1000.0
        self._sleep(min(latency, 3.0))
        if request.headers.get("authorization") != f"Bearer {partner_api_key(partner)}":
            return _json(401, {"error": "invalid_api_key"})
        if cfg.outage:
            return _json(503, {"error": "service_unavailable", "detail": "partner gateway maintenance"})
        if cfg.timeout_rate and self._rng.random() < cfg.timeout_rate:
            raise httpx.ReadTimeout("simulated partner API timeout", request=request)
        if cfg.rate_limit_every and n % cfg.rate_limit_every == 0:
            return _json(429, {"error": "rate_limited"}, headers={"Retry-After": "1"})
        if cfg.failure_rate and self._rng.random() < cfg.failure_rate:
            status = self._rng.choice([500, 502, 503, 503, 504])
            return _json(status, {"error": "upstream_error", "status": status})
        if not request.url.path.endswith("/production-events"):
            return _json(404, {"error": "not_found"})
        params = parse_qs(request.url.query.decode() if isinstance(request.url.query, bytes) else request.url.query)
        since = params.get("since", [""])[0]
        page = max(1, int(params.get("page", ["1"])[0]))
        page_size = min(100, max(1, int(params.get("page_size", [str(cfg.page_size)])[0])))
        items = self._window(partner, since, cfg)
        start = (page - 1) * page_size
        chunk = items[start : start + page_size]
        return _json(
            200,
            {
                "partner": partner,
                "since": since,
                "page": page,
                "page_size": page_size,
                "total": len(items),
                "has_more": start + page_size < len(items),
                "items": [partner_formats.kag_event(e) for e in chunk],
                "simulated": True,
            },
        )

    def _window(self, partner: str, since: str, cfg: SimulatorConfig) -> list[dict[str, Any]]:
        """New production published since ``since`` - generated once per window so retries are stable."""
        key = (partner, since)
        with _STATE_LOCK:
            if key in _WINDOWS:
                return _WINDOWS[key]
        with self._session_factory() as session:
            events, _ = generate_live_devices(session, partner, cfg.devices_per_pull, rng=self._rng)
        with _STATE_LOCK:
            if len(_WINDOWS) > 50:
                _WINDOWS.clear()
            _WINDOWS[key] = events
        return events


def _json(status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        status,
        content=json.dumps(body, default=str).encode(),
        headers={"content-type": "application/json", **(headers or {})},
    )


def reset_simulator_state() -> None:
    with _STATE_LOCK:
        _STATE.clear()
        _STATE["KAG"] = SimulatorConfig()
        _COUNTER.clear()
        _WINDOWS.clear()
