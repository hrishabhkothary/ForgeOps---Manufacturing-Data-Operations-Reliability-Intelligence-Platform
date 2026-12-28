"""Schema registry administration: propose (incl. from detected drift), approve, reject.

Approving a new version makes it ACTIVE and moves the previous ACTIVE version to
DEPRECATED - still accepted, so facilities that have not migrated keep working.
Only administrators (``partnersync:schema_manage``) can approve; every step is audited.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit
from forgeops.common.errors import ConflictError, InvalidTransitionError, NotFoundError, ValidationFailedError
from forgeops.common.timeutils import utcnow
from forgeops.db.enums import DlqStatus, DriftStatus, DriftType, RecordType, SchemaStatus
from forgeops.db.models import DeadLetterEvent, IngestionRun, IntegrationSchema, ManufacturingPartner, SchemaDriftEvent
from forgeops.partnersync.schema_registry import CANONICAL_FIELDS, FieldSpec, convert_value, load_schemas
from forgeops.security.rbac import Permission, Principal

CANDIDATE_DATETIME_FORMATS = [
    "%d/%m/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%d-%m-%Y %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%d.%m.%Y %H:%M:%S",
    "%Y%m%dT%H%M%S",
]
CANDIDATE_DATE_FORMATS = ["%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%Y", "%d.%m.%Y", "%Y%m%d"]


def _partner(session: Session, code: str) -> ManufacturingPartner:
    p = session.scalar(select(ManufacturingPartner).where(ManufacturingPartner.partner_code == code))
    if p is None:
        raise NotFoundError(f"Unknown partner '{code}'")
    return p


def validate_field_specs(record_type: RecordType, fields: list[dict[str, Any]]) -> list[FieldSpec]:
    specs = [FieldSpec.model_validate(f) for f in fields]
    names = [s.name for s in specs]
    if len(names) != len(set(names)):
        raise ValidationFailedError("Field names must be unique")
    canonical = CANONICAL_FIELDS[record_type]
    unknown = sorted({s.maps_to for s in specs} - set(canonical))
    if unknown:
        raise ValidationFailedError(f"Unknown canonical field(s): {unknown}. Allowed: {sorted(canonical)}")
    covered = {s.maps_to for s in specs} | {"partner_code"}
    missing = sorted(k for k, req in canonical.items() if req and k not in covered)
    if missing:
        raise ValidationFailedError(f"Schema does not map required canonical field(s): {missing}")
    return specs


def create_version(
    session: Session,
    actor: Principal,
    *,
    partner_code: str,
    record_type: RecordType,
    version: str,
    fields: list[dict[str, Any]],
    notes: str | None = None,
) -> IntegrationSchema:
    actor.require(Permission.PARTNERSYNC_INGEST)
    partner = _partner(session, partner_code)
    specs = validate_field_specs(record_type, fields)
    if session.scalar(
        select(IntegrationSchema.id).where(
            IntegrationSchema.partner_id == partner.id,
            IntegrationSchema.record_type == record_type,
            IntegrationSchema.version == version,
        )
    ):
        raise ConflictError(f"Schema {partner_code} {record_type.value} v{version} already exists")
    schema = IntegrationSchema(
        partner_id=partner.id,
        record_type=record_type,
        version=version,
        status=SchemaStatus.PROPOSED,
        fields=[s.model_dump(exclude_none=True) for s in specs],
        notes=notes,
        created_at=utcnow(),
    )
    session.add(schema)
    session.flush()
    record_audit(
        session,
        actor=actor,
        action="partnersync.schema.propose",
        entity_type="integration_schema",
        entity_id=schema.id,
        details={"partner": partner_code, "record_type": record_type.value, "version": version},
    )
    return schema


def _infer_format(
    samples: list[str], spec: FieldSpec, companion: str | None, records: list[dict[str, Any]]
) -> str | None:
    candidates = CANDIDATE_DATETIME_FORMATS if spec.type == "datetime" else CANDIDATE_DATE_FORMATS
    for fmt in candidates:
        trial = spec.model_copy(update={"format": fmt, "tz_field": companion})
        if all(convert_value(trial, s, r)[1] is None for s, r in zip(samples, records, strict=True)):
            return fmt
    return None


def propose_from_drift(
    session: Session,
    actor: Principal,
    *,
    partner_code: str,
    record_type: RecordType,
    run_uid: str,
    new_version: str | None = None,
) -> IntegrationSchema:
    """Draft a PROPOSED schema version from the drift detected in ``run_uid``.

    Renames suggested by the drift analysis are applied; datetime/date formats are inferred
    from the quarantined records (a companion UTC-offset field is detected by name). The
    draft must still be reviewed and approved by an administrator.
    """
    actor.require(Permission.PARTNERSYNC_INGEST)
    run = session.scalar(select(IngestionRun).where(IngestionRun.run_uid == run_uid))
    if run is None:
        raise NotFoundError(f"Ingestion run {run_uid} not found")
    versions = load_schemas(session, partner_code, record_type)
    active = next((v for v in versions if v.status == SchemaStatus.ACTIVE), None)
    if active is None:
        raise ValidationFailedError("No ACTIVE schema to derive from")
    drift = list(session.scalars(select(SchemaDriftEvent).where(SchemaDriftEvent.run_id == run.id)))
    renames = {d.field_name: d.observed for d in drift if d.drift_type == DriftType.POSSIBLE_RENAME and d.observed}
    unexpected = [d.field_name for d in drift if d.drift_type == DriftType.UNEXPECTED_FIELD]
    payloads = [
        p
        for (p,) in session.execute(select(DeadLetterEvent.payload).where(DeadLetterEvent.run_id == run.id).limit(200))
        if isinstance(p, dict)
    ]
    if not payloads:
        raise ValidationFailedError("No quarantined records found for this run")
    companion = next((u for u in unexpected if any(t in u.lower() for t in ("offset", "tz", "zone"))), None)
    new_fields: list[dict[str, Any]] = []
    notes: list[str] = []
    for spec in active.fields:
        name = renames.get(spec.name, spec.name)
        draft = spec.model_copy(update={"name": name})
        if name != spec.name:
            notes.append(f"'{spec.name}' renamed to '{name}'")
        if draft.type in ("datetime", "date"):
            rows = [p for p in payloads if p.get(name)]
            samples = [str(p[name]) for p in rows]
            if samples and any(convert_value(draft, s, r)[1] for s, r in zip(samples, rows, strict=True)):
                fmt = _infer_format(samples, draft, companion, rows)
                if fmt:
                    draft = draft.model_copy(update={"format": fmt, "tz_field": companion})
                    notes.append(
                        f"'{name}' format inferred as {fmt}"
                        + (f" with offset field '{companion}'" if companion else "")
                    )
                else:
                    notes.append(f"Could not infer the format of '{name}' - edit before approval")
        new_fields.append(draft.model_dump(exclude_none=True))
    ignored = [u for u in unexpected if u != companion]
    if ignored:
        notes.append(f"New field(s) not mapped (ignored): {', '.join(ignored)}")
    # Next major version above every version ever registered (rejected proposals keep their number).
    taken = session.scalars(
        select(IntegrationSchema.version).where(
            IntegrationSchema.partner_id == _partner(session, partner_code).id,
            IntegrationSchema.record_type == record_type,
        )
    ).all()
    majors = [int(v.split(".")[0]) for v in [active.version, *taken] if v.split(".")[0].isdigit()]
    version = new_version or f"{max(majors) + 1}.0"
    return create_version(
        session,
        actor,
        partner_code=partner_code,
        record_type=record_type,
        version=version,
        fields=new_fields,
        notes=f"Drafted from schema drift in {run_uid}: " + "; ".join(notes) + ".",
    )


def approve(session: Session, actor: Principal, schema_id: int, note: str | None = None) -> IntegrationSchema:
    actor.require(Permission.PARTNERSYNC_SCHEMA_MANAGE)
    schema = session.get(IntegrationSchema, schema_id, with_for_update=True)
    if schema is None:
        raise NotFoundError("Schema version not found")
    if schema.status != SchemaStatus.PROPOSED:
        raise InvalidTransitionError(f"Only PROPOSED versions can be approved (this one is {schema.status.value})")
    validate_field_specs(schema.record_type, schema.fields)
    current = session.scalar(
        select(IntegrationSchema)
        .where(
            IntegrationSchema.partner_id == schema.partner_id,
            IntegrationSchema.record_type == schema.record_type,
            IntegrationSchema.status == SchemaStatus.ACTIVE,
        )
        .with_for_update()
    )
    if current is not None:
        current.status = SchemaStatus.DEPRECATED
        session.flush()
    schema.status = SchemaStatus.ACTIVE
    schema.approved_by = actor.username
    schema.approved_at = utcnow()
    if note:
        schema.notes = ((schema.notes or "") + f"\nApproval note: {note}").strip()
    # Drift events for this partner/record type are now explained by the approved version.
    for d in session.scalars(
        select(SchemaDriftEvent).where(
            SchemaDriftEvent.partner_id == schema.partner_id,
            SchemaDriftEvent.record_type == schema.record_type,
            SchemaDriftEvent.status == DriftStatus.OPEN,
        )
    ):
        d.status = DriftStatus.RESOLVED
    record_audit(
        session,
        actor=actor,
        action="partnersync.schema.approve",
        entity_type="integration_schema",
        entity_id=schema.id,
        details={"version": schema.version, "deprecated_version": current.version if current else None},
    )
    return schema


def reject(session: Session, actor: Principal, schema_id: int, reason: str) -> IntegrationSchema:
    actor.require(Permission.PARTNERSYNC_SCHEMA_MANAGE)
    schema = session.get(IntegrationSchema, schema_id)
    if schema is None:
        raise NotFoundError("Schema version not found")
    if schema.status != SchemaStatus.PROPOSED:
        raise InvalidTransitionError("Only PROPOSED versions can be rejected")
    schema.status = SchemaStatus.REJECTED
    schema.notes = ((schema.notes or "") + f"\nRejected: {reason}").strip()
    record_audit(
        session,
        actor=actor,
        action="partnersync.schema.reject",
        entity_type="integration_schema",
        entity_id=schema.id,
        details={"reason": reason},
    )
    return schema


def open_dlq_count_for_run(session: Session, run_id: int) -> int:
    return len(
        list(
            session.scalars(
                select(DeadLetterEvent.id).where(
                    DeadLetterEvent.run_id == run_id, DeadLetterEvent.status == DlqStatus.OPEN
                )
            )
        )
    )


def schema_rows(session: Session, partner_code: str | None = None) -> list[dict[str, Any]]:
    stmt = (
        select(IntegrationSchema, ManufacturingPartner.partner_code)
        .join(ManufacturingPartner, ManufacturingPartner.id == IntegrationSchema.partner_id)
        .order_by(ManufacturingPartner.partner_code, IntegrationSchema.record_type, IntegrationSchema.created_at.desc())
    )
    if partner_code:
        stmt = stmt.where(ManufacturingPartner.partner_code == partner_code)
    out = []
    for s, code in session.execute(stmt):
        out.append(
            {
                "id": s.id,
                "partner_code": code,
                "record_type": s.record_type.value,
                "version": s.version,
                "status": s.status.value,
                "fields": s.fields,
                "notes": s.notes,
                "approved_by": s.approved_by,
                "approved_at": s.approved_at,
                "created_at": s.created_at,
            }
        )
    return out
