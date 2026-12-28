"""PartnerSync: ingestion channels, monitoring, schema registry, dead-letter queue, simulator."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.api import serializers as ser
from forgeops.api.deps import client_ip, get_db, get_ro_db, require
from forgeops.api.schemas import (
    BulkReprocessRequest,
    DiscardRequest,
    PullRequest,
    RecordsIn,
    ReprocessRequest,
    SchemaDecision,
    SchemaFromDriftRequest,
    SchemaProposeRequest,
    SimulatorConfigUpdate,
    StreamRequest,
    WebhookTestRequest,
)
from forgeops.audit.service import record_audit, record_audit_now
from forgeops.common.errors import AuthenticationError, NotFoundError, ValidationFailedError
from forgeops.db.enums import (
    AuditOutcome,
    DlqStatus,
    FailureCategory,
    IntegrationMethod,
    RecordType,
    RequestDirection,
    SourceChannel,
)
from forgeops.db.models import IngestionRecord, IngestionRun, PartnerIntegration, SchemaDriftEvent
from forgeops.partnersync import connectors, dlq, monitoring, schema_admin, simulator
from forgeops.partnersync.credentials import API_KEY_HEADER, SIGNATURE_HEADER, sign_webhook, verify_partner_api_key
from forgeops.partnersync.pipeline import get_integration, get_partner, ingest_records
from forgeops.security.rbac import Permission, Principal

router = APIRouter(prefix="/api/v1/partnersync", tags=["PartnerSync"])
READ = require(Permission.PARTNERSYNC_READ)
INGEST = require(Permission.PARTNERSYNC_INGEST)
REPROCESS = require(Permission.PARTNERSYNC_REPROCESS)


def _scope_partner(principal: Principal) -> int | None:
    return principal.partner_scope


# ----------------------------------------------------------------------------- monitoring
@router.get("/integrations", summary="Integrations with health status and metrics")
def integrations(
    window_hours: int = Query(72, ge=1, le=24 * 31),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_ro_db),
) -> list[dict[str, Any]]:
    return monitoring.integration_health(session, window_hours=window_hours, partner_id=_scope_partner(principal))


@router.get(
    "/integrations/{integration_code}/timeseries",
    summary="Request volume, errors and latency over time for one integration",
)
def timeseries(
    integration_code: str,
    hours: int = Query(72, ge=1, le=24 * 31),
    bucket_minutes: int = Query(60, ge=5, le=1440),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_ro_db),
) -> dict[str, Any]:
    integration = session.scalar(
        select(PartnerIntegration).where(PartnerIntegration.integration_code == integration_code)
    )
    if integration is None or not principal.can_see_partner(integration.partner_id):
        raise NotFoundError(f"Integration {integration_code} not found")
    return {
        "integration_code": integration_code,
        "series": monitoring.request_timeseries(session, integration.id, hours=hours, bucket_minutes=bucket_minutes),
        "status_codes": monitoring.status_code_breakdown(session, integration.id, hours=hours),
    }


@router.get("/runs", summary="Recent ingestion runs")
def runs(
    status: str | None = None,
    limit: int = Query(100, le=500),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_ro_db),
) -> list[dict[str, Any]]:
    return monitoring.recent_runs(session, partner_id=_scope_partner(principal), limit=limit, status=status)


@router.get("/runs/{run_uid}", summary="Run detail with per-record outcomes")
def run_detail(run_uid: str, principal: Principal = Depends(READ), session: Session = Depends(get_db)):
    run = session.scalar(select(IngestionRun).where(IngestionRun.run_uid == run_uid))
    if run is None or not principal.can_see_partner(run.partner_id):
        raise NotFoundError(f"Run {run_uid} not found")
    records = list(
        session.scalars(
            select(IngestionRecord)
            .where(IngestionRecord.run_id == run.id)
            .order_by(IngestionRecord.record_index)
            .limit(500)
        )
    )
    drift = list(session.scalars(select(SchemaDriftEvent).where(SchemaDriftEvent.run_id == run.id)))
    partners = ser.partner_codes(session)
    return {
        "run_uid": run.run_uid,
        "partner_code": partners.get(run.partner_id),
        "channel": run.channel.value,
        "record_type": run.record_type.value if run.record_type else None,
        "source_name": run.source_name,
        "status": run.status.value,
        "schema_version": run.schema_version,
        "records_received": run.records_received,
        "records_accepted": run.records_accepted,
        "records_rejected": run.records_rejected,
        "records_duplicate": run.records_duplicate,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "triggered_by": run.triggered_by,
        "error_summary": run.error_summary,
        "records": [
            {
                "record_index": r.record_index,
                "external_record_id": r.external_record_id,
                "status": r.status.value,
                "error_code": r.error_code,
                "error_details": r.error_details,
                "applied_entity_type": r.applied_entity_type,
                "payload": r.payload,
            }
            for r in records
        ],
        "drift": [ser.drift(d, partners, {run.id: run.run_uid}) for d in drift],
    }


@router.get("/schema-drift", summary="List schema drift observations")
def schema_drift(
    status: str | None = None,
    limit: int = Query(100, le=500),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(SchemaDriftEvent).order_by(SchemaDriftEvent.detected_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(SchemaDriftEvent.status == status)
    if principal.partner_scope is not None:
        stmt = stmt.where(SchemaDriftEvent.partner_id == principal.partner_scope)
    rows = list(session.scalars(stmt))
    runs_map = dict(
        session.execute(
            select(IngestionRun.id, IngestionRun.run_uid).where(
                IngestionRun.id.in_({d.run_id for d in rows if d.run_id})
            )
        ).all()
    )
    return [ser.drift(d, ser.partner_codes(session), runs_map) for d in rows]


# ----------------------------------------------------------------------------- schema registry
@router.get("/schemas", summary="List schema versions in the registry")
def schemas(
    partner_code: str | None = None, principal: Principal = Depends(READ), session: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    rows = schema_admin.schema_rows(session, partner_code)
    if principal.partner_scope is not None:
        own = get_partner_code(session, principal.partner_scope)
        rows = [r for r in rows if r["partner_code"] == own]
    return rows


def get_partner_code(session: Session, partner_id: int) -> str:
    return ser.partner_codes(session)[partner_id]


@router.post("/schemas", status_code=201, summary="Propose a new schema version")
def propose_schema(
    body: SchemaProposeRequest, principal: Principal = Depends(INGEST), session: Session = Depends(get_db)
) -> dict[str, Any]:
    schema = schema_admin.create_version(
        session,
        principal,
        partner_code=body.partner_code,
        record_type=body.record_type,
        version=body.version,
        fields=body.fields,
        notes=body.notes,
    )
    session.commit()
    return {"id": schema.id, "status": schema.status.value, "version": schema.version}


@router.post("/schemas/from-drift", status_code=201, summary="Draft a schema version from detected drift")
def propose_from_drift(
    body: SchemaFromDriftRequest, principal: Principal = Depends(INGEST), session: Session = Depends(get_db)
) -> dict[str, Any]:
    schema = schema_admin.propose_from_drift(
        session, principal, partner_code=body.partner_code, record_type=body.record_type, run_uid=body.run_uid
    )
    session.commit()
    return {
        "id": schema.id,
        "status": schema.status.value,
        "version": schema.version,
        "fields": schema.fields,
        "notes": schema.notes,
    }


@router.post("/schemas/{schema_id}/approve", summary="Approve a proposed schema (administrators)")
def approve_schema(
    schema_id: int,
    body: SchemaDecision,
    principal: Principal = Depends(require(Permission.PARTNERSYNC_SCHEMA_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    schema = schema_admin.approve(session, principal, schema_id, body.note)
    session.commit()
    return {"id": schema.id, "status": schema.status.value, "version": schema.version}


@router.post("/schemas/{schema_id}/reject", summary="Reject a proposed schema version")
def reject_schema(
    schema_id: int,
    body: SchemaDecision,
    principal: Principal = Depends(require(Permission.PARTNERSYNC_SCHEMA_MANAGE)),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    schema = schema_admin.reject(session, principal, schema_id, body.note or "Rejected")
    session.commit()
    return {"id": schema.id, "status": schema.status.value}


# ----------------------------------------------------------------------------- ingestion channels
@router.post("/uploads", summary="Upload a partner CSV or JSON file")
async def upload(
    file: UploadFile = File(...),
    partner_code: str = Form(...),
    record_type: RecordType | None = Form(None),
    principal: Principal = Depends(INGEST),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    content = await file.read()
    outcome = connectors.ingest_file(
        session, principal, partner_code.upper(), file.filename or "upload", content, record_type=record_type
    )
    session.commit()
    return outcome.as_dict()


@router.post("/partners/{partner_code}/records", summary="REST push: a partner submits JSON records")
def push_records(
    partner_code: str,
    body: RecordsIn,
    request: Request,
    api_key: str | None = Header(None, alias=API_KEY_HEADER),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    partner_code = partner_code.upper()
    get_partner(session, partner_code)
    if not verify_partner_api_key(partner_code, api_key):
        record_audit_now(
            actor=None,
            action="partnersync.rest_push",
            outcome=AuditOutcome.DENIED,
            entity_type="partner",
            entity_id=partner_code,
            details={"reason": "invalid_api_key"},
            client_ip=client_ip(request),
        )
        raise AuthenticationError(f"Missing or invalid {API_KEY_HEADER}", code="invalid_api_key")
    integration = get_integration(session, partner_code, method=IntegrationMethod.REST_API)
    outcome = ingest_records(
        session,
        partner_code=partner_code,
        record_type=body.record_type,
        raw_records=body.records,
        channel=SourceChannel.REST_API,
        source_name=body.source_name,
        triggered_by=f"api-key:{partner_code}",
        integration=integration,
    )
    connectors.log_request(
        session,
        integration,
        direction=RequestDirection.INBOUND,
        method="POST",
        endpoint=request.url.path,
        status_code=200,
        latency_ms=0,
        records=len(body.records),
    )
    session.commit()
    return outcome.as_dict()


@router.post("/webhooks/{partner_code}", summary="Signed partner webhook (HMAC-SHA256, X-ForgeOps-Signature)")
async def webhook(
    partner_code: str,
    request: Request,
    signature: str | None = Header(None, alias=SIGNATURE_HEADER),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    body = await request.body()
    outcome = connectors.handle_webhook(session, partner_code.upper(), body, signature, client_ip=client_ip(request))
    session.commit()
    return {"accepted": True, **outcome.as_dict()}


@router.post("/pull/{partner_code}", summary="Poll the partner REST API now (retries with backoff)")
def pull(
    partner_code: str, body: PullRequest, principal: Principal = Depends(INGEST), session: Session = Depends(get_db)
) -> dict[str, Any]:
    result = connectors.pull_rest_events(session, principal, partner_code.upper(), max_pages=body.max_pages)
    session.commit()
    return result.as_dict()


@router.post("/stream/{partner_code}/simulate", summary="Simulate stream messages and process the queue")
def simulate_stream(
    partner_code: str, body: StreamRequest, principal: Principal = Depends(INGEST), session: Session = Depends(get_db)
) -> dict[str, Any]:
    result = connectors.simulate_stream(
        session, principal, partner_code.upper(), n_devices=body.devices, process=body.process
    )
    session.commit()
    return result


@router.post("/stream/process", summary="Process queued stream records (FOR UPDATE SKIP LOCKED)")
def process_stream(principal: Principal = Depends(INGEST), session: Session = Depends(get_db)) -> dict[str, Any]:
    outcomes = connectors.process_stream_queue(session)
    record_audit(
        session,
        actor=principal,
        action="partnersync.stream.process",
        entity_type="ingestion_run",
        details={"runs": len(outcomes)},
    )
    session.commit()
    return {"processed_runs": [o.as_dict() for o in outcomes]}


@router.post("/webhooks/{partner_code}/test", summary="Send a correctly signed test webhook through the endpoint")
def webhook_test(
    partner_code: str,
    body: WebhookTestRequest,
    principal: Principal = Depends(INGEST),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    partner_code = partner_code.upper()
    payload, events = connectors.build_test_webhook(session, partner_code, body.devices)
    outcome = connectors.handle_webhook(session, partner_code, payload, sign_webhook(partner_code, payload))
    record_audit(
        session,
        actor=principal,
        action="partnersync.webhook.test",
        entity_type="ingestion_run",
        entity_id=outcome.run_uid,
        details={"events": events},
    )
    session.commit()
    return outcome.as_dict()


@router.post("/batch/run", summary="Run the scheduled batch job now (drop folder + due retries)")
def batch_run(principal: Principal = Depends(INGEST)) -> dict[str, Any]:
    from forgeops.partnersync.scheduler import run_once

    result = run_once()
    record_audit_now(
        actor=principal,
        action="partnersync.batch.run",
        outcome=AuditOutcome.SUCCESS,
        details={"files": len(result["files"])},
    )
    return result


# ----------------------------------------------------------------------------- dead-letter queue
@router.get("/dlq", summary="List dead-letter entries")
def list_dlq(
    status: list[DlqStatus] | None = Query(None),
    partner_code: str | None = None,
    error_code: str | None = None,
    run_uid: str | None = None,
    category: FailureCategory | None = None,
    limit: int = Query(200, le=1000),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(READ),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    items, total = dlq.list_dlq(
        session,
        principal,
        status=status,
        partner_code=partner_code,
        error_code=error_code,
        run_uid=run_uid,
        category=category,
        limit=limit,
        offset=offset,
    )
    runs_map = dict(
        session.execute(
            select(IngestionRun.id, IngestionRun.run_uid).where(
                IngestionRun.id.in_({e.run_id for e in items if e.run_id})
            )
        ).all()
    )
    partners = ser.partner_codes(session)
    return {
        "total": total,
        "items": [ser.dlq(e, partners, runs_map, include_payload=False) for e in items],
        "summary": dlq.dlq_summary(session, principal),
    }


@router.get("/dlq/{dlq_uid}", summary="Get one dead-letter entry with its raw payload")
def get_dlq(dlq_uid: str, principal: Principal = Depends(READ), session: Session = Depends(get_db)):
    e = dlq.get_dlq(session, principal, dlq_uid)
    runs_map = {e.run_id: session.get(IngestionRun, e.run_id).run_uid} if e.run_id else {}
    return ser.dlq(e, ser.partner_codes(session), runs_map)


@router.post("/dlq/{dlq_uid}/reprocess", summary="Replay one entry through the pipeline (optionally corrected)")
def reprocess(
    dlq_uid: str, body: ReprocessRequest, principal: Principal = Depends(REPROCESS), session: Session = Depends(get_db)
) -> dict[str, Any]:
    result = dlq.reprocess(session, principal, dlq_uid, corrected_payload=body.corrected_payload, note=body.note)
    session.commit()
    return result.as_dict()


@router.post("/dlq/{dlq_uid}/discard", summary="Discard a dead-letter entry (reason required; the entry is kept)")
def discard(
    dlq_uid: str, body: DiscardRequest, principal: Principal = Depends(REPROCESS), session: Session = Depends(get_db)
) -> dict[str, Any]:
    e = dlq.discard(session, principal, dlq_uid, body.reason)
    session.commit()
    return {"dlq_uid": e.dlq_uid, "status": e.status.value}


@router.post("/dlq/reprocess-batch", summary="Bulk replay by run, partner or error code")
def bulk_reprocess(
    body: BulkReprocessRequest, principal: Principal = Depends(REPROCESS), session: Session = Depends(get_db)
) -> dict[str, Any]:
    if not (body.run_uid or body.partner_code or body.error_code):
        raise ValidationFailedError("Provide run_uid, partner_code or error_code")
    result = dlq.bulk_reprocess(
        session,
        principal,
        run_uid=body.run_uid,
        partner_code=body.partner_code,
        error_code=body.error_code,
        limit=body.limit,
    )
    session.commit()
    return result


# ----------------------------------------------------------------------------- partner simulator (demo)
@router.get("/simulator", summary="Simulated partner API settings (demonstration only)")
def simulator_config(_: Principal = Depends(READ)) -> dict[str, Any]:
    return simulator.config_dict("KAG")


@router.put("/simulator", summary="Inject failures into the simulated Kestrel API")
def update_simulator(body: SimulatorConfigUpdate, principal: Principal = Depends(INGEST)) -> dict[str, Any]:
    simulator.update_config("KAG", **body.model_dump(exclude_none=True))
    record_audit_now(
        actor=principal,
        action="partnersync.simulator.update",
        outcome=AuditOutcome.SUCCESS,
        details=body.model_dump(exclude_none=True),
    )
    return simulator.config_dict("KAG")
