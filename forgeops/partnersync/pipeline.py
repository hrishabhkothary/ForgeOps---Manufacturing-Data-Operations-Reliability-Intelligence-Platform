"""Ingestion pipeline shared by every channel (REST, CSV, JSON, webhook, stream, DLQ replay).

For each raw record:
    1. persist the raw payload as an ``ingestion_records`` row (full lineage)
    2. select an accepted schema version and map to canonical fields
    3. reference checks against master data, then business rules
    4. idempotency check (same id + same content = DUPLICATE, ignored)
    5. apply inside a SAVEPOINT - a failing record never affects the others
    6. on any failure: mark REJECTED and create a dead-letter entry
After the run: schema-drift analysis, run statistics and - if most records were
rejected - an automatically raised (or updated) incident.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit
from forgeops.common.errors import NotFoundError
from forgeops.common.numbering import next_dlq_number, next_run_number
from forgeops.common.timeutils import utcnow
from forgeops.db.enums import (
    DetectionMethod,
    DlqStatus,
    DriftStatus,
    EvidenceType,
    FailureCategory,
    IntegrationMethod,
    RecordStatus,
    RecordType,
    RunStatus,
    SchemaStatus,
    SourceChannel,
    TicketCategory,
    TicketSource,
)
from forgeops.db.models import (
    DeadLetterEvent,
    IngestionRecord,
    IngestionRun,
    ManufacturingPartner,
    PartnerIntegration,
    SchemaDriftEvent,
)
from forgeops.partnersync.apply import ApplyError, apply_record, business_rule_errors, reference_errors
from forgeops.partnersync.masterdata import MasterData, load_master_data
from forgeops.partnersync.parsers import record_hash
from forgeops.partnersync.schema_registry import (
    EXTERNAL_ID_FIELD,
    DriftIssue,
    RecordError,
    SchemaVersion,
    detect_drift,
    drift_summary_message,
    load_schemas,
    map_record,
    select_version,
)
from forgeops.security.rbac import SYSTEM_PRINCIPAL, Principal

log = logging.getLogger(__name__)

AUTO_INCIDENT_MIN_RECORDS = 10
AUTO_INCIDENT_REJECTION_RATIO = 0.5

_CATEGORY_BY_CODE = {
    "SCHEMA_MISMATCH": FailureCategory.SCHEMA_VALIDATION,
    "MISSING_REQUIRED_FIELD": FailureCategory.SCHEMA_VALIDATION,
    "TYPE_MISMATCH": FailureCategory.SCHEMA_VALIDATION,
    "FORMAT_MISMATCH": FailureCategory.SCHEMA_VALIDATION,
    "INVALID_ENUM": FailureCategory.SCHEMA_VALIDATION,
    "MALFORMED_PAYLOAD": FailureCategory.SCHEMA_VALIDATION,
    "MISSING_PARTNER_IDENTIFIER": FailureCategory.SCHEMA_VALIDATION,
    "PARTNER_MISMATCH": FailureCategory.BUSINESS_RULE,
    "NEGATIVE_QUANTITY": FailureCategory.BUSINESS_RULE,
    "VALUE_OUT_OF_RANGE": FailureCategory.BUSINESS_RULE,
    "INVALID_TIMESTAMP": FailureCategory.BUSINESS_RULE,
    "REFERENCE_NOT_FOUND": FailureCategory.REFERENTIAL_INTEGRITY,
    "REFERENCE_MISMATCH": FailureCategory.REFERENTIAL_INTEGRITY,
    "SERIAL_FORMAT_INVALID": FailureCategory.REFERENTIAL_INTEGRITY,
}


@dataclass
class IngestionOutcome:
    run_uid: str
    status: RunStatus
    received: int
    accepted: int
    rejected: int
    duplicate: int
    dlq_uids: list[str] = field(default_factory=list)
    drift: list[dict[str, Any]] = field(default_factory=list)
    error_counts: dict[str, int] = field(default_factory=dict)
    incident_number: str | None = None
    message: str = ""

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class RunContext:
    session: Session
    integration: PartnerIntegration
    partner_code: str
    partner_id: int
    record_type: RecordType
    channel: SourceChannel
    run: IngestionRun
    versions: list[SchemaVersion]
    md: MasterData
    received_at: datetime
    actor: Principal
    accepted: int = 0
    rejected: int = 0
    duplicate: int = 0
    schema_rejections: int = 0
    dlq_uids: list[str] = field(default_factory=list)
    raw_records: list[Any] = field(default_factory=list)
    error_counts: Counter = field(default_factory=Counter)
    facility_counts: Counter = field(default_factory=Counter)
    # When replaying a dead-letter entry, failures update that entry instead of creating a new one.
    dlq_override: DeadLetterEvent | None = None

    @property
    def active_version(self) -> SchemaVersion | None:
        return next((v for v in self.versions if v.status == SchemaStatus.ACTIVE), None)


# ----------------------------------------------------------------------------- lookups
def get_partner(session: Session, partner_code: str) -> ManufacturingPartner:
    partner = session.scalar(select(ManufacturingPartner).where(ManufacturingPartner.partner_code == partner_code))
    if partner is None:
        raise NotFoundError(f"Unknown partner '{partner_code}'")
    return partner


def get_integration(
    session: Session, partner_code: str, *, method: IntegrationMethod | None = None, integration_code: str | None = None
) -> PartnerIntegration:
    partner = get_partner(session, partner_code)
    stmt = select(PartnerIntegration).where(PartnerIntegration.partner_id == partner.id)
    if integration_code:
        stmt = stmt.where(PartnerIntegration.integration_code == integration_code)
    elif method:
        stmt = stmt.where(PartnerIntegration.method == method)
    integration = session.scalar(stmt.order_by(PartnerIntegration.id).limit(1))
    if integration is None:
        raise NotFoundError(f"No {method.value if method else ''} integration configured for partner {partner_code}")
    return integration


# ----------------------------------------------------------------------------- run lifecycle
def start_run(
    session: Session,
    *,
    partner_code: str,
    record_type: RecordType,
    channel: SourceChannel,
    source_name: str,
    triggered_by: str,
    content_sha256: str | None = None,
    integration: PartnerIntegration | None = None,
    actor: Principal | None = None,
    received_at: datetime | None = None,
    status: RunStatus = RunStatus.PROCESSING,
) -> RunContext:
    partner = get_partner(session, partner_code)
    method = IntegrationMethod(channel.value) if channel.value in IntegrationMethod.__members__ else None
    integration = integration or get_integration(session, partner_code, method=method)
    now = received_at or utcnow()
    run = IngestionRun(
        run_uid=next_run_number(session, "ING"),
        integration_id=integration.id,
        partner_id=partner.id,
        channel=channel,
        record_type=record_type,
        source_name=source_name[:255],
        content_sha256=content_sha256,
        status=status,
        started_at=now,
        triggered_by=triggered_by[:80],
    )
    session.add(run)
    session.flush()
    versions = load_schemas(session, partner_code, record_type)
    return RunContext(
        session=session,
        integration=integration,
        partner_code=partner_code,
        partner_id=partner.id,
        record_type=record_type,
        channel=channel,
        run=run,
        versions=versions,
        md=load_master_data(session),
        received_at=now,
        actor=actor or SYSTEM_PRINCIPAL,
    )


def find_duplicate_run(session: Session, integration_id: int, content_sha256: str) -> IngestionRun | None:
    return session.scalar(
        select(IngestionRun)
        .where(
            IngestionRun.integration_id == integration_id,
            IngestionRun.content_sha256 == content_sha256,
            IngestionRun.status.notin_([RunStatus.FAILED, RunStatus.DUPLICATE]),
        )
        .order_by(IngestionRun.id)
        .limit(1)
    )


def _external_id(ctx: RunContext, raw: Any, canonical: dict[str, Any] | None) -> str | None:
    rt = ctx.record_type
    if canonical is not None:
        key = EXTERNAL_ID_FIELD.get(rt)
        if key:
            return str(canonical.get(key))[:80]
        if rt == RecordType.PRODUCTION_SUMMARY:
            return (
                f"{canonical['line_code']}|{canonical['work_order_number']}|{canonical['production_date']}|"
                f"{canonical.get('shift') or 'ALL'}"
            )[:80]
        if rt == RecordType.SERIAL_MANIFEST:
            return f"{canonical['batch_number']}|{canonical['serial_number']}"[:80]
    if isinstance(raw, dict) and ctx.active_version:
        key = EXTERNAL_ID_FIELD.get(rt)
        for spec in ctx.active_version.fields:
            if key and spec.maps_to == key and raw.get(spec.name):
                return str(raw[spec.name])[:80]
    return None


def _facility_of(ctx: RunContext, raw: Any, canonical: dict[str, Any] | None) -> str | None:
    if canonical and canonical.get("facility_code"):
        return str(canonical["facility_code"])
    if isinstance(raw, dict):
        for v in ctx.versions:
            for spec in v.fields:
                if spec.maps_to == "facility_code" and raw.get(spec.name):
                    return str(raw[spec.name])
    return None


def process_raw(ctx: RunContext, index: int, raw: Any, *, existing: IngestionRecord | None = None) -> RecordStatus:
    """Validate and apply one raw record. Returns the final record status."""
    session = ctx.session
    payload = raw if isinstance(raw, dict) else {"_raw": str(raw)}
    rec = existing or IngestionRecord(
        run_id=ctx.run.id,
        partner_id=ctx.partner_id,
        record_type=ctx.record_type,
        record_index=index,
        payload=payload,
        content_sha256=record_hash(payload),
        status=RecordStatus.RECEIVED,
        received_at=ctx.received_at,
    )
    if existing is None:
        session.add(rec)
        session.flush()
    ctx.raw_records.append(raw)

    if not isinstance(raw, dict):
        return _reject(
            ctx,
            rec,
            raw,
            [
                RecordError(
                    "MALFORMED_PAYLOAD", None, "Record is not a JSON object / well-formed CSV row", str(raw)[:120]
                )
            ],
            schema_version=None,
        )
    version = select_version(ctx.versions, {k for k, v in raw.items() if v is not None})
    active = ctx.active_version
    if version is None and active is not None and not (set(raw) - (active.names | active.companion_names)):
        # Same structure as the active schema, just incomplete: validate against it to get precise,
        # field-level errors (e.g. MISSING_PARTNER_IDENTIFIER) instead of a generic schema mismatch.
        version = active
    if version is None:
        missing = sorted(active.required_names - set(raw)) if active else []
        unexpected = sorted(set(raw) - (active.names | active.companion_names)) if active else sorted(raw)
        err = RecordError(
            "SCHEMA_MISMATCH",
            None,
            f"Record does not match any accepted schema version (expected "
            f"v{active.version if active else '?'}); missing {missing or '-'}, unexpected "
            f"{unexpected or '-'}",
        )
        ctx.schema_rejections += 1
        return _reject(ctx, rec, raw, [err], schema_version=None, extra={"missing": missing, "unexpected": unexpected})
    canonical, errors = map_record(version, raw, context={"partner_code": ctx.partner_code})
    rec.external_record_id = _external_id(ctx, raw, canonical)
    if errors:
        if any(_CATEGORY_BY_CODE.get(e.code) == FailureCategory.SCHEMA_VALIDATION for e in errors):
            ctx.schema_rejections += 1
        return _reject(ctx, rec, raw, errors, schema_version=version.version)
    assert canonical is not None
    ctx.facility_counts[_facility_of(ctx, raw, canonical) or "-"] += 1
    errors = reference_errors(ctx.md, ctx.record_type, canonical) or business_rule_errors(
        ctx.record_type, canonical, ctx.received_at
    )
    if errors:
        return _reject(ctx, rec, raw, errors, schema_version=version.version, canonical=canonical)

    rec.canonical = _jsonable(canonical)
    # Idempotency: an identical record already accepted is ignored (DUPLICATE).
    if rec.external_record_id:
        prior = session.scalar(
            select(IngestionRecord)
            .where(
                IngestionRecord.partner_id == ctx.partner_id,
                IngestionRecord.record_type == ctx.record_type,
                IngestionRecord.external_record_id == rec.external_record_id,
                IngestionRecord.status.in_([RecordStatus.ACCEPTED, RecordStatus.REPROCESSED]),
                IngestionRecord.id != rec.id,
            )
            .limit(1)
        )
        if prior is not None and prior.content_sha256 == rec.content_sha256:
            return _mark(ctx, rec, RecordStatus.DUPLICATE)
    try:
        with session.begin_nested():
            result = apply_record(
                session,
                ctx.md,
                ctx.record_type,
                canonical,
                channel=ctx.channel,
                ingestion_record_id=rec.id,
                received_at=ctx.received_at,
            )
    except ApplyError as exc:
        return _reject(
            ctx,
            rec,
            raw,
            [RecordError(exc.code, None, exc.message)],
            schema_version=version.version,
            category=exc.category,
            extra=exc.details,
            retryable=exc.retryable,
            canonical=canonical,
        )
    except IntegrityError as exc:
        return _reject(
            ctx,
            rec,
            raw,
            [RecordError("CONSTRAINT_VIOLATION", None, str(exc.orig).splitlines()[0][:300])],
            schema_version=version.version,
            category=FailureCategory.DUPLICATE_CONFLICT,
            canonical=canonical,
        )
    rec.applied_entity_type = result.entity_type
    rec.applied_entity_id = result.entity_id
    return _mark(ctx, rec, RecordStatus.DUPLICATE if result.duplicate else RecordStatus.ACCEPTED)


def _mark(ctx: RunContext, rec: IngestionRecord, status: RecordStatus) -> RecordStatus:
    rec.status = status
    rec.processed_at = utcnow()
    if status == RecordStatus.DUPLICATE:
        ctx.duplicate += 1
    else:
        ctx.accepted += 1
    return status


def _reject(
    ctx: RunContext,
    rec: IngestionRecord,
    raw: Any,
    errors: list[RecordError],
    *,
    schema_version: str | None,
    category: FailureCategory | None = None,
    extra: dict[str, Any] | None = None,
    retryable: bool = False,
    canonical: dict[str, Any] | None = None,
) -> RecordStatus:
    primary = errors[0]
    category = category or _CATEGORY_BY_CODE.get(primary.code, FailureCategory.PROCESSING_ERROR)
    details = {"errors": [e.as_dict() for e in errors], "schema_version": schema_version, **(extra or {})}
    rec.status = RecordStatus.DEAD_LETTERED
    rec.error_code = primary.code[:40]
    rec.error_details = _jsonable(details)
    rec.processed_at = utcnow()
    if canonical is not None:
        rec.canonical = _jsonable(canonical)
    if rec.external_record_id is None:
        rec.external_record_id = _external_id(ctx, raw, canonical)
    ctx.rejected += 1
    ctx.error_counts[primary.code] += 1
    if canonical is None:  # records with a canonical form were already counted before reference checks
        ctx.facility_counts[_facility_of(ctx, raw, canonical) or "-"] += 1
    if ctx.dlq_override is not None:
        existing = ctx.dlq_override
        existing.failure_category = category
        existing.error_code = primary.code[:40]
        existing.error_message = "; ".join(e.message for e in errors)[:4000]
        existing.last_attempt_at = utcnow()
        ctx.dlq_uids.append(existing.dlq_uid)
        return RecordStatus.DEAD_LETTERED
    dlq = DeadLetterEvent(
        dlq_uid=next_dlq_number(ctx.session),
        integration_id=ctx.integration.id,
        partner_id=ctx.partner_id,
        ingestion_record_id=rec.id,
        run_id=ctx.run.id,
        record_type=ctx.record_type,
        failure_category=category,
        error_code=primary.code[:40],
        error_message="; ".join(e.message for e in errors)[:4000],
        payload=raw if isinstance(raw, dict) else {"_raw": str(raw)},
        attempts=0,
        max_attempts=ctx.integration.retry_max_attempts,
        is_retryable=retryable,
        status=DlqStatus.OPEN,
        created_at=ctx.received_at,
    )
    ctx.session.add(dlq)
    ctx.session.flush()
    ctx.dlq_uids.append(dlq.dlq_uid)
    return RecordStatus.DEAD_LETTERED


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def finish_run(ctx: RunContext, *, raise_incident: bool = True) -> IngestionOutcome:
    session, run = ctx.session, ctx.run
    received = ctx.accepted + ctx.rejected + ctx.duplicate
    run.records_received = received
    run.records_accepted = ctx.accepted
    run.records_rejected = ctx.rejected
    run.records_duplicate = ctx.duplicate
    run.finished_at = utcnow()
    run.schema_version = ctx.active_version.version if ctx.active_version else None
    if received and ctx.rejected == received:
        run.status = RunStatus.FAILED
    elif ctx.rejected:
        run.status = RunStatus.COMPLETED_WITH_ERRORS
    else:
        run.status = RunStatus.COMPLETED
    if ctx.error_counts:
        run.error_summary = ", ".join(f"{code} x{n}" for code, n in ctx.error_counts.most_common(5))

    drift_issues: list[DriftIssue] = []
    if ctx.schema_rejections and ctx.active_version:
        drift_issues = detect_drift(ctx.active_version, ctx.raw_records)
        message = drift_summary_message(drift_issues, ctx.partner_code, ctx.record_type, ctx.active_version.version)
        for issue in drift_issues:
            session.add(
                SchemaDriftEvent(
                    integration_id=ctx.integration.id,
                    partner_id=ctx.partner_id,
                    run_id=run.id,
                    record_type=ctx.record_type,
                    expected_version=ctx.active_version.version,
                    drift_type=issue.drift_type,
                    field_name=issue.field_name[:80],
                    expected=(issue.expected or "")[:160] or None,
                    observed=(issue.observed or "")[:160] or None,
                    suggested_mapping=issue.suggested_mapping,
                    affected_records=issue.affected_records,
                    sample_record_refs=issue.sample_record_refs,
                    message=issue.message,
                    status=DriftStatus.OPEN,
                    detected_at=ctx.received_at,
                )
            )
        if message:
            run.error_summary = (run.error_summary or "") + " | schema drift detected"
    session.flush()
    outcome = IngestionOutcome(
        run_uid=run.run_uid,
        status=run.status,
        received=received,
        accepted=ctx.accepted,
        rejected=ctx.rejected,
        duplicate=ctx.duplicate,
        dlq_uids=ctx.dlq_uids,
        drift=[
            {
                "type": i.drift_type.value,
                "field": i.field_name,
                "observed": i.observed,
                "suggested_mapping": i.suggested_mapping,
                "affected_records": i.affected_records,
                "message": i.message,
            }
            for i in drift_issues
        ],
        error_counts=dict(ctx.error_counts),
    )
    if raise_incident:
        outcome.incident_number = _maybe_raise_incident(ctx, outcome, drift_issues)
    outcome.message = _summary_line(ctx, outcome)
    record_audit(
        session,
        actor=ctx.actor,
        action="partnersync.ingest",
        entity_type="ingestion_run",
        entity_id=run.run_uid,
        details={
            "partner": ctx.partner_code,
            "record_type": ctx.record_type.value,
            "channel": ctx.channel.value,
            "received": received,
            "accepted": ctx.accepted,
            "rejected": ctx.rejected,
            "duplicate": ctx.duplicate,
            "status": run.status.value,
        },
    )
    return outcome


def _summary_line(ctx: RunContext, o: IngestionOutcome) -> str:
    text = (
        f"{o.run_uid}: {o.received} received, {o.accepted} accepted, {o.duplicate} duplicate (ignored), "
        f"{o.rejected} rejected to the dead-letter queue"
    )
    if o.drift:
        text += f"; schema drift detected ({len(o.drift)} issue(s))"
    if o.incident_number:
        text += f"; incident {o.incident_number}"
    return text


def _maybe_raise_incident(ctx: RunContext, outcome: IngestionOutcome, drift: list[DriftIssue]) -> str | None:
    from forgeops.core import incidents
    from forgeops.core.sla import suggest_severity

    if (
        outcome.received < AUTO_INCIDENT_MIN_RECORDS
        or outcome.rejected / outcome.received < AUTO_INCIDENT_REJECTION_RATIO
    ):
        return None
    facility = next((f for f, _ in ctx.facility_counts.most_common() if f != "-" and f in ctx.md.facilities), None)
    key = f"INGESTION|{ctx.partner_code}|{facility or 'ALL'}|{ctx.record_type.value}"
    top_codes = ", ".join(f"{c} x{n}" for c, n in Counter(outcome.error_counts).most_common(3))
    existing = incidents.open_ticket_for_recurrence(ctx.session, key)
    system = SYSTEM_PRINCIPAL
    if existing is not None:
        incidents.add_note(
            ctx.session,
            system,
            existing.ticket_number,
            f"Ingestion run {outcome.run_uid} again rejected {outcome.rejected}/{outcome.received} "
            f"records ({top_codes}).",
        )
        ticket_number = existing.ticket_number
    else:
        severity = suggest_severity(
            data_flow_stopped=outcome.rejected == outcome.received,
            affected_records=outcome.rejected,
            workaround_available=False,
        )
        description = (
            f"Automated alert: ingestion run {outcome.run_uid} for partner {ctx.partner_code} "
            f"({ctx.record_type.value}, channel {ctx.channel.value}) rejected {outcome.rejected} of "
            f"{outcome.received} records. Top errors: {top_codes}. Rejected records were quarantined in "
            f"the dead-letter queue; no invalid data entered production tables."
        )
        if drift:
            description += " Schema drift: " + " ".join(i.message for i in drift[:4])
        ticket = incidents.create_ticket(
            ctx.session,
            system,
            title=(
                f"{ctx.partner_code} {ctx.record_type.value.replace('_', ' ').lower()} "
                f"ingestion rejecting records" + (f" - {facility}" if facility else "")
            ),
            description=description,
            category=TicketCategory.SCHEMA_CHANGE if drift else TicketCategory.INTEGRATION_FAILURE,
            severity=severity,
            source=TicketSource.INTEGRATION_MONITOR,
            partner_code=ctx.partner_code,
            facility_code=facility,
            recurrence_key=key,
            incident=incidents.IncidentInfo(
                impact_summary=f"{outcome.rejected} {ctx.record_type.value} records not loaded",
                affected_records=outcome.rejected,
                impact_started_at=ctx.received_at,
                detection_method=DetectionMethod.AUTOMATED_MONITORING,
                affected_systems=["PartnerSync", f"{ctx.partner_code} {ctx.channel.value}"],
            ),
        )
        ticket_number = ticket.ticket_number
    incidents.add_evidence(
        ctx.session,
        system,
        ticket_number,
        evidence_type=EvidenceType.INGESTION_RUN,
        reference=outcome.run_uid,
        title=f"Ingestion run {outcome.run_uid}",
        description=top_codes or None,
    )
    if drift:
        incidents.add_evidence(
            ctx.session,
            system,
            ticket_number,
            evidence_type=EvidenceType.SCHEMA_DRIFT,
            reference=f"{outcome.run_uid}:drift",
            title="Schema drift analysis",
            description="; ".join(i.message for i in drift)[:1000],
        )
    return ticket_number


def ingest_records(
    session: Session,
    *,
    partner_code: str,
    record_type: RecordType,
    raw_records: list[Any],
    channel: SourceChannel,
    source_name: str,
    triggered_by: str,
    content_sha256: str | None = None,
    integration: PartnerIntegration | None = None,
    actor: Principal | None = None,
    received_at: datetime | None = None,
    raise_incident: bool = True,
) -> IngestionOutcome:
    """Synchronously ingest a batch of raw partner records through the full pipeline."""
    partner = get_partner(session, partner_code)
    method = IntegrationMethod(channel.value) if channel.value in IntegrationMethod.__members__ else None
    integration = integration or get_integration(session, partner_code, method=method)
    if content_sha256:
        dup = find_duplicate_run(session, integration.id, content_sha256)
        if dup is not None:
            now = received_at or utcnow()
            run = IngestionRun(
                run_uid=next_run_number(session, "ING"),
                integration_id=integration.id,
                partner_id=partner.id,
                channel=channel,
                record_type=record_type,
                source_name=source_name[:255],
                content_sha256=content_sha256,
                status=RunStatus.DUPLICATE,
                records_received=len(raw_records),
                records_duplicate=len(raw_records),
                started_at=now,
                finished_at=now,
                triggered_by=triggered_by[:80],
                error_summary=f"Identical content already processed in run {dup.run_uid}; nothing re-applied",
            )
            session.add(run)
            session.flush()
            return IngestionOutcome(
                run_uid=run.run_uid,
                status=RunStatus.DUPLICATE,
                received=len(raw_records),
                accepted=0,
                rejected=0,
                duplicate=len(raw_records),
                message=f"Duplicate submission of run {dup.run_uid} - ignored (idempotent)",
            )
    ctx = start_run(
        session,
        partner_code=partner_code,
        record_type=record_type,
        channel=channel,
        source_name=source_name,
        triggered_by=triggered_by,
        content_sha256=content_sha256,
        integration=integration,
        actor=actor,
        received_at=received_at,
    )
    for i, raw in enumerate(raw_records):
        process_raw(ctx, i, raw)
    return finish_run(ctx, raise_incident=raise_incident)
