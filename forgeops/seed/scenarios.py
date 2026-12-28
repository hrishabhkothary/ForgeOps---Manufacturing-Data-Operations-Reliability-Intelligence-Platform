"""Demonstration scenarios replayed through the real services on a frozen, chronological clock.

    S1 Duplicate serial number        NDS webhook events collide with KAG-registered serials
    S2 Missing production events      ACW MES gateway outage dropped later-stage events (FAC-03)
    S3 Partner schema change          ACW FAC-04 daily CSV switched to an undocumented v3 layout
    S4 Delayed data synchronisation   SPA stream connector stalled for ~6 h (FAC-07)
    S5 API failure burst              Kestrel REST API returned 5xx for 45 minutes
    S6 Production/shipment mismatch   NDS ASN declared the planned, not the packed, quantity
    S7 Incorrect event sequence       SPA test-station clock 2 h behind (FAC-08)

Plus "noise" findings so every data-quality rule has realistic data.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit
from forgeops.common.timeutils import frozen_time, utcnow
from forgeops.config import PROJECT_ROOT
from forgeops.core import incidents, rca
from forgeops.db.enums import (
    AllocationStatus,
    AuditSource,
    DetectionMethod,
    DlqStatus,
    EventType,
    EvidenceType,
    FindingStatus,
    FindingVerification,
    IntegrationMethod,
    Priority,
    RcaStatus,
    ReconType,
    RecordType,
    ResolutionCode,
    RootCauseCategory,
    RootCauseStatus,
    Severity,
    TicketCategory,
    TicketSource,
    TicketStatus,
    TicketType,
)
from forgeops.db.models import (
    DataQualityFinding,
    DataQualityRule,
    DeadLetterEvent,
    SerialAllocation,
    SupportTicket,
    User,
)
from forgeops.partnersync import partner_formats as fmt
from forgeops.partnersync.connectors import dead_letter_fetch, handle_webhook, ingest_file
from forgeops.partnersync.credentials import sign_webhook
from forgeops.partnersync.pipeline import get_integration
from forgeops.partnersync.reconciliation import run_reconciliation
from forgeops.partnersync.simulator import device_events, serial_for
from forgeops.quality.engine import run_data_quality, update_finding
from forgeops.security.auth_service import principal_for_user
from forgeops.security.rbac import SYSTEM_PRINCIPAL, Principal
from forgeops.seed import reference_data as ref
from forgeops.seed.baseline import BaselineGenerator, BatchPlan, local_dt

DEMO_DIR = PROJECT_ROOT / "data" / "demo"


@dataclass
class Action:
    at: datetime
    label: str
    fn: Callable[[], Any]


class ScenarioRunner:
    def __init__(self, session: Session, gen: BaselineGenerator):
        self.s = session
        self.gen = gen
        self.anchor = gen.anchor
        self.rng = random.Random(gen.rng.random())
        self.actions: list[Action] = []
        self.tickets: dict[str, str] = {}  # scenario key -> ticket number
        self.facts: dict[str, Any] = {}
        users = {u.username: u for u in session.scalars(select(User))}
        self.users = {name: principal_for_user(u, source=AuditSource.CLI) for name, u in users.items()}
        self.system = SYSTEM_PRINCIPAL.with_source(AuditSource.SYSTEM)

    # ------------------------------------------------------------------ helpers
    def utc(self, days_before: int, hh: int, mm: int = 0) -> datetime:
        return datetime.combine(self.anchor - timedelta(days=days_before), time(hh, mm), tzinfo=UTC)

    def local(self, fac_code: str, days_before: int, hh: int, mm: int = 0) -> datetime:
        return local_dt(ref.FACILITY_BY_CODE[fac_code], self.anchor - timedelta(days=days_before), time(hh, mm))

    def has_day(self, days_before: int) -> bool:
        return days_before <= self.gen.profile.days

    def add(self, at: datetime, label: str, fn: Callable[[], Any]) -> None:
        self.actions.append(Action(at, label, fn))

    def u(self, username: str) -> Principal:
        return self.users[username]

    def run(self) -> dict[str, Any]:
        self.plan()
        executed = []
        for action in sorted(self.actions, key=lambda a: a.at):
            with frozen_time(action.at):
                action.fn()
                self.s.flush()
            executed.append(f"{action.at:%Y-%m-%d %H:%M} {action.label}")
        return {"actions": len(executed), "tickets": self.tickets, "facts": self.facts}

    def finding(self, rule_code: str, contains: str) -> DataQualityFinding | None:
        return self.s.scalar(
            select(DataQualityFinding)
            .join(DataQualityRule)
            .where(DataQualityRule.rule_code == rule_code, DataQualityFinding.entity_ref.contains(contains))
            .limit(1)
        )

    def link_finding(self, ticket_key: str, finding: DataQualityFinding | None, actor: Principal) -> None:
        if finding is None or ticket_key not in self.tickets:
            return
        number = self.tickets[ticket_key]
        incidents.add_evidence(
            self.s,
            actor,
            number,
            evidence_type=EvidenceType.DQ_FINDING,
            reference=finding.finding_number,
            title=f"Data-quality finding {finding.finding_number}",
            description=finding.summary,
        )
        ticket = self.s.scalar(select(SupportTicket).where(SupportTicket.ticket_number == number))
        finding.ticket_id = ticket.id
        if finding.status == FindingStatus.OPEN:
            finding.status = FindingStatus.IN_PROGRESS

    def burst_stats(self) -> tuple[int, float, int]:
        """S5: (error %, p95 latency in seconds, dead-lettered pages) measured from the logged traffic."""
        b0, b1 = self.gen.burst_window
        row = self.s.execute(
            text(
                "SELECT count(*), count(*) FILTER (WHERE l.outcome <> 'SUCCESS'),"
                " percentile_cont(0.95) WITHIN GROUP (ORDER BY l.latency_ms)"
                " FROM api_request_logs l JOIN partner_integrations i ON i.id = l.integration_id"
                " WHERE i.integration_code = 'KAG-REST-PULL' AND l.requested_at >= :b0 AND l.requested_at < :b1"
            ),
            {"b0": b0, "b1": b1},
        ).one()
        total, failed, p95 = int(row[0] or 0), int(row[1] or 0), float(row[2] or 0)
        pct = round(100 * failed / total) if total else 0
        return pct, round(p95 / 1000, 1), len(self.facts.get("s5_dlq", []))

    def batch_outcome(self, batch_number: str) -> tuple[int, int]:
        """(completed, scrapped) devices of a batch, counted from its production events."""
        row = self.s.execute(
            text(
                "SELECT count(DISTINCT e.device_id) FILTER (WHERE e.event_type = 'PACKAGING' AND e.result = 'PASS'),"
                " count(DISTINCT e.device_id) FILTER (WHERE e.event_type = 'SCRAP')"
                " FROM production_events e JOIN production_batches b ON b.id = e.batch_id"
                " WHERE b.batch_number = :b"
            ),
            {"b": batch_number},
        ).one()
        return int(row[0]), int(row[1])

    def ticket_by_recurrence(self, prefix: str) -> SupportTicket | None:
        return self.s.scalar(
            select(SupportTicket)
            .where(SupportTicket.recurrence_key.startswith(prefix))
            .order_by(SupportTicket.id.desc())
            .limit(1)
        )

    # ------------------------------------------------------------------ plan
    def plan(self) -> None:
        days_dq = min(self.gen.profile.days, 14)
        for n in range(days_dq, 0, -1):
            self.add(
                self.utc(n, 6, 0),
                f"scheduled data-quality run (A-{n})",
                lambda: run_data_quality(self.s, triggered_by="scheduler", actor=self.system),
            )
        self.s3_noise_files()
        self.scenario_5()
        self.scenario_6()
        self.scenario_7()
        self.scenario_1()
        self.scenario_2()
        self.scenario_4()
        self.scenario_3()
        self.noise_resolutions()
        self.add(
            self.utc(0, 9, 0),
            "final data-quality run",
            lambda: run_data_quality(self.s, triggered_by="scheduler", actor=self.system),
        )
        self.add(self.utc(0, 9, 5), "reconciliation runs", self.final_reconciliations)

    # ------------------------------------------------------------------ pipeline-driven noise
    def _ingest(
        self, username: str, partner: str, filename: str, content: bytes, record_type: RecordType
    ) -> Callable[[], Any]:
        """Bind every value now (avoids late-binding closures when actions run later)."""
        return lambda: ingest_file(self.s, self.u(username), partner, filename, content, record_type=record_type)

    def s3_noise_files(self) -> None:
        acw_fac3 = [p for p in self.gen.data.batches if p.facility.code == "FAC-03" and p.line_index == 0]
        if self.has_day(12):
            p12 = next(b for b in acw_fac3 if self.gen.day_index(b.day) == 12)
            rows = [
                {
                    "production_date": p12.day,
                    "facility_code": "FAC-03",
                    "line_code": "FAC03-L09",
                    "work_order_number": p12.work_order_number,
                    "shift": "B",
                    "completed_qty": 14,
                    "scrap_qty": 0,
                }
            ]
            self.add(
                self.local("FAC-03", 11, 3, 10),
                "ACW correction file with unknown line (DQ-006)",
                self._ingest(
                    "analyst2",
                    "ACW",
                    f"ACW_FAC-03_summary_correction_{p12.day:%Y%m%d}.csv",
                    fmt.to_csv([fmt.acw_summary_v2(r) for r in rows], fmt.ACW_SUMMARY_V2_HEADER),
                    RecordType.PRODUCTION_SUMMARY,
                ),
            )
        if self.has_day(9):
            p9 = next(b for b in acw_fac3 if self.gen.day_index(b.day) == 9)
            rows = [
                {
                    "production_date": p9.day,
                    "facility_code": "FAC-03",
                    "line_code": p9.line_code,
                    "work_order_number": p9.work_order_number,
                    "shift": "A",
                    "completed_qty": 3,
                    "scrap_qty": -2,
                }
            ]
            self.add(
                self.local("FAC-03", 8, 3, 20),
                "ACW shift adjustment with negative scrap (DQ-007)",
                self._ingest(
                    "analyst2",
                    "ACW",
                    f"ACW_FAC-03_summary_shift_adjustment_{p9.day:%Y%m%d}.csv",
                    fmt.to_csv([fmt.acw_summary_v2(r) for r in rows], fmt.ACW_SUMMARY_V2_HEADER),
                    RecordType.PRODUCTION_SUMMARY,
                ),
            )
        if self.has_day(6):
            p = next(
                b
                for b in self.gen.data.batches
                if b.facility.code == "FAC-07" and b.line_index == 0 and self.gen.day_index(b.day) == 6
            )
            meta = self.gen._meta[p.id]
            # Re-sent copy of the day's summary (identical -> DUPLICATE, ignored) plus three late-shift
            # records exported without the partner identifier (rejected -> DQ-004).
            valid = fmt.spa_summary(
                {
                    "production_date": p.day,
                    "facility_code": "FAC-07",
                    "line_code": p.line_code,
                    "work_order_number": p.work_order_number,
                    "shift": "ALL",
                    "completed_qty": meta["passed"] + len(meta["missing"]),
                    "scrap_qty": meta["scrapped"],
                }
            )
            records = [valid]
            for qty in (1, 2, 1):
                bad = dict(valid, shift="C", completed=qty, scrap=0)
                bad.pop("partner")
                records.append(bad)
            self.add(
                self.local("FAC-07", 5, 1, 30),
                "SPA summary upload with missing partner ids (DQ-004)",
                self._ingest(
                    "analyst3",
                    "SPA",
                    f"SPA_FAC-07_late_shift_summary_{p.day:%Y%m%d}.json",
                    json.dumps(records).encode(),
                    RecordType.PRODUCTION_SUMMARY,
                ),
            )

    # ------------------------------------------------------------------ S5 API failure burst
    def scenario_5(self) -> None:
        b0, b1 = self.gen.burst_window
        integration = get_integration(self.s, "KAG", method=IntegrationMethod.REST_API)
        dlq_times = [b0 + timedelta(minutes=m) for m in (5, 12, 20, 26, 33, 41)]

        def dead_letter(ts: datetime) -> Callable[[], Any]:
            def fn() -> None:
                ev = dead_letter_fetch(
                    self.s,
                    integration,
                    None,
                    "simulator://kag/v2/production-events",
                    {"since": (ts - timedelta(minutes=5)).isoformat(), "page": 1, "page_size": 20},
                    503,
                    '{"error": "service_unavailable"}',
                    5,
                    at=ts,
                )
                self.facts.setdefault("s5_dlq", []).append(ev.dlq_uid)

            return fn

        for ts in dlq_times:
            self.add(ts, "S5 page fetch exhausted retries -> DLQ", dead_letter(ts))

        def open_ticket() -> None:
            pct, p95, _ = self.burst_stats()
            t = incidents.create_ticket(
                self.s,
                self.system,
                title=f"Kestrel REST API error burst - {pct}% of polls failing, p95 latency {p95} s",
                description=(
                    "Automated alert from the PartnerSync integration monitor: the Kestrel production-events "
                    "API (KAG-REST-PULL) started returning HTTP 503/504 at 09:00 UTC. Retries with exponential "
                    "backoff are exhausting on some pages and the affected pages are being dead-lettered for "
                    "replay. Integration health: DOWN."
                ),
                category=TicketCategory.INTEGRATION_FAILURE,
                severity=Severity.SEV2,
                source=TicketSource.INTEGRATION_MONITOR,
                partner_code="KAG",
                recurrence_key="INTEGRATION|KAG|HTTP_503",
                incident=incidents.IncidentInfo(
                    impact_summary="Kestrel production events delayed; 6 pages dead-lettered",
                    business_impact="Real-time visibility of FAC-01/FAC-02 output paused "
                    "for 45 minutes; no data loss expected after replay.",
                    affected_records=6,
                    impact_started_at=b0,
                    detection_method=DetectionMethod.AUTOMATED_MONITORING,
                    affected_systems=["PartnerSync REST connector", "Kestrel API"],
                ),
            )
            self.tickets["S5"] = t.ticket_number

        self.add(b0 + timedelta(minutes=12), "S5 integration monitor raises incident", open_ticket)
        n = lambda: self.tickets["S5"]  # noqa: E731
        a = self.u("analyst")
        self.add(
            b0 + timedelta(minutes=20), "S5 assign", lambda: incidents.assign(self.s, self.u("admin"), n(), "analyst")
        )
        self.add(
            b0 + timedelta(minutes=22),
            "S5 investigate",
            lambda: incidents.transition(
                self.s,
                a,
                n(),
                TicketStatus.INVESTIGATING,
                note=f"Error rate {self.burst_stats()[0]}% since 09:00 UTC, all 5xx from Kestrel's gateway; our "
                "requests and credentials unchanged. Cursor is not advanced on failed pages, so no events are skipped.",
            ),
        )
        self.add(
            b0 + timedelta(minutes=35),
            "S5 waiting",
            lambda: incidents.transition(
                self.s,
                a,
                n(),
                TicketStatus.WAITING_FOR_PARTNER,
                note="Kestrel integration desk confirmed an unannounced API gateway maintenance window.",
            ),
        )
        self.add(
            b1 + timedelta(minutes=5),
            "S5 back",
            lambda: incidents.transition(
                self.s,
                a,
                n(),
                TicketStatus.INVESTIGATING,
                note="Kestrel API healthy again since 09:45 UTC; polls succeeding. Verifying event completeness.",
            ),
        )

        def recover() -> None:
            for uid in self.facts.get("s5_dlq", []):
                ev = self.s.scalar(select(DeadLetterEvent).where(DeadLetterEvent.dlq_uid == uid))
                ev.status = DlqStatus.REPROCESSED
                ev.resolved_by = "analyst"
                ev.resolved_at = utcnow()
                ev.next_retry_at = None
                ev.resolution_note = (
                    "Recovered: the events of this window were re-delivered by the 09:50 UTC poll "
                    "(cursor was not advanced during the failures); EXPECTED_VS_RECEIVED_EVENTS "
                    "reconciliation for FAC-01/FAC-02 showed no gaps."
                )
                record_audit(
                    self.s,
                    actor=a,
                    action="partnersync.dlq.reprocess",
                    entity_type="dead_letter",
                    entity_id=uid,
                    details={"success": True, "method": "recovered_by_subsequent_poll"},
                )

        self.add(b1 + timedelta(minutes=20), "S5 DLQ recovered", recover)
        self.add(
            b1 + timedelta(minutes=45),
            "S5 resolve",
            lambda: incidents.transition(
                self.s,
                a,
                n(),
                TicketStatus.RESOLVED,
                resolution_code=ResolutionCode.PARTNER_FIXED,
                resolution_notes="Partner gateway maintenance ended 09:45 UTC. All dead-lettered pages recovered by the "
                "next successful poll; reconciliation confirms complete data for the window.",
            ),
        )
        self.add(self.utc(3, 9, 0), "S5 RCA", lambda: self.rca_s5(a))
        self.add(
            self.utc(3, 9, 30), "S5 RCA review", lambda: rca.change_rca_status(self.s, a, n(), RcaStatus.IN_REVIEW)
        )
        self.add(
            self.utc(3, 11, 0),
            "S5 RCA approve",
            lambda: rca.change_rca_status(
                self.s, self.u("admin"), n(), RcaStatus.APPROVED, reviewer_note="Approved - follow-up actions tracked."
            ),
        )
        self.add(
            self.utc(3, 12, 0),
            "S5 close",
            lambda: incidents.transition(self.s, a, n(), TicketStatus.CLOSED, note="RCA approved; closing."),
        )

    def rca_s5(self, actor: Principal) -> None:
        b0, b1 = self.gen.burst_window
        pct, _, pages = self.burst_stats()
        doc = rca.RcaDocument(
            incident_summary=(
                "Between 09:00 and 09:45 UTC the Kestrel (KAG) production-events API returned HTTP "
                f"5xx errors for {pct}% of ForgeOps polls. {pages} page fetches exhausted their retries and were "
                "dead-lettered; all were recovered after the partner API recovered."
            ),
            business_impact=(
                "Real-time production visibility for FAC-01 and FAC-02 was delayed by up to 60 minutes. "
                "No production records were lost or duplicated."
            ),
            initial_observations=(
                "Integration health flipped to DOWN; error responses originated from the partner "
                "gateway (HTTP 503 'service_unavailable'); latency rose from ~110 ms to 2-9 s."
            ),
            timeline=[
                rca.TimelineEntry(at=b0, description="First HTTP 503 from Kestrel API", source="api_request_logs"),
                rca.TimelineEntry(
                    at=b0 + timedelta(minutes=12),
                    description="Integration monitor raised incident",
                    source="PartnerSync",
                ),
                rca.TimelineEntry(
                    at=b0 + timedelta(minutes=35),
                    description="Partner confirmed unannounced gateway maintenance",
                    source="Kestrel integration desk",
                ),
                rca.TimelineEntry(at=b1, description="Partner API healthy again", source="api_request_logs"),
                rca.TimelineEntry(
                    at=b1 + timedelta(minutes=20),
                    description="Dead-lettered pages recovered",
                    source="dead_letter_events",
                ),
            ],
            evidence=[
                rca.EvidenceItem(ref="E1", description="5-minute error-rate buckets for KAG-REST-PULL (SQL-19)"),
                rca.EvidenceItem(ref="E2", description="Six FETCH_FAILURE dead-letter entries, all recovered"),
                rca.EvidenceItem(ref="E3", description="Partner confirmation of maintenance (e-mail reference)"),
            ],
            sql_queries=[
                rca.SqlQueryItem(
                    label="API error burst detection",
                    query_id="SQL-19",
                    purpose="Quantify failure rate and latency by 5-minute bucket",
                    result_summary="09:00-09:45 UTC: 38-47% failures; normal before and after",
                )
            ],
            findings=[
                rca.RcaFinding(
                    statement="Failures were HTTP 5xx returned by the partner gateway, not network "
                    "or authentication errors",
                    verification=FindingVerification.CONFIRMED,
                    evidence_refs=["E1"],
                ),
                rca.RcaFinding(
                    statement="No data was lost: the cursor is only advanced after a fully successful poll",
                    verification=FindingVerification.CONFIRMED,
                    evidence_refs=["E2", "SQL-19"],
                ),
            ],
            root_cause=(
                "Kestrel performed unannounced maintenance on its API gateway. The maintenance was not "
                "communicated through the partner change-notification process."
            ),
            root_cause_status=RootCauseStatus.CONFIRMED,
            root_cause_category=RootCauseCategory.PARTNER_CHANGE,
            resolution="Partner completed maintenance; ForgeOps retries and dead-letter replay recovered every page.",
            preventive_actions=[
                rca.PreventiveAction(
                    action="Add Kestrel maintenance calendar feed to the integration "
                    "runbook and suppress alerts during announced windows",
                    owner="Partner Integration Manager",
                    status="IN_PROGRESS",
                ),
                rca.PreventiveAction(
                    action="Remind Kestrel of the 72 h change-notification SLA",
                    owner="Vendor Management",
                    status="DONE",
                ),
            ],
        )
        rca.save_rca(self.s, actor, self.tickets["S5"], doc)

    # ------------------------------------------------------------------ S6 shipment mismatch
    def scenario_6(self) -> None:
        plan: BatchPlan | None = self.gen.scenario_slots.get("S6")
        if plan is None:
            return
        dispatched = self.local("FAC-06", 5, 16, 20)

        def send_asn() -> None:
            line = {
                "work_order_number": plan.work_order_number,
                "batch_number": plan.number,
                "sku": plan.sku,
                "quantity": plan.planned,
            }
            data = fmt.nds_asn_data(
                f"SHP-06-{dispatched:%y%m%d}-02", "FAC-06", "DC-FRA", "Polaris Freight", dispatched, [line]
            )
            body = json.dumps(
                fmt.nds_envelope("wh_asn_" + plan.number.lower(), "shipment.dispatched", data, dispatched)
            ).encode()
            out = handle_webhook(self.s, "NDS", body, sign_webhook("NDS", body), received_at=dispatched)
            self.facts["s6_asn_run"] = out.run_uid
            self.facts["s6_shipment"] = data["asn"]

        self.add(dispatched, "S6 NDS advance shipping notice", send_asn)

        def pick_up() -> None:
            t = self.ticket_by_recurrence("DQ|DQ-009|NDS|FAC-06")
            if t is not None:
                self.tickets["S6"] = t.ticket_number
                incidents.assign(self.s, self.u("admin"), t.ticket_number, "analyst2")

        self.add(self.utc(4, 7, 10), "S6 assign auto-raised incident", pick_up)
        a2 = self.u("analyst2")

        def investigate() -> None:
            if not self.tickets.get("S6"):
                return
            completed, scrapped = self.batch_outcome(plan.number)
            incidents.transition(
                self.s,
                a2,
                self.tickets["S6"],
                TicketStatus.INVESTIGATING,
                note=f"ASN {self.facts.get('s6_shipment')} declares {plan.planned} units for batch {plan.number}; "
                f"production shows {scrapped} unit(s) scrapped, so only {completed} good units exist.",
            )

        self.add(self.utc(4, 7, 30), "S6 investigate", investigate)
        self.add(
            self.utc(4, 11, 0),
            "S6 waiting",
            lambda: (
                self.tickets.get("S6")
                and incidents.transition(
                    self.s,
                    a2,
                    self.tickets["S6"],
                    TicketStatus.WAITING_FOR_PARTNER,
                    note="Asked Nordhavn to confirm how the WMS derives the ASN quantity.",
                )
            ),
        )
        self.add(
            self.utc(3, 8, 0),
            "S6 partner replied",
            lambda: (
                self.tickets.get("S6")
                and incidents.transition(
                    self.s,
                    a2,
                    self.tickets["S6"],
                    TicketStatus.INVESTIGATING,
                    note="Nordhavn: their WMS copies the work-order planned quantity into the ASN when the packing scan "
                    "is not closed. Correction of the ASN is pending their approval.",
                )
            ),
        )
        self.add(self.utc(3, 10, 0), "S6 RCA draft", lambda: self.tickets.get("S6") and self.rca_s6(a2, plan))

    def rca_s6(self, actor: Principal, plan: BatchPlan) -> None:
        completed, scrapped = self.batch_outcome(plan.number)
        gap = plan.planned - completed
        doc = rca.RcaDocument(
            incident_summary=(
                f"Shipment {self.facts.get('s6_shipment')} declared {plan.planned} units of batch "
                f"{plan.number} while production completed {completed} ({scrapped} unit(s) scrapped)."
            ),
            business_impact=(
                f"Downstream inventory at DC-FRA expects {gap} unit(s) that do not exist; risk of allocating "
                "phantom stock to customer orders."
            ),
            initial_observations="DQ-009 flagged the batch; devices linked to the shipment = completed units.",
            timeline=[
                rca.TimelineEntry(
                    at=self.local("FAC-06", 5, 16, 20), description="ASN received via webhook", source="NDS-WEBHOOK"
                ),
                rca.TimelineEntry(
                    at=self.utc(4, 6, 0), description="DQ-009 finding and incident raised", source="Data Quality Engine"
                ),
            ],
            evidence=[
                rca.EvidenceItem(ref="E1", description="Production vs shipment reconciliation (SQL-17)"),
                rca.EvidenceItem(ref="E2", description=f"{scrapped} SCRAP event(s) for the batch"),
            ],
            sql_queries=[
                rca.SqlQueryItem(
                    label="Production vs shipment per batch",
                    query_id="SQL-17",
                    purpose="Compare dispatched and completed quantities",
                    result_summary=f"{plan.number}: shipped {plan.planned}, completed {completed}",
                )
            ],
            findings=[
                rca.RcaFinding(
                    statement="Shipped quantity equals the planned quantity, not the packed quantity",
                    verification=FindingVerification.CONFIRMED,
                    evidence_refs=["E1", "E2"],
                ),
                rca.RcaFinding(
                    statement="The partner WMS copies the planned quantity when the packing scan is not closed",
                    verification=FindingVerification.SUSPECTED,
                    evidence_refs=[],
                ),
            ],
            root_cause="Suspected: Nordhavn WMS derives the ASN quantity from the work-order plan when packing is open.",
            root_cause_status=RootCauseStatus.SUSPECTED,
            root_cause_category=RootCauseCategory.PARTNER_CHANGE,
            resolution=f"Pending: partner to issue a corrected ASN; DC-FRA informed to hold the {gap}-unit difference.",
            preventive_actions=[
                rca.PreventiveAction(
                    action="Partner to derive ASN quantity from closed packing scans", owner="Nordhavn WMS team"
                ),
                rca.PreventiveAction(
                    action="Block ASN acceptance when shipped > completed for a batch",
                    owner="ForgeOps platform engineering",
                ),
            ],
        )
        rca.save_rca(self.s, actor, self.tickets["S6"], doc)

    # ------------------------------------------------------------------ S7 event sequence
    def scenario_7(self) -> None:
        plan = self.gen.scenario_slots.get("S7")
        if plan is None:
            return
        a3 = self.u("analyst3")

        def create() -> None:
            f = self.finding("DQ-005", plan.number)
            t = incidents.create_ticket(
                self.s,
                a3,
                title=f"FUNCTIONAL_TEST events timestamped before earlier stages ({plan.line_code}-FT03)",
                description=(
                    "DQ-005 reports devices in batch " + plan.number + " whose FUNCTIONAL_TEST events "
                    "precede KITTING/ASSEMBLY/FIRMWARE_FLASH. All affected events come from station "
                    f"{plan.line_code}-FT03. Traceability of test results is at risk."
                ),
                category=TicketCategory.EVENT_SEQUENCE,
                severity=Severity.SEV3,
                source=TicketSource.DATA_QUALITY,
                partner_code="SPA",
                facility_code="FAC-08",
                line_code=plan.line_code,
                recurrence_key="EVENT_SEQUENCE|SPA|FAC-08",
                incident=incidents.IncidentInfo(
                    impact_summary="Test-result timestamps unreliable for one station",
                    affected_units=f.affected_count if f else None,
                    detection_method=DetectionMethod.DATA_QUALITY_RULE,
                    affected_systems=["Sundara test cell FT03"],
                ),
            )
            self.tickets["S7"] = t.ticket_number
            incidents.assign(self.s, a3, t.ticket_number, "analyst3")
            self.link_finding("S7", f, a3)

        self.add(self.utc(4, 8, 40), "S7 analyst raises incident from DQ-005", create)
        self.add(
            self.utc(4, 9, 0),
            "S7 investigate",
            lambda: incidents.transition(
                self.s,
                a3,
                self.tickets["S7"],
                TicketStatus.INVESTIGATING,
                note="LAG analysis: every out-of-order event is from FT03 and is ~120 min early; other stations normal.",
            ),
        )
        self.add(
            self.utc(3, 10, 0),
            "S7 escalate",
            lambda: incidents.escalate(
                self.s,
                a3,
                self.tickets["S7"],
                "Consistent -2 h offset on one station suggests an NTP/clock fault. Escalating to Sundara test "
                "engineering and ForgeOps platform engineering: timestamp correction needs an approved data correction.",
            ),
        )
        self.add(
            self.utc(3, 10, 30),
            "S7 RCA draft",
            lambda: rca.save_rca(
                self.s,
                a3,
                self.tickets["S7"],
                rca.RcaDocument(
                    incident_summary=f"FUNCTIONAL_TEST events from {plan.line_code}-FT03 on {plan.day} are timestamped ~2 h "
                    "before the device's earlier stages.",
                    business_impact="Test-result chronology cannot be trusted for the affected devices until corrected.",
                    initial_observations="Only one station affected; offset constant at about -120 minutes.",
                    timeline=[
                        rca.TimelineEntry(
                            at=self.utc(4, 6, 0), description="DQ-005 finding detected", source="Data Quality Engine"
                        )
                    ],
                    evidence=[rca.EvidenceItem(ref="E1", description="Per-device stage ordering with LAG (SQL-09)")],
                    sql_queries=[
                        rca.SqlQueryItem(
                            label="Event sequence violations",
                            query_id="SQL-09",
                            purpose="Find events earlier than a preceding stage",
                            result_summary="All violations from FT03, mean offset -120 min",
                        )
                    ],
                    findings=[
                        rca.RcaFinding(
                            statement="All sequence violations originate from station FT03",
                            verification=FindingVerification.CONFIRMED,
                            evidence_refs=["E1"],
                        ),
                        rca.RcaFinding(
                            statement="Station FT03 clock is not synchronised with the plant NTP server",
                            verification=FindingVerification.NEEDS_VERIFICATION,
                        ),
                    ],
                    root_cause="Hypothesis: FT03's clock lost NTP synchronisation (fixed -2 h offset).",
                    root_cause_status=RootCauseStatus.SUSPECTED,
                    root_cause_category=RootCauseCategory.INFRASTRUCTURE,
                    resolution="Pending verification by Sundara test engineering.",
                    preventive_actions=[
                        rca.PreventiveAction(
                            action="Verify FT03 NTP configuration and correct offset", owner="Sundara test engineering"
                        ),
                        rca.PreventiveAction(
                            action="Approve a data correction for affected timestamps", owner="ForgeOps data governance"
                        ),
                    ],
                ),
            ),
        )

    # ------------------------------------------------------------------ S1 duplicate serials
    def scenario_1(self) -> None:
        plan = self.gen.scenario_slots.get("S1")
        if plan is None:
            return
        # Kestrel's original FAC-02 block was closed out at A-3; the remainder was re-issued to Nordhavn
        # starting three serials too early (close-out used the manifest count, not the registry).
        start_seq = self.gen.kag_closed_block_last - 2
        allocated = self.utc(3, 10, 0)

        def allocate() -> None:
            alloc = SerialAllocation(
                allocation_code="SA-05-HLB-P2-B",
                partner_id=self.gen.maps.partner_ids["NDS"],
                facility_id=self.gen.maps.facility_ids["FAC-05"],
                work_order_id=plan.work_order_id,
                product_model_id=self.gen.maps.product_ids["HLB-P2"],
                range_start=start_seq,
                range_end=start_seq + 49_999,
                status=AllocationStatus.ACTIVE,
                allocated_at=allocated,
                allocated_by="t.wilk (serial planning)",
            )
            self.s.add(alloc)
            record_audit(
                self.s,
                actor=self.u("admin"),
                action="serial_allocation.create",
                entity_type="serial_allocation",
                entity_id="SA-05-HLB-P2-B",
                details={
                    "range_start": start_seq,
                    "range_end": start_seq + 49_999,
                    "requested_by": "t.wilk (serial planning)",
                },
            )

        self.add(allocated, "S1 overlapping serial allocation created", allocate)

        rng = random.Random(hash_seed("S1", self.anchor))
        events: list[dict[str, Any]] = []
        start = self.gen.shift_start(plan)
        takt = (8 * 60 * 0.8) / plan.planned
        serials = []
        for i in range(plan.planned):
            serial = serial_for("HB2", start_seq + i)
            serials.append(serial)
            t0 = start + timedelta(minutes=i * takt + rng.uniform(0, takt * 0.6))
            events += device_events(
                partner_code="NDS",
                facility_code="FAC-05",
                line_code=plan.line_code,
                work_order=plan.work_order_number,
                batch=plan.number,
                serial=serial,
                sku="HLB-P2",
                firmware=ref.CURRENT_FIRMWARE["HLB-P2"],
                start=t0,
                rng=rng,
                device_index=i,
            )
        events.sort(key=lambda e: e["event_timestamp"])
        self.facts["s1_colliding_serials"] = serials[:3]
        # Nordhavn batches webhook deliveries every 5 minutes of event time (well inside the 15 min SLA).
        deliveries: dict[datetime, list[dict[str, Any]]] = {}
        for e in events:
            slot = e["event_timestamp"].replace(
                minute=(e["event_timestamp"].minute // 5) * 5, second=0, microsecond=0
            ) + timedelta(minutes=5)
            deliveries.setdefault(slot, []).append(e)
        for slot, evs in sorted(deliveries.items()):
            self.add(slot + timedelta(seconds=20), "S1 NDS webhook delivery", self._webhook_fn(slot, evs))
        reported = self.local("FAC-05", 2, 23, 10)

        def manifest() -> None:
            data = fmt.nds_manifest_data(plan.work_order_number, plan.number, serials, reported)
            body = json.dumps(
                fmt.nds_envelope(f"wh_manifest_{plan.number.lower()}", "serial.manifest", data, reported)
            ).encode()
            handle_webhook(self.s, "NDS", body, sign_webhook("NDS", body), received_at=reported)

        self.add(reported, "S1 NDS serial manifest", manifest)

        def pick_up() -> None:
            t = self.ticket_by_recurrence("DQ|DQ-001|NDS")
            if t is None:
                return
            self.tickets["S1"] = t.ticket_number
            incidents.assign(self.s, self.u("admin"), t.ticket_number, "analyst")

        self.add(self.utc(1, 7, 30), "S1 assign auto-raised incident", pick_up)
        a = self.u("analyst")

        def investigate() -> None:
            if "S1" not in self.tickets:
                return
            incidents.transition(
                self.s,
                a,
                self.tickets["S1"],
                TicketStatus.INVESTIGATING,
                note="Three Nordhavn serials (" + ", ".join(serials[:3]) + ") collide with serials "
                "already registered to a Kestrel FAC-02 batch. All events for those units were "
                "quarantined in the DLQ; no registry record was overwritten.",
            )
            self.link_finding("S1", self.finding("DQ-013", "SA-05-HLB-P2-B"), a)

        self.add(self.utc(1, 7, 40), "S1 investigate", investigate)

    def _webhook_fn(self, slot: datetime, evs: list[dict[str, Any]]) -> Callable[[], Any]:
        def fn() -> None:
            wid = (
                "wh_"
                + hashlib.sha1(f"{slot.isoformat()}{evs[0]['event_uid']}".encode(), usedforsecurity=False).hexdigest()[
                    :16
                ]
            )
            body = json.dumps(fmt.nds_envelope(wid, "production.event", [fmt.nds_event(e) for e in evs], slot)).encode()
            handle_webhook(self.s, "NDS", body, sign_webhook("NDS", body), received_at=slot + timedelta(seconds=20))

        return fn

    # ------------------------------------------------------------------ S2 missing events
    def scenario_2(self) -> None:
        plan = self.gen.scenario_slots.get("S2")
        if plan is None:
            return
        meta = self.gen._meta.get(plan.id, {})
        missing = meta.get("missing", [])
        a2 = self.u("analyst2")
        self.facts["s2_missing_devices"] = len(missing)
        self.add(
            self.utc(1, 7, 55),
            "S2 reconciliation run",
            lambda: self.facts.update(
                s2_recon=run_reconciliation(
                    self.s,
                    a2,
                    ReconType.PARTNER_VS_INTERNAL_PRODUCTION,
                    self.anchor - timedelta(days=7),
                    self.anchor - timedelta(days=1),
                    partner_code="ACW",
                    facility_code="FAC-03",
                ).run_uid
            ),
        )

        def create() -> None:
            t = incidents.create_ticket(
                self.s,
                a2,
                title=f"FAC-03 {plan.line_code}: {len(missing)} units completed per Altamira but missing "
                f"from ForgeOps ({plan.day})",
                description=(
                    f"Reconciliation {self.facts.get('s2_recon')} shows Altamira reported more completed "
                    f"units for {plan.line_code} / {plan.work_order_number} on {plan.day} than ForgeOps "
                    f"recorded. {len(missing)} devices have events up to FIRMWARE_FLASH but no "
                    "FUNCTIONAL_TEST, FINAL_QA or PACKAGING events."
                ),
                ticket_type=TicketType.INCIDENT,
                category=TicketCategory.DATA_SYNC,
                severity=Severity.SEV3,
                source=TicketSource.RECONCILIATION,
                partner_code="ACW",
                facility_code="FAC-03",
                line_code=plan.line_code,
                assignee_username="analyst2",
                recurrence_key="DATA_SYNC|ACW|FAC-03",
                incident=incidents.IncidentInfo(
                    impact_summary=f"{len(missing)} units without test/QA/pack events",
                    affected_units=len(missing),
                    affected_records=len(missing) * 3,
                    detection_method=DetectionMethod.RECONCILIATION,
                    affected_systems=["Altamira MES edge gateway", "PartnerSync"],
                ),
            )
            self.tickets["S2"] = t.ticket_number
            incidents.add_evidence(
                self.s,
                a2,
                t.ticket_number,
                evidence_type=EvidenceType.RECONCILIATION_RUN,
                reference=self.facts.get("s2_recon", "-"),
                title="Partner vs internal reconciliation",
            )
            self.link_finding("S2", self.finding("DQ-002", plan.line_code), a2)

        self.add(self.utc(1, 8, 10), "S2 ticket", create)
        self.add(
            self.utc(1, 8, 40),
            "S2 investigate",
            lambda: incidents.transition(
                self.s,
                a2,
                self.tickets["S2"],
                TicketStatus.INVESTIGATING,
                note="Hourly event counts for the line drop to zero for later stages between 08:30 and 11:45 local "
                "time while KITTING-FIRMWARE_FLASH continue. Pattern matches an edge-gateway buffer loss.",
            ),
        )
        self.add(
            self.utc(1, 9, 30),
            "S2 waiting",
            lambda: incidents.transition(
                self.s,
                a2,
                self.tickets["S2"],
                TicketStatus.WAITING_FOR_PARTNER,
                note="Altamira confirmed their MES edge gateway on line L01 dropped buffered events during a network "
                "switch replacement. Replay file of the missing events requested.",
            ),
        )
        self.add(self.utc(1, 9, 35), "S2 replay file prepared", lambda: self.write_s2_replay(plan, missing))

    def write_s2_replay(self, plan: BatchPlan, missing_serials: list[str]) -> None:
        """Generate the partner's replay file (v2 layout) for the missing later-stage events."""
        rows = []
        fac = plan.facility
        offset = int(
            datetime.combine(plan.day, time(12)).replace(tzinfo=ZoneInfo(fac.timezone)).utcoffset().total_seconds()
            // 60
        )
        rng = random.Random(hash_seed("S2", self.anchor))
        from forgeops.db.models import Device, ProductionEvent

        for serial in missing_serials:
            dev = self.s.scalar(select(Device).where(Device.serial_number == serial))
            last = self.s.scalar(
                select(ProductionEvent)
                .where(ProductionEvent.device_id == dev.id)
                .order_by(ProductionEvent.event_timestamp.desc())
                .limit(1)
            )
            t = last.event_timestamp
            for stage, i in ((EventType.FUNCTIONAL_TEST, 0), (EventType.FINAL_QA, 1), (EventType.PACKAGING, 2)):
                t = t + timedelta(minutes=rng.uniform(4, 9))
                from forgeops.partnersync.simulator import event_uid, station_code

                rows.append(
                    fmt.acw_event_v2(
                        {
                            "event_uid": event_uid("ACW", serial, stage),
                            "facility_code": fac.code,
                            "line_code": plan.line_code,
                            "work_order_number": plan.work_order_number,
                            "batch_number": plan.number,
                            "serial_number": serial,
                            "sku": plan.sku,
                            "stage": stage.value,
                            "result": "PASS",
                            "event_timestamp": t,
                            "station_code": station_code(plan.line_code, stage, i),
                            "firmware_version": None,
                        },
                        offset,
                    )
                )
        DEMO_DIR.mkdir(parents=True, exist_ok=True)
        path = DEMO_DIR / f"ACW_FAC-03_{plan.day:%Y%m%d}_replay_events.csv"
        path.write_bytes(fmt.to_csv(rows, fmt.ACW_EVENT_V2_HEADER))
        self.facts["s2_replay_file"] = str(path.relative_to(PROJECT_ROOT))

    # ------------------------------------------------------------------ S4 delayed sync
    def scenario_4(self) -> None:
        if "S4" not in self.gen.scenario_slots or self.gen.stream_stall is None:
            return
        stall0, stall1 = self.gen.stream_stall
        a3 = self.u("analyst3")

        def create() -> None:
            t = incidents.create_ticket(
                self.s,
                self.system,
                title="Sundara event stream silent for 60+ minutes (FAC-07)",
                description=(
                    "Automated alert: no SPA-EVENT-STREAM deliveries since "
                    f"{stall0:%H:%M} UTC while FAC-07 shift A is running. Integration health: STALE. "
                    "Production events from FAC-07 are not reaching ForgeOps."
                ),
                category=TicketCategory.DATA_SYNC,
                severity=Severity.SEV2,
                source=TicketSource.INTEGRATION_MONITOR,
                partner_code="SPA",
                facility_code="FAC-07",
                recurrence_key="DATA_SYNC|SPA|STREAM_LAG",
                incident=incidents.IncidentInfo(
                    impact_summary="FAC-07 production events delayed",
                    impact_started_at=stall0,
                    detection_method=DetectionMethod.AUTOMATED_MONITORING,
                    affected_systems=["Sundara stream connector", "PartnerSync"],
                ),
            )
            self.tickets["S4"] = t.ticket_number

        self.add(stall0 + timedelta(minutes=65), "S4 monitor raises incident", create)
        n = lambda: self.tickets["S4"]  # noqa: E731
        self.add(
            stall0 + timedelta(minutes=80),
            "S4 assign",
            lambda: incidents.assign(self.s, self.u("admin"), n(), "analyst3"),
        )
        self.add(
            stall0 + timedelta(minutes=85),
            "S4 investigate",
            lambda: incidents.transition(
                self.s,
                a3,
                n(),
                TicketStatus.INVESTIGATING,
                note="No inbound stream deliveries; ForgeOps endpoint healthy (other partners flowing). Partner side issue.",
            ),
        )
        self.add(
            stall0 + timedelta(minutes=110),
            "S4 waiting",
            lambda: incidents.transition(
                self.s,
                a3,
                n(),
                TicketStatus.WAITING_FOR_PARTNER,
                note="Sundara NOC investigating their outbound stream connector.",
            ),
        )
        self.add(
            stall1 + timedelta(minutes=40),
            "S4 backlog drained",
            lambda: incidents.transition(
                self.s,
                a3,
                n(),
                TicketStatus.INVESTIGATING,
                note="Connector restarted; backlog drained. Events arrived with 6-9 h delay. Verifying completeness "
                "with EXPECTED_VS_RECEIVED_EVENTS - no gaps.",
            ),
        )

        def resolve() -> None:
            incidents.transition(
                self.s,
                a3,
                n(),
                TicketStatus.RESOLVED,
                resolution_code=ResolutionCode.CONFIGURATION_CHANGE,
                resolution_notes="Sundara renewed the expired client certificate of the stream "
                "connector and restarted it. All delayed events were received; "
                "a lag alert (p95 > 30 min) was added to the runbook.",
            )
            f = self.finding("DQ-010", "FAC07")
            if f is not None:
                self.link_finding("S4", f, a3)
                update_finding(
                    self.s,
                    a3,
                    f.finding_number,
                    FindingStatus.RESOLVED,
                    "Delay explained by the stalled connector (S4); data complete after backlog drain.",
                )

        self.add(self.utc(1, 10, 0), "S4 resolve", resolve)
        self.add(
            self.utc(1, 11, 0),
            "S4 RCA",
            lambda: rca.save_rca(
                self.s,
                a3,
                n(),
                rca.RcaDocument(
                    incident_summary=(
                        "The Sundara (SPA) event stream stopped delivering FAC-07 events at "
                        f"{stall0:%H:%M} UTC. After the partner restarted the connector at {stall1:%H:%M} UTC "
                        "the backlog was delivered with 6-9 hours delay."
                    ),
                    business_impact="FAC-07 production was invisible in ForgeOps for ~6.5 hours; no data was lost.",
                    initial_observations="Stream request log gap; other integrations healthy; no ForgeOps-side errors.",
                    timeline=[
                        rca.TimelineEntry(
                            at=stall0, description="Last delivery before the stall", source="api_request_logs"
                        ),
                        rca.TimelineEntry(
                            at=stall0 + timedelta(minutes=65),
                            description="Incident raised (STALE)",
                            source="PartnerSync monitor",
                        ),
                        rca.TimelineEntry(
                            at=stall1, description="Connector restarted, backlog drained", source="Sundara"
                        ),
                    ],
                    evidence=[
                        rca.EvidenceItem(ref="E1", description="Arrival-delay percentiles by hour (SQL-12)"),
                        rca.EvidenceItem(ref="E2", description="Expected vs received events per batch (SQL-18)"),
                    ],
                    sql_queries=[
                        rca.SqlQueryItem(
                            label="Data-arrival latency",
                            query_id="SQL-12",
                            purpose="Measure received_at - event_timestamp by hour",
                            result_summary="p95 delay 6-9 h for 08:00-14:00 IST, < 2 min otherwise",
                        )
                    ],
                    findings=[
                        rca.RcaFinding(
                            statement="Events were delayed, not lost",
                            verification=FindingVerification.CONFIRMED,
                            evidence_refs=["E2"],
                        ),
                        rca.RcaFinding(
                            statement="The connector's client certificate had expired",
                            verification=FindingVerification.CONFIRMED,
                            evidence_refs=["E1"],
                        ),
                    ],
                    root_cause="An expired client certificate stopped the partner's stream connector from authenticating.",
                    root_cause_status=RootCauseStatus.CONFIRMED,
                    root_cause_category=RootCauseCategory.CONFIGURATION,
                    resolution="Certificate renewed, connector restarted, backlog processed.",
                    preventive_actions=[
                        rca.PreventiveAction(
                            action="Partner to monitor certificate expiry 30 days ahead",
                            owner="Sundara NOC",
                            status="DONE",
                        ),
                        rca.PreventiveAction(
                            action="Alert when stream lag p95 exceeds the 30 min SLA",
                            owner="ForgeOps platform engineering",
                            status="DONE",
                        ),
                    ],
                ),
            ),
        )
        self.add(
            self.utc(1, 11, 30), "S4 RCA review", lambda: rca.change_rca_status(self.s, a3, n(), RcaStatus.IN_REVIEW)
        )
        self.add(
            self.utc(1, 12, 0),
            "S4 RCA approve",
            lambda: rca.change_rca_status(self.s, self.u("admin"), n(), RcaStatus.APPROVED, reviewer_note="Approved."),
        )
        self.add(
            self.utc(0, 8, 0),
            "S4 close",
            lambda: incidents.transition(
                self.s, a3, n(), TicketStatus.CLOSED, note="Monitoring period passed; closing."
            ),
        )

    # ------------------------------------------------------------------ S3 schema change
    def scenario_3(self) -> None:
        plans = [p for k, p in sorted(self.gen.scenario_slots.items()) if k.startswith("S3")]
        if not plans:
            return
        rng = random.Random(hash_seed("S3", self.anchor))
        fac = ref.FACILITY_BY_CODE["FAC-04"]
        offset = int(
            datetime.combine(plans[0].day, time(12)).replace(tzinfo=ZoneInfo(fac.timezone)).utcoffset().total_seconds()
            // 60
        )
        v3_rows, summaries = [], []
        for plan in plans:
            start = self.gen.shift_start(plan)
            takt = (8 * 60 * 0.8) / plan.planned
            passed = scrapped = 0
            for i in range(plan.planned):
                serial = self.gen.next_serial("FAC-04", plan.sku)
                fail = EventType.FUNCTIONAL_TEST if rng.random() < 0.03 else None
                evs = device_events(
                    partner_code="ACW",
                    facility_code="FAC-04",
                    line_code=plan.line_code,
                    work_order=plan.work_order_number,
                    batch=plan.number,
                    serial=serial,
                    sku=plan.sku,
                    firmware=ref.CURRENT_FIRMWARE[plan.sku],
                    start=start + timedelta(minutes=i * takt + rng.uniform(0, takt * 0.6)),
                    rng=rng,
                    fail_stage=fail,
                    device_index=i,
                )
                if fail:
                    scrapped += 1
                else:
                    passed += 1
                v3_rows += [fmt.acw_event_v3(e, offset, f"B{rng.randint(1000, 9999)}") for e in evs]
            summaries.append(
                {
                    "production_date": plan.day,
                    "facility_code": "FAC-04",
                    "line_code": plan.line_code,
                    "work_order_number": plan.work_order_number,
                    "shift": "ALL",
                    "completed_qty": passed,
                    "scrap_qty": scrapped,
                }
            )
        self.facts["s3_records"] = len(v3_rows)
        day = plans[0].day
        events_csv = fmt.to_csv(v3_rows, fmt.ACW_EVENT_V3_HEADER)
        summary_csv = fmt.to_csv([fmt.acw_summary_v2(s) for s in summaries], fmt.ACW_SUMMARY_V2_HEADER)
        scheduler = self.u("analyst").with_source(AuditSource.SYSTEM)
        arrival = self.local("FAC-04", 0, 2, 30)

        def events_file() -> None:
            out = ingest_file(self.s, scheduler, "ACW", f"ACW_FAC-04_events_{day:%Y%m%d}.csv", events_csv)
            self.facts["s3_run"] = out.run_uid
            self.facts["s3_dlq"] = len(out.dlq_uids)
            self.tickets["S3"] = out.incident_number or ""

        self.add(arrival, "S3 ACW v3 events file (rejected)", events_file)
        self.add(
            arrival + timedelta(minutes=1),
            "S3 ACW v2 summary file",
            lambda: ingest_file(self.s, scheduler, "ACW", f"ACW_FAC-04_summary_{day:%Y%m%d}.csv", summary_csv),
        )
        partner = self.u("partner.acw")

        def partner_query() -> None:
            t = incidents.create_ticket(
                self.s,
                partner,
                ticket_type=TicketType.PARTNER_QUERY,
                title=f"Facility 04 production data from {day:%d %b} missing in ForgeOps",
                description=(
                    "Production records from Facility 04 have not synchronised with the central platform. "
                    "Our MES shows both Monterrey lines completed their batches yesterday "
                    f"({day}) and the export ran at 02:30, but the ForgeOps partner portal shows no FAC-04 "
                    "production for that day. Please investigate."
                ),
                category=TicketCategory.DATA_SYNC,
                severity=Severity.SEV3,
                priority=Priority.P2,
                facility_code="FAC-04",
            )
            self.tickets["S3_QUERY"] = t.ticket_number

        self.add(arrival + timedelta(minutes=22), "S3 partner query", partner_query)

        def link() -> None:
            if not self.tickets.get("S3"):
                return
            incidents.add_note(
                self.s,
                self.system,
                self.tickets["S3_QUERY"],
                f"Triage: related to incident {self.tickets['S3']} (ingestion run "
                f"{self.facts.get('s3_run')} rejected all FAC-04 events).",
                is_internal=False,
            )
            incidents.add_note(
                self.s,
                self.system,
                self.tickets["S3"],
                f"Partner query {self.tickets['S3_QUERY']} from Altamira reports the same symptom.",
            )

        self.add(arrival + timedelta(minutes=25), "S3 link tickets", link)

    # ------------------------------------------------------------------ noise lifecycle
    def noise_resolutions(self) -> None:
        a, a2, a3 = self.u("analyst"), self.u("analyst2"), self.u("analyst3")
        if self.has_day(10):
            self.add(
                self.utc(8, 10, 0),
                "N2 resolved",
                lambda: self._resolve(
                    "DQ-003",
                    "PK02",
                    a3,
                    FindingStatus.RESOLVED,
                    "NTP re-synchronised on the packaging station (clock was ~22 min ahead).",
                ),
            )
        if self.has_day(11):
            self.add(
                self.utc(9, 9, 0),
                "N5 false positive",
                lambda: self._resolve(
                    "DQ-007",
                    "B-05-",
                    a2,
                    FindingStatus.FALSE_POSITIVE,
                    "Planning raised the batch quantity on the shop floor; the work-order amendment arrived late. "
                    "Not a data error.",
                ),
            )
        if self.has_day(9):
            n6 = next(
                b
                for b in self.gen.data.batches
                if b.facility.code == "FAC-08" and b.line_index == 0 and self.gen.day_index(b.day) == 9
            )
            note = "Sundara double-counted a reworked unit; corrected in their MES. Historic report retained."

            def resolve_n6() -> None:
                self._resolve("DQ-002", f"FAC-08|{n6.line_code}", a, FindingStatus.RESOLVED, note)
                self._resolve("DQ-002", n6.number, a, FindingStatus.RESOLVED, note)

            self.add(self.utc(7, 10, 0), "N6 resolved", resolve_n6)
            self.add(
                self.utc(7, 10, 30),
                "N4 acknowledged",
                lambda: self._resolve(
                    "DQ-011", "B-01-", a, FindingStatus.ACKNOWLEDGED, "Registry sync for re-flashed units scheduled."
                ),
            )
        if self.has_day(8):

            def firmware_ticket() -> None:
                f = self.finding("DQ-012", "FAC-07")
                t = incidents.create_ticket(
                    self.s,
                    a,
                    title="Units at FAC-07 flashed with revoked firmware 3.0.9 (Helio Watch S3)",
                    description="DQ-012 found Helio Watch S3 units carrying revoked firmware 3.0.9 (battery drain "
                    "defect). Units must be quarantined and re-flashed with 3.1.2.",
                    category=TicketCategory.FIRMWARE,
                    severity=Severity.SEV2,
                    source=TicketSource.DATA_QUALITY,
                    partner_code="SPA",
                    facility_code="FAC-07",
                    assignee_username="analyst",
                    recurrence_key="FIRMWARE|SPA|FAC-07",
                    incident=incidents.IncidentInfo(
                        impact_summary="Revoked firmware on finished units",
                        affected_units=f.affected_count if f else None,
                        detection_method=DetectionMethod.DATA_QUALITY_RULE,
                    ),
                )
                self.tickets["N3"] = t.ticket_number
                self.link_finding("N3", f, a)

            self.add(self.utc(7, 8, 0), "N3 firmware ticket", firmware_ticket)
            self.add(
                self.utc(7, 8, 20),
                "N3 investigate",
                lambda: incidents.transition(
                    self.s,
                    a,
                    self.tickets["N3"],
                    TicketStatus.INVESTIGATING,
                    note="Operator used an outdated flash image on one station; image library corrected.",
                ),
            )
            self.add(
                self.utc(6, 15, 0),
                "N3 resolve",
                lambda: (
                    incidents.transition(
                        self.s,
                        a,
                        self.tickets["N3"],
                        TicketStatus.RESOLVED,
                        resolution_code=ResolutionCode.DATA_CORRECTED,
                        resolution_notes="Affected units quarantined and re-flashed with 3.1.2 at the partner; registry "
                        "update follows with the next device sync.",
                    ),
                    self._resolve("DQ-012", "FAC-07", a, FindingStatus.RESOLVED, "Units re-flashed (see ticket)."),
                ),
            )

    def _resolve(self, rule: str, contains: str, actor: Principal, status: FindingStatus, note: str) -> None:
        f = self.finding(rule, contains)
        if f is not None and f.status not in (FindingStatus.RESOLVED, FindingStatus.FALSE_POSITIVE):
            update_finding(self.s, actor, f.finding_number, status, note)

    def final_reconciliations(self) -> None:
        a = self.u("analyst")
        start, end = self.anchor - timedelta(days=7), self.anchor - timedelta(days=1)
        for rt in ReconType:
            run_reconciliation(self.s, a, rt, start, end)
        run_reconciliation(
            self.s, a, ReconType.PARTNER_VS_INTERNAL_PRODUCTION, start, end, partner_code="ACW", facility_code="FAC-04"
        )


def hash_seed(label: str, anchor: date) -> int:
    return int(hashlib.sha256(f"{label}|{anchor.isoformat()}".encode()).hexdigest()[:12], 16)
