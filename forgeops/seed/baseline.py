"""Deterministic baseline history generator (bulk loaded, no randomness outside ``self.rng``).

Produces row dictionaries for the high-volume tables. Scenario-specific slots (see
``RESERVED``) are created as master data only; their partner data is replayed through the
real PartnerSync pipeline by :mod:`forgeops.seed.scenarios`.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from forgeops.db.enums import (
    PRODUCTION_STAGES,
    STAGE_SEQUENCE,
    AllocationStatus,
    BatchStatus,
    ComponentType,
    DeviceStatus,
    EventResult,
    EventType,
    LotStatus,
    RecordType,
    RequestDirection,
    RequestOutcome,
    RunStatus,
    Shift,
    ShipmentStatus,
    SourceChannel,
    WorkOrderStatus,
)
from forgeops.partnersync.simulator import STAGE_MINUTES, event_uid, serial_for, station_code
from forgeops.seed import reference_data as ref

PARTNER_CHANNEL = {
    "KAG": SourceChannel.REST_API,
    "ACW": SourceChannel.CSV_BATCH,
    "NDS": SourceChannel.WEBHOOK,
    "SPA": SourceChannel.EVENT_STREAM,
}


@dataclass(frozen=True)
class Profile:
    name: str
    days: int
    active_lines: int
    units: tuple[int, int]


PROFILES = {
    "small": Profile("small", 7, 1, (6, 10)),
    "default": Profile("default", 21, 2, (14, 22)),
    "large": Profile("large", 30, 3, (19, 27)),
}


@dataclass
class Maps:
    partner_ids: dict[str, int]
    facility_ids: dict[str, int]
    line_ids: dict[str, int]
    product_ids: dict[str, int]
    integration_ids: dict[str, int]


@dataclass
class BatchPlan:
    id: int
    number: str
    facility: ref.FacilityDef
    line_code: str
    line_index: int
    sku: str
    day: date
    shift: Shift
    planned: int
    work_order_id: int
    work_order_number: str
    reserved: str | None = None  # scenario code that owns this slot's partner data


@dataclass
class BaselineData:
    rows: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))
    batches: list[BatchPlan] = field(default_factory=list)
    batch_by_key: dict[tuple[str, int, date], BatchPlan] = field(default_factory=dict)
    allocation_by_key: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    used_serials: dict[tuple[str, str], int] = field(default_factory=dict)  # last sequence used
    device_serials_by_batch: dict[int, list[str]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def local_dt(fac: ref.FacilityDef, d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=ZoneInfo(fac.timezone)).astimezone(UTC)


class BaselineGenerator:
    def __init__(self, *, seed: int, profile: Profile, anchor: date, maps: Maps):
        self.rng = random.Random(seed)
        self.profile = profile
        self.anchor = anchor
        self.maps = maps
        self.data = BaselineData()
        self.days = [anchor - timedelta(days=n) for n in range(profile.days, 0, -1)]
        self.seed_now = datetime.combine(anchor, time(9, 0), tzinfo=UTC)
        self._ids: dict[str, int] = defaultdict(int)
        self._meta: dict[int, dict[str, Any]] = {}
        self._batch_rows: dict[int, dict[str, Any]] = {}
        self.excluded_shipment_batches: set[int] = set()
        self.report_adjustments: dict[int, int] = {}
        self.stream_stall: tuple[datetime, datetime] | None = None
        burst_day = anchor - timedelta(days=4)
        self.burst_window = (
            datetime.combine(burst_day, time(9, 0), tzinfo=UTC),
            datetime.combine(burst_day, time(9, 45), tzinfo=UTC),
        )
        self.scenario_slots: dict[str, BatchPlan] = {}

    # ------------------------------------------------------------------ helpers
    def _id(self, table: str) -> int:
        self._ids[table] += 1
        return self._ids[table]

    def day_index(self, d: date) -> int:
        return (self.anchor - d).days  # 1 = yesterday

    def reserved(self, fac: str, line_index: int, d: date) -> str | None:
        n = self.day_index(d)
        if fac == "FAC-05" and line_index == 0 and n == 2:
            return "S1"
        if fac == "FAC-04" and n == 1:
            return "S3"
        return None

    # ------------------------------------------------------------------ generation
    def generate(self) -> BaselineData:
        self._allocations()
        self._lots()
        self._work_orders_and_batches()
        self.kag_closed_block_last = 0
        for plan in self.data.batches:
            if plan.reserved:
                self.scenario_slots[plan.reserved + (f"-L{plan.line_index + 1}" if plan.reserved == "S3" else "")] = (
                    plan
                )
            if (
                plan.facility.code == "FAC-02"
                and plan.sku == "HLB-P2"
                and self.day_index(plan.day) <= 2
                and not self.kag_closed_block_last
            ):
                self.close_out_kag_block()
            if plan.day < self.anchor and plan.reserved is None:
                self._produce(plan, overrides=self.overrides_for(plan))
        self._apply_burst_recovery()
        self._shipments()
        self._partner_reports()
        self._manifests()
        self._traffic()
        return self.data

    def overrides_for(self, plan: BatchPlan) -> dict[str, Any] | None:
        """Scenario and data-quality 'noise' modifications for specific (facility, line, day) slots."""
        n, fac, li = self.day_index(plan.day), plan.facility, plan.line_index
        d = plan.day
        if fac.code == "FAC-03" and li == 0 and n == 3:  # Scenario 2: MES gateway outage drops later stages
            self.scenario_slots["S2"] = plan
            return {
                "missing_after_flash": True,
                "missing_window": (local_dt(fac, d, time(8, 30)), local_dt(fac, d, time(11, 45))),
            }
        if fac.code == "FAC-07" and n == 2 and plan.shift == Shift.A:  # Scenario 4: stalled stream connector
            self.scenario_slots.setdefault("S4", plan)
            self.stream_stall = (local_dt(fac, d, time(8, 10)), local_dt(fac, d, time(14, 40)))
            return {
                "delay_window": (
                    local_dt(fac, d, time(8, 0)),
                    local_dt(fac, d, time(14, 0)),
                    local_dt(fac, d, time(14, 40)),
                )
            }
        if fac.code == "FAC-06" and li == 0 and n == 6:  # Scenario 6: ASN uses planned instead of packed qty
            self.scenario_slots["S6"] = plan
            self.excluded_shipment_batches.add(plan.id)
            return {"force_scrap_final_qa": 2}
        if fac.code == "FAC-08" and li == 0 and n == 5:  # Scenario 7: test-station clock 2 h behind
            self.scenario_slots["S7"] = plan
            return {"clock_drift_station": f"{plan.line_code}-FT03"}
        if fac.code == "FAC-01" and li == 0 and n == 7:  # noise: retransmitted events with new ids (DQ-008)
            return {"duplicate_first_units": 6}
        if fac.code == "FAC-02" and li == 0 and n == 10:  # noise: packaging station clock ahead (DQ-003)
            return {"clock_ahead_station": f"{plan.line_code}-PK02"}
        if fac.code == "FAC-07" and li == 0 and n == 8:  # noise: revoked firmware image used (DQ-012)
            return {"revoked_firmware_units": 4}
        if fac.code == "FAC-01" and li == 0 and n == 9:  # noise: registry not updated after re-flash (DQ-011)
            return {"registry_fw_mismatch": 3}
        if fac.code == "FAC-05" and li == 0 and n == 11:  # noise: batch overrun vs plan (DQ-007)
            return {"extra_units": 4}
        if fac.code == "FAC-08" and li == 0 and n == 9:  # noise: partner double-counted a reworked unit
            self.report_adjustments[plan.id] = 1
        return None

    def _apply_burst_recovery(self) -> None:
        """Scenario 5: KAG events published during the API failure burst arrived after recovery."""
        b0, b1 = self.burst_window
        kag_lines = {
            self.maps.line_ids[f"{f.code.replace('-', '')}-L{i + 1:02d}"]
            for f in ref.FACILITIES
            if f.partner == "KAG"
            for i in range(ref.LINES_PER_FACILITY)
        }
        for e in self.data.rows["production_events"]:
            if e["production_line_id"] in kag_lines and b0 <= e["received_at"] < b1:
                e["received_at"] = b1 + timedelta(minutes=self.rng.uniform(2, 15))

    def _allocations(self) -> None:
        index = 0
        for fac in ref.FACILITIES:
            for sku in fac.products:
                start = 1_000_000 + index * 200_000
                row = {
                    "id": self._id("serial_allocations"),
                    "allocation_code": f"SA-{fac.code[-2:]}-{sku}",
                    "partner_id": self.maps.partner_ids[fac.partner],
                    "facility_id": self.maps.facility_ids[fac.code],
                    "work_order_id": None,
                    "product_model_id": self.maps.product_ids[sku],
                    "range_start": start,
                    "range_end": start + 99_999,
                    "status": AllocationStatus.ACTIVE,
                    "allocated_at": datetime.combine(self.anchor - timedelta(days=120), time(10), tzinfo=UTC),
                    "allocated_by": "serial.planning",
                }
                self.data.rows["serial_allocations"].append(row)
                self.data.allocation_by_key[(fac.code, sku)] = row
                self.data.used_serials[(fac.code, sku)] = start - 1
                index += 1

    def next_serial(self, fac: str, sku: str) -> str:
        key = (fac, sku)
        self.data.used_serials[key] += 1
        return serial_for(ref.PRODUCT_BY_SKU[sku].prefix, self.data.used_serials[key])

    def close_out_kag_block(self) -> None:
        """Scenario 1 set-up: Kestrel's FAC-02 HLB-P2 block is closed at A-3 and production moves to a
        new block. The closed block's range_end is trimmed to the last serial actually used."""
        key = ("FAC-02", "HLB-P2")
        old = self.data.allocation_by_key[key]
        self.kag_closed_block_last = self.data.used_serials[key]
        old["range_end"] = self.kag_closed_block_last
        old["status"] = AllocationStatus.EXHAUSTED
        start = 1_000_000 + 40 * 200_000
        new = {
            "id": self._id("serial_allocations"),
            "allocation_code": "SA-02-HLB-P2-2",
            "partner_id": old["partner_id"],
            "facility_id": old["facility_id"],
            "work_order_id": None,
            "product_model_id": old["product_model_id"],
            "range_start": start,
            "range_end": start + 99_999,
            "status": AllocationStatus.ACTIVE,
            "allocated_at": datetime.combine(self.anchor - timedelta(days=3), time(9, 30), tzinfo=UTC),
            "allocated_by": "serial.planning",
        }
        self.data.rows["serial_allocations"].append(new)
        self.data.allocation_by_key[key] = new
        self.data.used_serials[key] = start - 1

    def _week_key(self, d: date) -> str:
        iso = d.isocalendar()
        return f"{iso.year % 100:02d}{iso.week:02d}"

    def _lots(self) -> None:
        self.lot_ids: dict[tuple[str, str, str, str], int] = {}
        weeks = sorted({self._week_key(d) for d in [*self.days, self.anchor]})
        for fac in ref.FACILITIES:
            for wk in weeks:
                for ctype in (ComponentType.SOC, ComponentType.PCB, ComponentType.BATTERY):
                    self._lot(fac, wk, ctype, "", 5000)
                for sku in fac.products:
                    soc = self.lot_ids[(fac.code, wk, ComponentType.SOC.value, "")]
                    pcb = self.lot_ids[(fac.code, wk, ComponentType.PCB.value, "")]
                    mb = self._lot(fac, wk, ComponentType.MAINBOARD_ASSEMBLY, sku, 1500)
                    self._lot(fac, wk, ComponentType.ENCLOSURE, sku, 2000)
                    for src in (soc, pcb):
                        self.data.rows["component_lot_genealogy"].append(
                            {"input_lot_id": src, "output_lot_id": mb, "quantity_used": 1500}
                        )
        # A supplier quality alert quarantined one SoC lot at FAC-01 (recall/containment demo).
        target_week = self._week_key(self.anchor - timedelta(days=min(7, self.profile.days)))
        for row in self.data.rows["component_lots"]:
            if row["lot_number"] == f"LOT-SOC-01-{target_week}":
                row["status"] = LotStatus.QUARANTINED

    def _lot(self, fac: ref.FacilityDef, wk: str, ctype: ComponentType, sku: str, qty: int) -> int:
        lot_id = self._id("component_lots")
        suffix = f"-{ref.PRODUCT_BY_SKU[sku].prefix}" if sku else ""
        number = (
            f"LOT-{ctype.value[:3] if ctype != ComponentType.MAINBOARD_ASSEMBLY else 'MBA'}-"
            f"{fac.code[-2:]}-{wk}{suffix}"
        )
        year, week = 2000 + int(wk[:2]), int(wk[2:])
        monday = date.fromisocalendar(year, week, 1)
        self.data.rows["component_lots"].append(
            {
                "id": lot_id,
                "lot_number": number,
                "component_type": ctype,
                "supplier_name": ref.SUPPLIERS[ctype],
                "facility_id": self.maps.facility_ids[fac.code],
                "manufactured_on": monday - timedelta(days=12),
                "received_at": datetime.combine(monday - timedelta(days=3), time(9), tzinfo=UTC),
                "quantity_received": qty,
                "status": LotStatus.RELEASED,
            }
        )
        self.lot_ids[(fac.code, wk, ctype.value, sku)] = lot_id
        return lot_id

    def _work_orders_and_batches(self) -> None:
        wo_index: dict[tuple[str, str, str], dict[str, Any]] = {}
        seq = 0
        for fac in ref.FACILITIES:
            active = min(self.profile.active_lines, ref.LINES_PER_FACILITY)
            for d in [*self.days, self.anchor]:
                for li in range(active):
                    sku = fac.products[li % len(fac.products)]
                    wk = self._week_key(d)
                    key = (fac.code, sku, wk)
                    if key not in wo_index:
                        seq += 1
                        monday = d - timedelta(days=d.weekday())
                        wo_index[key] = {
                            "id": self._id("work_orders"),
                            "work_order_number": f"WO-{self.anchor.year % 100}{seq:05d}",
                            "partner_id": self.maps.partner_ids[fac.partner],
                            "facility_id": self.maps.facility_ids[fac.code],
                            "product_model_id": self.maps.product_ids[sku],
                            "planned_quantity": 0,
                            "status": WorkOrderStatus.RELEASED,
                            "planned_start": monday,
                            "planned_end": monday + timedelta(days=6),
                            "released_at": datetime.combine(monday - timedelta(days=2), time(8), tzinfo=UTC),
                            "completed_at": None,
                        }
                    wo = wo_index[key]
                    lo, hi = self.profile.units
                    planned = self.rng.randint(lo, hi) if d < self.anchor else hi * 2
                    line_code = f"{fac.code.replace('-', '')}-L{li + 1:02d}"
                    plan = BatchPlan(
                        id=self._id("production_batches"),
                        number=f"B-{fac.code[-2:]}-{d:%y%m%d}-L{li + 1:02d}",
                        facility=fac,
                        line_code=line_code,
                        line_index=li,
                        sku=sku,
                        day=d,
                        shift=Shift.B if li == 1 else Shift.A,
                        planned=planned,
                        work_order_id=wo["id"],
                        work_order_number=wo["work_order_number"],
                        reserved=self.reserved(fac.code, li, d),
                    )
                    wo["planned_quantity"] += planned
                    self.data.batches.append(plan)
                    self.data.batch_by_key[(fac.code, li, d)] = plan
        for wo in wo_index.values():
            done = wo["planned_end"] < self.anchor - timedelta(days=1)
            wo["status"] = WorkOrderStatus.COMPLETED if done else WorkOrderStatus.IN_PROGRESS
            wo["completed_at"] = datetime.combine(wo["planned_end"], time(23), tzinfo=UTC) if done else None
            self.data.rows["work_orders"].append(wo)
        for p in self.data.batches:
            row = {
                "id": p.id,
                "batch_number": p.number,
                "work_order_id": p.work_order_id,
                "production_line_id": self.maps.line_ids[p.line_code],
                "production_date": p.day,
                "planned_quantity": p.planned,
                "completed_quantity": 0,
                "scrap_quantity": 0,
                "status": BatchStatus.PLANNED,
                "shift": p.shift,
                "started_at": None,
                "completed_at": None,
                "created_at": datetime.combine(p.day - timedelta(days=2), time(7), tzinfo=UTC),
            }
            self.data.rows["production_batches"].append(row)
            self._batch_rows[p.id] = row

    def shift_start(self, plan: BatchPlan) -> datetime:
        t = time(14, 0) if plan.shift == Shift.B else time(6, 0 if plan.line_index == 0 else 30)
        return local_dt(plan.facility, plan.day, t)

    def received_at(self, partner: str, ts: datetime, fac: ref.FacilityDef) -> datetime:
        r = self.rng
        if partner == "KAG":
            return ts + timedelta(minutes=r.uniform(1, 7))
        if partner == "NDS":
            return ts + timedelta(seconds=r.uniform(2, 45))
        if partner == "SPA":
            return ts + timedelta(seconds=r.uniform(10, 120))
        local_day = ts.astimezone(ZoneInfo(fac.timezone)).date()
        return local_dt(fac, local_day + timedelta(days=1), time(2, 30)) + timedelta(minutes=r.uniform(0, 20))

    def _produce(self, plan: BatchPlan, *, overrides: dict[str, Any] | None = None) -> None:
        o = overrides or {}
        fac, rows = plan.facility, self.data.rows
        n_day = self.day_index(plan.day)
        start = self.shift_start(plan)
        takt = (8 * 60 * 0.8) / max(plan.planned, 1)
        wk = self._week_key(plan.day)
        mb_lot = self.lot_ids[(fac.code, wk, ComponentType.MAINBOARD_ASSEMBLY.value, plan.sku)]
        enc_lot = self.lot_ids[(fac.code, wk, ComponentType.ENCLOSURE.value, plan.sku)]
        bat_lot = self.lot_ids[(fac.code, wk, ComponentType.BATTERY.value, "")]
        firmware = ref.CURRENT_FIRMWARE[plan.sku]
        line_id = self.maps.line_ids[plan.line_code]
        batch_row = self._batch_rows[plan.id]
        units = plan.planned + o.get("extra_units", 0)
        passed = scrapped = 0
        serials = []
        batch_started = None
        last_ts = None
        for i in range(units):
            serial = self.next_serial(fac.code, plan.sku)
            serials.append(serial)
            dev_id = self._id("devices")
            t = start + timedelta(minutes=i * takt + self.rng.uniform(0, takt * 0.6))
            roll = self.rng.random()
            fail_stage = EventType.FUNCTIONAL_TEST if roll < 0.02 else EventType.FINAL_QA if roll < 0.03 else None
            if o.get("force_scrap_final_qa") and i < o["force_scrap_final_qa"]:
                fail_stage = EventType.FINAL_QA
            dev_fw = firmware
            if o.get("revoked_firmware_units") and i < o["revoked_firmware_units"]:
                dev_fw = "3.0.9"
            status = DeviceStatus.IN_PRODUCTION
            completed_at = None
            first_received = None
            stage_events: list[dict[str, Any]] = []
            for stage in PRODUCTION_STAGES:
                lo, hi = STAGE_MINUTES[stage]
                t = t + timedelta(minutes=self.rng.uniform(lo, hi))
                failed = stage == fail_stage
                stage_events.append(
                    self._event(
                        plan,
                        fac,
                        line_id,
                        dev_id,
                        serial,
                        stage,
                        t,
                        i,
                        EventResult.FAIL if failed else EventResult.PASS,
                        dev_fw if stage == EventType.FIRMWARE_FLASH else None,
                    )
                )
                if failed:
                    t = t + timedelta(minutes=self.rng.uniform(2, 6))
                    stage_events.append(
                        self._event(plan, fac, line_id, dev_id, serial, EventType.SCRAP, t, i, EventResult.FAIL, None)
                    )
                    status = DeviceStatus.SCRAPPED
                    scrapped += 1
                    break
            else:
                status = DeviceStatus.PASSED
                completed_at = t
                passed += 1
            # --- scenario / noise modifications on the event stream
            if (
                o.get("missing_after_flash")
                and o["missing_window"][0] <= stage_events[0]["event_timestamp"] < o["missing_window"][1]
                and status == DeviceStatus.PASSED
            ):
                stage_events = [
                    e for e in stage_events if e["stage_sequence"] <= STAGE_SEQUENCE[EventType.FIRMWARE_FLASH]
                ]
                status, completed_at = DeviceStatus.IN_PRODUCTION, None
                passed -= 1
                o.setdefault("missing_devices", []).append(serial)
            if o.get("clock_drift_station"):
                for e in stage_events:
                    if e["station_code"] == o["clock_drift_station"]:
                        e["event_timestamp"] -= timedelta(hours=2)
            if o.get("delay_window"):
                w0, w1, restart = o["delay_window"]
                for e in stage_events:
                    if w0 <= e["event_timestamp"] < w1:
                        e["received_at"] = restart + timedelta(seconds=self.rng.uniform(0, 1200))
            if o.get("clock_ahead_station"):
                for e in stage_events:
                    if e["station_code"] == o["clock_ahead_station"]:
                        e["event_timestamp"] = e["received_at"] + timedelta(minutes=self.rng.uniform(18, 26))
            first_received = min(e["received_at"] for e in stage_events)
            rows["production_events"].extend(stage_events)
            if o.get("duplicate_first_units") and i < o["duplicate_first_units"]:
                dup = dict(stage_events[-1])
                dup["id"] = self._id("production_events")
                dup["event_uid"] = event_uid(fac.partner, serial, EventType(dup["event_type"]), salt="retransmit")
                dup["received_at"] = dup["received_at"] + timedelta(minutes=37)
                rows["production_events"].append(dup)
            registry_fw = dev_fw
            if o.get("registry_fw_mismatch") and i < o["registry_fw_mismatch"]:
                registry_fw = "2.3.0"
            reached_flash = any(e["event_type"] == EventType.FIRMWARE_FLASH for e in stage_events)
            rows["devices"].append(
                {
                    "id": dev_id,
                    "serial_number": serial,
                    "product_model_id": self.maps.product_ids[plan.sku],
                    "batch_id": plan.id,
                    "status": status,
                    "firmware_version": registry_fw if reached_flash else None,
                    "registered_at": first_received,
                    "completed_at": completed_at,
                    "shipment_id": None,
                }
            )
            rows["device_components"].extend(
                [
                    {
                        "device_id": dev_id,
                        "component_type": ComponentType.MAINBOARD_ASSEMBLY,
                        "component_lot_id": mb_lot,
                        "installed_at": stage_events[min(2, len(stage_events) - 1)]["event_timestamp"],
                    },
                    {
                        "device_id": dev_id,
                        "component_type": ComponentType.BATTERY,
                        "component_lot_id": bat_lot,
                        "installed_at": stage_events[min(2, len(stage_events) - 1)]["event_timestamp"],
                    },
                    {
                        "device_id": dev_id,
                        "component_type": ComponentType.ENCLOSURE,
                        "component_lot_id": enc_lot,
                        "installed_at": stage_events[min(2, len(stage_events) - 1)]["event_timestamp"],
                    },
                ]
            )
            first_ts = min(e["event_timestamp"] for e in stage_events)
            batch_started = first_ts if batch_started is None else min(batch_started, first_ts)
            last_ts = (
                max(e["event_timestamp"] for e in stage_events)
                if last_ts is None
                else max(last_ts, max(e["event_timestamp"] for e in stage_events))
            )
        batch_row.update(
            {
                "completed_quantity": passed,
                "scrap_quantity": scrapped,
                "status": BatchStatus.COMPLETED,
                "started_at": batch_started,
                "completed_at": last_ts,
            }
        )
        if o.get("planned_override"):
            batch_row["planned_quantity"] = o["planned_override"]
        self.data.device_serials_by_batch[plan.id] = serials
        self.data.counters["devices"] += units
        self._meta[plan.id] = {
            "passed": passed,
            "scrapped": scrapped,
            "missing": o.get("missing_devices", []),
            "n_day": n_day,
        }

    def _event(
        self,
        plan: BatchPlan,
        fac: ref.FacilityDef,
        line_id: int,
        dev_id: int,
        serial: str,
        stage: EventType,
        ts: datetime,
        i: int,
        result: EventResult,
        fw: str | None,
    ) -> dict[str, Any]:
        return {
            "id": self._id("production_events"),
            "event_uid": event_uid(fac.partner, serial, stage),
            "event_type": stage,
            "stage_sequence": STAGE_SEQUENCE[stage],
            "device_id": dev_id,
            "batch_id": plan.id,
            "production_line_id": line_id,
            "station_code": station_code(plan.line_code, stage, i),
            "result": result,
            "firmware_version": fw,
            "event_timestamp": ts,
            "received_at": self.received_at(fac.partner, ts, fac),
            "source_channel": PARTNER_CHANNEL[fac.partner],
            "ingestion_record_id": None,
            "attributes": {},
        }

    # ------------------------------------------------------------------ shipments / partner side
    def _shipments(self) -> None:
        rows = self.data.rows
        devices_by_batch: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for dev in rows["devices"]:
            devices_by_batch[dev["batch_id"]].append(dev)
        excluded = self.excluded_shipment_batches
        for fac in ref.FACILITIES:
            for d in self.days[1:]:
                prev = d - timedelta(days=1)
                batches = [
                    p
                    for p in self.data.batches
                    if p.facility.code == fac.code and p.day == prev and p.reserved is None and p.id not in excluded
                ]
                lines = [
                    (p, [dv for dv in devices_by_batch[p.id] if dv["status"] == DeviceStatus.PASSED]) for p in batches
                ]
                lines = [(p, devs) for p, devs in lines if devs]
                if not lines:
                    continue
                sid = self._id("shipments")
                dispatched = local_dt(fac, d, time(16, 0)) + timedelta(minutes=self.rng.uniform(0, 50))
                rows["shipments"].append(
                    {
                        "id": sid,
                        "shipment_number": f"SHP-{fac.code[-2:]}-{d:%y%m%d}-01",
                        "facility_id": self.maps.facility_ids[fac.code],
                        "destination_code": self.rng.choice(ref.DESTINATIONS),
                        "carrier": self.rng.choice(ref.CARRIERS),
                        "status": ShipmentStatus.IN_TRANSIT
                        if d >= self.anchor - timedelta(days=2)
                        else ShipmentStatus.DELIVERED,
                        "dispatched_at": dispatched,
                        "source_channel": PARTNER_CHANNEL[fac.partner],
                        "created_at": dispatched,
                    }
                )
                for p, devs in lines:
                    rows["shipment_lines"].append(
                        {
                            "id": self._id("shipment_lines"),
                            "shipment_id": sid,
                            "work_order_id": p.work_order_id,
                            "batch_id": p.id,
                            "product_model_id": self.maps.product_ids[p.sku],
                            "quantity_shipped": len(devs),
                        }
                    )
                    for dv in devs:
                        dv["status"] = DeviceStatus.SHIPPED
                        dv["shipment_id"] = sid

    def _partner_reports(self) -> None:
        meta = self._meta
        for p in self.data.batches:
            if p.facility.partner not in ("ACW", "SPA") or p.day >= self.anchor or p.reserved == "S3":
                continue
            m = meta.get(p.id)
            if m is None:
                continue
            completed = m["passed"] + len(m["missing"])  # the partner MES saw every unit (Scenario 2)
            completed += self.report_adjustments.get(p.id, 0)
            hour = time(2, 35) if p.facility.partner == "ACW" else time(1, 0)
            self.data.rows["partner_production_reports"].append(
                {
                    "id": self._id("partner_production_reports"),
                    "partner_id": self.maps.partner_ids[p.facility.partner],
                    "facility_code": p.facility.code,
                    "line_code": p.line_code,
                    "work_order_number": p.work_order_number,
                    "production_date": p.day,
                    "shift": "ALL",
                    "reported_completed": completed,
                    "reported_scrap": m["scrapped"],
                    "facility_id": self.maps.facility_ids[p.facility.code],
                    "production_line_id": self.maps.line_ids[p.line_code],
                    "work_order_id": p.work_order_id,
                    "ingestion_record_id": None,
                    "received_at": local_dt(p.facility, p.day + timedelta(days=1), hour),
                }
            )

    def _manifests(self) -> None:
        for p in self.data.batches:
            if p.facility.partner != "NDS" or p.day >= self.anchor or p.reserved is not None:
                continue
            reported = local_dt(p.facility, p.day, time(23, 10))
            for serial in self.data.device_serials_by_batch.get(p.id, []):
                self.data.rows["partner_serial_manifests"].append(
                    {
                        "id": self._id("partner_serial_manifests"),
                        "partner_id": self.maps.partner_ids["NDS"],
                        "batch_number": p.number,
                        "work_order_number": p.work_order_number,
                        "serial_number": serial,
                        "reported_at": reported,
                        "ingestion_record_id": None,
                    }
                )

    # ------------------------------------------------------------------ integration traffic history
    def _traffic(self) -> None:
        rows = self.data.rows
        start = datetime.combine(self.days[0], time(0), tzinfo=UTC)
        end = self.seed_now
        burst = self.burst_window
        kag = self.maps.integration_ids["KAG-REST-PULL"]
        t = start
        while t < end:
            in_burst = burst[0] <= t < burst[1]
            attempts = 1
            while True:
                fail = self.rng.random() < (0.42 if in_burst else 0.004)
                status = self.rng.choice([503, 503, 504, 500]) if fail else 200
                latency = int(self.rng.uniform(2200, 9500) if in_burst else self.rng.lognormvariate(4.7, 0.35))
                rows["api_request_logs"].append(
                    self._log(
                        kag,
                        "KAG",
                        RequestDirection.OUTBOUND,
                        "GET",
                        "simulator://kag/v2/production-events?page=1",
                        status,
                        latency,
                        attempts,
                        t,
                        0 if fail else self.rng.randint(5, 60),
                    )
                )
                if not fail or attempts >= 5:
                    break
                attempts += 1
            t += timedelta(minutes=5)
        # Push integrations log one delivery per ~5 minutes while their shifts run.
        for code, partner, method, endpoint in (
            ("NDS-WEBHOOK", "NDS", "POST", "/api/v1/partnersync/webhooks/NDS"),
            ("SPA-EVENT-STREAM", "SPA", "STREAM", "stream://spa/production-events"),
        ):
            iid = self.maps.integration_ids[code]
            stall = self.stream_stall if partner == "SPA" else None
            t = start
            while t < end:
                local_hour = t.astimezone(
                    ZoneInfo(ref.FACILITY_BY_CODE["FAC-05" if partner == "NDS" else "FAC-07"].timezone)
                ).hour
                if 6 <= local_hour < 23 and not (stall and stall[0] <= t < stall[1]):
                    status = 200 if self.rng.random() > 0.002 else 500
                    rows["api_request_logs"].append(
                        self._log(
                            iid,
                            partner,
                            RequestDirection.INBOUND,
                            method,
                            endpoint,
                            status,
                            int(self.rng.lognormvariate(3.4, 0.4)),
                            1,
                            t,
                            self.rng.randint(3, 40),
                        )
                    )
                t += timedelta(minutes=5)
        spa_upload = self.maps.integration_ids["SPA-JSON-UPLOAD"]
        for d in self.days:
            at = local_dt(ref.FACILITY_BY_CODE["FAC-07"], d + timedelta(days=1), time(1, 0))
            if at < end:
                rows["api_request_logs"].append(
                    self._log(
                        spa_upload,
                        "SPA",
                        RequestDirection.INBOUND,
                        "POST",
                        "/api/v1/partnersync/uploads",
                        200,
                        int(self.rng.uniform(300, 900)),
                        1,
                        at,
                        6,
                    )
                )
        self._historical_runs()

    def _log(
        self,
        iid: int,
        partner: str,
        direction: RequestDirection,
        method: str,
        endpoint: str,
        status: int | None,
        latency: int,
        attempt: int,
        at: datetime,
        records: int,
    ) -> dict[str, Any]:
        outcome = (
            RequestOutcome.SUCCESS
            if status == 200
            else RequestOutcome.SERVER_ERROR
            if status and status >= 500
            else RequestOutcome.CLIENT_ERROR
        )
        return {
            "id": self._id("api_request_logs"),
            "integration_id": iid,
            "partner_id": self.maps.partner_ids[partner],
            "direction": direction,
            "http_method": method,
            "endpoint": endpoint,
            "status_code": status,
            "latency_ms": max(5, latency),
            "attempt": attempt,
            "outcome": outcome,
            "request_id": f"h{self._ids['api_request_logs']:08x}",
            "error_message": None if status == 200 else "upstream_error",
            "records_in_payload": records,
            "requested_at": at,
        }

    def _historical_runs(self) -> None:
        """Aggregate ingestion-run history (per hour for streaming channels, per file for batch channels)."""
        buckets: dict[tuple[str, datetime], int] = defaultdict(int)
        acw_files: dict[tuple[str, date], int] = defaultdict(int)
        facility_by_line = {
            self.maps.line_ids[f"{f.code.replace('-', '')}-L{i + 1:02d}"]: f
            for f in ref.FACILITIES
            for i in range(ref.LINES_PER_FACILITY)
        }
        for e in self.data.rows["production_events"]:
            fac = facility_by_line[e["production_line_id"]]
            if fac.partner == "ACW":
                acw_files[(fac.code, e["received_at"].astimezone(ZoneInfo(fac.timezone)).date())] += 1
            else:
                code = {"KAG": "KAG-REST-PULL", "NDS": "NDS-WEBHOOK", "SPA": "SPA-EVENT-STREAM"}[fac.partner]
                buckets[(code, e["received_at"].replace(minute=0, second=0, microsecond=0))] += 1
        partner_of = {i.code: i.partner for i in ref.INTEGRATIONS}
        for (code, hour), n in sorted(buckets.items()):
            self._run(
                code,
                partner_of[code],
                SourceChannel(PARTNER_CHANNEL[partner_of[code]].value),
                hour,
                hour + timedelta(minutes=59),
                n,
                f"{code.lower()}:{hour:%Y%m%dT%H}",
            )
        for (fac_code, day), n in sorted(acw_files.items()):
            arrived = local_dt(ref.FACILITY_BY_CODE[fac_code], day, time(2, 30))
            self._run(
                "ACW-CSV-BATCH",
                "ACW",
                SourceChannel.CSV_BATCH,
                arrived,
                arrived + timedelta(minutes=2),
                n,
                f"ACW_{fac_code}_events_{day - timedelta(days=1):%Y%m%d}.csv",
            )
        for r in self.data.rows["partner_production_reports"]:
            code = "ACW-CSV-BATCH" if r["facility_code"] in ("FAC-03", "FAC-04") else "SPA-JSON-UPLOAD"
            key = (code, r["facility_code"], r["production_date"])
            if key in getattr(self, "_summary_runs", set()):
                continue
            self._summary_runs = getattr(self, "_summary_runs", set()) | {key}
            n = sum(
                1
                for x in self.data.rows["partner_production_reports"]
                if x["facility_code"] == r["facility_code"] and x["production_date"] == r["production_date"]
            )
            channel = SourceChannel.CSV_BATCH if code == "ACW-CSV-BATCH" else SourceChannel.JSON_UPLOAD
            self._run(
                code,
                "ACW" if code == "ACW-CSV-BATCH" else "SPA",
                channel,
                r["received_at"],
                r["received_at"] + timedelta(seconds=20),
                n,
                f"{r['facility_code']}_summary_{r['production_date']:%Y%m%d}.{('csv' if channel == SourceChannel.CSV_BATCH else 'json')}",
                record_type=RecordType.PRODUCTION_SUMMARY,
            )

    def _run(
        self,
        code: str,
        partner: str,
        channel: SourceChannel,
        started: datetime,
        finished: datetime,
        n: int,
        source: str,
        record_type: RecordType = RecordType.PRODUCTION_EVENT,
    ) -> None:
        rid = self._id("ingestion_runs")
        self.data.rows["ingestion_runs"].append(
            {
                "id": rid,
                "run_uid": f"ING-H{rid:07d}",
                "integration_id": self.maps.integration_ids[code],
                "partner_id": self.maps.partner_ids[partner],
                "channel": channel,
                "record_type": record_type,
                "source_name": source[:255],
                "content_sha256": None,
                "schema_version": None,
                "status": RunStatus.COMPLETED,
                "records_received": n,
                "records_accepted": n,
                "records_rejected": 0,
                "records_duplicate": 0,
                "started_at": started,
                "finished_at": finished,
                "triggered_by": "historical-load",
                "error_summary": None,
            }
        )
