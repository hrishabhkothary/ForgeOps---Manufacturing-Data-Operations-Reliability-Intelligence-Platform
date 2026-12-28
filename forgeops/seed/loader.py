"""Seed orchestration: reference data -> baseline bulk load -> scenarios (via real services).

Idempotent: if ``seed_metadata`` already has a row, seeding is skipped (no duplicates).
The whole seed runs in ONE transaction - it either completes or leaves the database
untouched. Refused when FORGEOPS_ENV=production.
"""

from __future__ import annotations

import logging
import time as _time
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from forgeops import __version__
from forgeops.common.errors import ConflictError, ValidationFailedError
from forgeops.common.timeutils import frozen_time, utcnow
from forgeops.config import get_settings
from forgeops.core.sla import DEFAULT_SLA_POLICIES
from forgeops.db.enums import (
    FacilityStatus,
    FirmwareStatus,
    IntegrationStatus,
    LifecycleStatus,
    LineStatus,
    PartnerStatus,
    SchemaStatus,
)
from forgeops.db.models import (
    ApiRequestLog,
    ComponentLot,
    ComponentLotGenealogy,
    Device,
    DeviceComponent,
    Facility,
    FirmwareRelease,
    IngestionRun,
    IntegrationSchema,
    ManufacturingPartner,
    PartnerIntegration,
    PartnerProductionReport,
    PartnerSerialManifest,
    ProductionBatch,
    ProductionEvent,
    ProductionLine,
    ProductModel,
    Region,
    SeedMetadata,
    SerialAllocation,
    Shipment,
    ShipmentLine,
    SlaPolicy,
    User,
    WorkOrder,
)
from forgeops.db.session import owner_session
from forgeops.knowledge.service import load_articles_from_disk
from forgeops.partnersync.partner_formats import SCHEMAS
from forgeops.quality.engine import sync_rule_catalog
from forgeops.security.passwords import hash_password
from forgeops.seed import reference_data as ref
from forgeops.seed.baseline import PROFILES, BaselineGenerator, Maps, Profile
from forgeops.seed.history import plan_history
from forgeops.seed.scenarios import ScenarioRunner

log = logging.getLogger(__name__)

BULK_ORDER = [
    ("serial_allocations", SerialAllocation),
    ("component_lots", ComponentLot),
    ("component_lot_genealogy", ComponentLotGenealogy),
    ("work_orders", WorkOrder),
    ("production_batches", ProductionBatch),
    ("shipments", Shipment),
    ("devices", Device),
    ("production_events", ProductionEvent),
    ("device_components", DeviceComponent),
    ("shipment_lines", ShipmentLine),
    ("partner_production_reports", PartnerProductionReport),
    ("partner_serial_manifests", PartnerSerialManifest),
    ("ingestion_runs", IngestionRun),
    ("api_request_logs", ApiRequestLog),
]
EXPLICIT_ID_TABLES = [name for name, _ in BULK_ORDER if name not in ("component_lot_genealogy", "device_components")]


def default_anchor() -> date:
    """Current UTC date minus 9 hours, so every scenario timestamp (up to 09:00 UTC) is in the past."""
    return (datetime.now(UTC) - timedelta(hours=9)).date()


def seed_database(
    *, profile: str = "default", seed: int | None = None, anchor_date: str | None = None, days: int | None = None
) -> dict[str, Any]:
    settings = get_settings()
    if settings.is_production:
        raise ValidationFailedError("Demo seeding is disabled when FORGEOPS_ENV=production")
    seed = settings.seed if seed is None else seed
    anchor = date.fromisoformat(anchor_date) if anchor_date else default_anchor()
    prof = PROFILES[profile]
    if days:
        prof = Profile(prof.name, max(7, min(days, 60)), prof.active_lines, prof.units)
    started = _time.perf_counter()
    with owner_session() as session:
        existing = session.scalar(select(SeedMetadata).limit(1))
        if existing is not None:
            return {
                "status": "skipped",
                "reason": "database already seeded",
                "profile": existing.profile,
                "seed": existing.seed,
                "anchor_date": existing.anchor_date.isoformat(),
                "generated_at": existing.generated_at.isoformat(),
                "hint": "To re-seed, reset first: .\\scripts\\reset_database.ps1 (destructive, asks to confirm)",
            }
        if session.scalar(select(func.count()).select_from(ManufacturingPartner)):
            raise ConflictError("Database contains data but no seed metadata. Reset it before seeding.")
        summary = _seed(session, prof, seed, anchor)
        session.commit()
    summary["duration_seconds"] = round(_time.perf_counter() - started, 1)
    return summary


def _seed(session: Session, prof: Profile, seed: int, anchor: date) -> dict[str, Any]:
    reference_time = datetime.combine(anchor - timedelta(days=200), time(9), tzinfo=UTC)
    with frozen_time(reference_time):
        maps = _reference_data(session, anchor)
    gen = BaselineGenerator(seed=seed, profile=prof, anchor=anchor, maps=maps)
    data = gen.generate()
    counts = {}
    for name, model in BULK_ORDER:
        rows = data.rows.get(name, [])
        for i in range(0, len(rows), 5000):
            session.execute(insert(model.__table__), rows[i : i + 5000])
        counts[name] = len(rows)
    for table in EXPLICIT_ID_TABLES:
        session.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"(SELECT coalesce(max(id), 0) + 1 FROM {table}), false)"
            )
        )
    session.flush()
    log.info("Baseline loaded: %s", counts)
    with frozen_time(gen.seed_now):
        counts["kb_articles"] = load_articles_from_disk(session)
    runner = ScenarioRunner(session, gen)
    plan_history(runner)
    scenario_result = runner.run()
    with frozen_time(gen.seed_now):
        session.add(
            SeedMetadata(
                profile=prof.name,
                seed=seed,
                anchor_date=anchor,
                generator_version=__version__,
                counts=counts,
                generated_at=utcnow(),
            )
        )
    session.flush()
    totals = {
        t: session.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
        for t in (
            "production_events",
            "devices",
            "production_batches",
            "support_tickets",
            "dq_findings",
            "dead_letter_events",
            "ingestion_runs",
            "api_request_logs",
            "reconciliation_runs",
            "audit_logs",
        )
    }
    return {
        "status": "seeded",
        "profile": prof.name,
        "seed": seed,
        "anchor_date": anchor.isoformat(),
        "days_of_history": prof.days,
        "baseline_rows": counts,
        "totals": totals,
        "scenario_tickets": scenario_result["tickets"],
        "facts": scenario_result["facts"],
        "actions_executed": scenario_result["actions"],
    }


def _reference_data(session: Session, anchor: date) -> Maps:
    for rid, code, name in ref.REGIONS:
        session.add(Region(id=rid, code=code, name=name))
    session.flush()
    region_ids = {code: rid for rid, code, _ in ref.REGIONS}
    partners = {}
    for p in ref.PARTNERS:
        obj = ManufacturingPartner(
            partner_code=p.code,
            name=p.name,
            region_id=region_ids[p.region],
            partner_type=p.partner_type,
            status=PartnerStatus.ACTIVE,
            primary_integration_method=p.method,
            contact_email=p.email,
            onboarded_on=p.onboarded,
        )
        session.add(obj)
        partners[p.code] = obj
    session.flush()
    facilities, lines = {}, {}
    for f in ref.FACILITIES:
        obj = Facility(
            facility_code=f.code,
            name=f.name,
            partner_id=partners[f.partner].id,
            region_id=region_ids[f.region],
            country=f.country,
            city=f.city,
            timezone=f.timezone,
            status=FacilityStatus.ACTIVE,
            daily_capacity_units=f.capacity,
        )
        session.add(obj)
        facilities[f.code] = obj
    session.flush()
    for f in ref.FACILITIES:
        for i in range(ref.LINES_PER_FACILITY):
            code = f"{f.code.replace('-', '')}-L{i + 1:02d}"
            obj = ProductionLine(
                line_code=code,
                facility_id=facilities[f.code].id,
                name=f"{f.city} line {i + 1}",
                line_type=ref.LINE_TYPES[i],
                status=LineStatus.RUNNING,
                design_capacity_per_hour=ref.LINE_CAPACITY[i],
            )
            session.add(obj)
            lines[code] = obj
    products = {}
    for p in ref.PRODUCTS:
        obj = ProductModel(
            sku=p.sku, name=p.name, product_family=p.family, serial_prefix=p.prefix, status=LifecycleStatus.ACTIVE
        )
        session.add(obj)
        products[p.sku] = obj
    session.flush()
    for sku, version, status, days_before in ref.FIRMWARE:
        session.add(
            FirmwareRelease(
                product_model_id=products[sku].id,
                version=version,
                status=FirmwareStatus(status),
                released_at=datetime.combine(anchor - timedelta(days=days_before), time(8), tzinfo=UTC),
            )
        )
    for sev, policy in DEFAULT_SLA_POLICIES.items():
        session.add(
            SlaPolicy(
                severity=sev,
                name=str(policy["name"]),
                description=str(policy["description"]),
                response_minutes=int(policy["response_minutes"]),
                resolution_minutes=int(policy["resolution_minutes"]),
                escalation_after_minutes=int(policy["escalation_after_minutes"]),
            )
        )
    sync_rule_catalog(session)
    demo_password = hash_password(get_settings().demo_user_password.get_secret_value())
    for u in ref.USERS:
        session.add(
            User(
                username=u.username,
                full_name=u.full_name,
                email=u.email,
                role=u.role,
                partner_id=partners[u.partner].id if u.partner else None,
                password_hash=None if u.service_account else demo_password,
                is_service_account=u.service_account,
            )
        )
    integrations = {}
    for i in ref.INTEGRATIONS:
        obj = PartnerIntegration(
            integration_code=i.code,
            partner_id=partners[i.partner].id,
            name=i.name,
            method=i.method,
            direction=i.direction,
            record_types=[r.value for r in i.record_types],
            endpoint_url=i.endpoint,
            status=IntegrationStatus.ACTIVE,
            expected_latency_minutes=i.latency_sla_min,
            expected_frequency_minutes=i.frequency_min,
            retry_max_attempts=5,
            retry_base_delay_ms=500,
            config={},
        )
        session.add(obj)
        integrations[i.code] = obj
    for (partner, record_type, version), spec in SCHEMAS.items():
        session.add(
            IntegrationSchema(
                partner_id=partners[partner].id,
                record_type=record_type,
                version=version,
                status=SchemaStatus.ACTIVE,
                fields=spec["fields"],
                notes=spec["notes"],
                approved_by="admin",
                approved_at=datetime.combine(anchor - timedelta(days=200), time(9), tzinfo=UTC),
            )
        )
    session.flush()
    return Maps(
        partner_ids={k: v.id for k, v in partners.items()},
        facility_ids={k: v.id for k, v in facilities.items()},
        line_ids={k: v.id for k, v in lines.items()},
        product_ids={k: v.id for k, v in products.items()},
        integration_ids={k: v.id for k, v in integrations.items()},
    )
