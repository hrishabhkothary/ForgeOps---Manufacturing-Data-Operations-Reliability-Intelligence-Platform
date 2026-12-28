"""Integration connectors: REST pull, webhooks, file upload / drop folder, event stream."""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from forgeops.audit.service import record_audit, record_audit_now
from forgeops.common.errors import AuthenticationError, ValidationFailedError
from forgeops.common.numbering import next_dlq_number
from forgeops.common.timeutils import utcnow
from forgeops.db.enums import (
    AuditOutcome,
    DlqStatus,
    FailureCategory,
    IntegrationMethod,
    RecordStatus,
    RecordType,
    RequestDirection,
    RequestOutcome,
    RunStatus,
    SourceChannel,
)
from forgeops.db.models import ApiRequestLog, DeadLetterEvent, IngestionRecord, IngestionRun, PartnerIntegration
from forgeops.partnersync import partner_formats
from forgeops.partnersync.credentials import partner_api_key, verify_webhook_signature
from forgeops.partnersync.parsers import parse_csv, parse_json_records, sha256_bytes
from forgeops.partnersync.pipeline import (
    IngestionOutcome,
    finish_run,
    get_integration,
    ingest_records,
    process_raw,
    start_run,
)
from forgeops.partnersync.retry import DLQ_RETRY_POLICY, RetryPolicy
from forgeops.partnersync.simulator import PartnerApiSimulator, generate_live_devices
from forgeops.security.rbac import SYSTEM_PRINCIPAL, Principal

log = logging.getLogger(__name__)


def log_request(
    session: Session,
    integration: PartnerIntegration,
    *,
    direction: RequestDirection,
    method: str,
    endpoint: str,
    status_code: int | None,
    latency_ms: int,
    attempt: int = 1,
    outcome: RequestOutcome | None = None,
    error: str | None = None,
    records: int = 0,
    request_id: str | None = None,
    at: datetime | None = None,
) -> ApiRequestLog:
    if outcome is None:
        if status_code is None:
            outcome = RequestOutcome.CONNECTION_ERROR
        elif status_code == 429:
            outcome = RequestOutcome.RATE_LIMITED
        elif status_code >= 500:
            outcome = RequestOutcome.SERVER_ERROR
        elif status_code >= 400:
            outcome = RequestOutcome.CLIENT_ERROR
        else:
            outcome = RequestOutcome.SUCCESS
    row = ApiRequestLog(
        integration_id=integration.id,
        partner_id=integration.partner_id,
        direction=direction,
        http_method=method,
        endpoint=endpoint[:255],
        status_code=status_code,
        latency_ms=latency_ms,
        attempt=attempt,
        outcome=outcome,
        request_id=request_id or uuid.uuid4().hex[:16],
        error_message=error[:500] if error else None,
        records_in_payload=records,
        requested_at=at or utcnow(),
    )
    session.add(row)
    return row


# ----------------------------------------------------------------------------- REST pull (KAG)
@dataclass
class PullResult:
    run_uid: str
    pages_fetched: int
    requests: int
    retries: int
    failed_pages: int
    outcome: IngestionOutcome | None
    dlq_uids: list[str] = field(default_factory=list)
    cursor: str | None = None
    message: str = ""

    def as_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        d["outcome"] = self.outcome.as_dict() if self.outcome else None
        return d


def _transport_for(endpoint: str, transport: httpx.BaseTransport | None) -> httpx.BaseTransport | None:
    if transport is not None:
        return transport
    if endpoint.startswith("simulator://"):
        from forgeops.db.session import readonly_session

        return httpx.MockTransport(PartnerApiSimulator(readonly_session))
    return None


def fetch_page(
    client: httpx.Client,
    session: Session,
    integration: PartnerIntegration,
    partner_code: str,
    url: str,
    params: dict[str, Any],
    policy: RetryPolicy,
    sleep: Callable[[float], None],
) -> tuple[dict[str, Any] | None, int, int | None, str | None]:
    """GET one page with retries. Returns (json | None, attempts, last_status, last_error)."""
    last_status: int | None = None
    last_error: str | None = None
    headers = {"Authorization": f"Bearer {partner_api_key(partner_code)}", "Accept": "application/json"}
    for attempt in range(1, policy.max_attempts + 1):
        started = time.perf_counter()
        retry_after: float | None = None
        try:
            resp = client.get(url, params=params, headers=headers)
            latency = int((time.perf_counter() - started) * 1000)
            last_status = resp.status_code
            items = 0
            if resp.status_code == 200:
                body = resp.json()
                items = len(body.get("items", []))
                log_request(
                    session,
                    integration,
                    direction=RequestDirection.OUTBOUND,
                    method="GET",
                    endpoint=f"{url}?page={params.get('page')}",
                    status_code=200,
                    latency_ms=latency,
                    attempt=attempt,
                    records=items,
                )
                return body, attempt, 200, None
            last_error = resp.text[:300]
            if resp.headers.get("Retry-After"):
                try:
                    retry_after = float(resp.headers["Retry-After"])
                except ValueError:
                    retry_after = None
            log_request(
                session,
                integration,
                direction=RequestDirection.OUTBOUND,
                method="GET",
                endpoint=f"{url}?page={params.get('page')}",
                status_code=resp.status_code,
                latency_ms=latency,
                attempt=attempt,
                error=last_error,
            )
            if not policy.should_retry_status(resp.status_code):
                return None, attempt, resp.status_code, last_error
        except httpx.TimeoutException as exc:
            latency = int((time.perf_counter() - started) * 1000)
            last_status, last_error = None, f"timeout: {exc}"
            log_request(
                session,
                integration,
                direction=RequestDirection.OUTBOUND,
                method="GET",
                endpoint=f"{url}?page={params.get('page')}",
                status_code=None,
                latency_ms=latency,
                attempt=attempt,
                outcome=RequestOutcome.TIMEOUT,
                error=last_error,
            )
        except httpx.TransportError as exc:
            latency = int((time.perf_counter() - started) * 1000)
            last_status, last_error = None, f"connection error: {exc}"
            log_request(
                session,
                integration,
                direction=RequestDirection.OUTBOUND,
                method="GET",
                endpoint=f"{url}?page={params.get('page')}",
                status_code=None,
                latency_ms=latency,
                attempt=attempt,
                outcome=RequestOutcome.CONNECTION_ERROR,
                error=last_error,
            )
        if attempt < policy.max_attempts:
            sleep(policy.delay_for(attempt, retry_after=retry_after))
    return None, policy.max_attempts, last_status, last_error


def pull_rest_events(
    session: Session,
    actor: Principal,
    partner_code: str = "KAG",
    *,
    max_pages: int = 10,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> PullResult:
    integration = get_integration(session, partner_code, method=IntegrationMethod.REST_API)
    endpoint = integration.endpoint_url or f"simulator://{partner_code.lower()}/v2/production-events"
    policy = RetryPolicy(
        max_attempts=integration.retry_max_attempts, base_delay=integration.retry_base_delay_ms / 1000.0, max_delay=4.0
    )
    cursor = (integration.config or {}).get("cursor") or (utcnow() - timedelta(minutes=15)).isoformat()
    ctx = start_run(
        session,
        partner_code=partner_code,
        record_type=RecordType.PRODUCTION_EVENT,
        channel=SourceChannel.REST_API,
        source_name=f"GET {endpoint} since={cursor}",
        triggered_by=actor.username,
        integration=integration,
        actor=actor,
    )
    pages = requests = retries = failed = 0
    dlq_uids: list[str] = []
    with httpx.Client(transport=_transport_for(endpoint, transport), timeout=10.0) as client:
        page = 1
        while page <= max_pages:
            params = {"since": cursor, "page": page, "page_size": 20}
            body, attempts, status, error = fetch_page(
                client, session, integration, partner_code, endpoint, params, policy, sleep
            )
            requests += attempts
            retries += attempts - 1
            if body is None:
                failed += 1
                dlq_uids.append(
                    dead_letter_fetch(session, integration, ctx.run, endpoint, params, status, error, attempts).dlq_uid
                )
                break
            pages += 1
            for item in body.get("items", []):
                process_raw(ctx, len(ctx.raw_records), item)
            if not body.get("has_more"):
                break
            page += 1
    outcome = finish_run(ctx)
    new_cursor = cursor
    if failed == 0:
        new_cursor = utcnow().isoformat()
        integration.config = {**(integration.config or {}), "cursor": new_cursor}
    msg = (
        f"Pulled {pages} page(s) with {requests} request(s) ({retries} retries); "
        f"{outcome.accepted} accepted, {outcome.duplicate} duplicate, {outcome.rejected} rejected"
    )
    if failed:
        msg += f"; {failed} page(s) failed after retries -> dead-letter {', '.join(dlq_uids)} (cursor not advanced)"
    return PullResult(
        run_uid=ctx.run.run_uid,
        pages_fetched=pages,
        requests=requests,
        retries=retries,
        failed_pages=failed,
        outcome=outcome,
        dlq_uids=dlq_uids,
        cursor=new_cursor,
        message=msg,
    )


def dead_letter_fetch(
    session: Session,
    integration: PartnerIntegration,
    run: IngestionRun | None,
    endpoint: str,
    params: dict[str, Any],
    status: int | None,
    error: str | None,
    attempts: int,
    at: datetime | None = None,
) -> DeadLetterEvent:
    now = at or utcnow()
    dlq = DeadLetterEvent(
        dlq_uid=next_dlq_number(session),
        integration_id=integration.id,
        partner_id=integration.partner_id,
        run_id=run.id if run else None,
        record_type=RecordType.PRODUCTION_EVENT,
        failure_category=FailureCategory.FETCH_FAILURE,
        error_code=f"HTTP_{status}" if status else "NETWORK_ERROR",
        error_message=f"Page fetch failed after {attempts} attempts: {error or 'no response'}"[:4000],
        payload={"endpoint": endpoint, "params": params},
        attempts=attempts,
        max_attempts=integration.retry_max_attempts + attempts,
        is_retryable=True,
        next_retry_at=DLQ_RETRY_POLICY.schedule(1, now),
        status=DlqStatus.RETRY_SCHEDULED,
        created_at=now,
        last_attempt_at=now,
    )
    session.add(dlq)
    session.flush()
    return dlq


def refetch_page(
    session: Session,
    actor: Principal,
    dlq: DeadLetterEvent,
    partner_code: str,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, IngestionOutcome | None, str]:
    integration = session.get(PartnerIntegration, dlq.integration_id)
    endpoint = dlq.payload.get("endpoint") or integration.endpoint_url
    params = dict(dlq.payload.get("params") or {})
    policy = RetryPolicy(max_attempts=3, base_delay=integration.retry_base_delay_ms / 1000.0, max_delay=4.0)
    with httpx.Client(transport=_transport_for(endpoint, transport), timeout=10.0) as client:
        body, attempts, status, error = fetch_page(
            client, session, integration, partner_code, endpoint, params, policy, sleep
        )
    dlq.attempts += attempts
    dlq.last_attempt_at = utcnow()
    if body is None:
        dlq.error_message = f"Re-fetch failed after {attempts} attempts: {error or status}"[:4000]
        return False, None, dlq.error_message
    ctx = start_run(
        session,
        partner_code=partner_code,
        record_type=RecordType.PRODUCTION_EVENT,
        channel=SourceChannel.REST_API,
        source_name=f"dlq-refetch:{dlq.dlq_uid}",
        triggered_by=actor.username,
        integration=integration,
        actor=actor,
    )
    for item in body.get("items", []):
        process_raw(ctx, len(ctx.raw_records), item)
    outcome = finish_run(ctx, raise_incident=False)
    return True, outcome, f"Re-fetched page {params.get('page')}: {outcome.message}"


# ----------------------------------------------------------------------------- webhooks (NDS)
WEBHOOK_EVENT_TYPES = {
    "production.event": RecordType.PRODUCTION_EVENT,
    "serial.manifest": RecordType.SERIAL_MANIFEST,
    "shipment.dispatched": RecordType.SHIPMENT_NOTICE,
}


def handle_webhook(
    session: Session,
    partner_code: str,
    body: bytes,
    signature: str | None,
    *,
    verify: bool = True,
    received_at: datetime | None = None,
    client_ip: str | None = None,
) -> IngestionOutcome:
    started = time.perf_counter()
    integration = get_integration(session, partner_code, method=IntegrationMethod.WEBHOOK)
    endpoint = f"/api/v1/partnersync/webhooks/{partner_code}"
    try:
        if verify:
            verify_webhook_signature(partner_code, body, signature)
    except AuthenticationError as exc:
        log_request(
            session,
            integration,
            direction=RequestDirection.INBOUND,
            method="POST",
            endpoint=endpoint,
            status_code=401,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=exc.message,
            at=received_at,
        )
        session.commit()
        record_audit_now(
            actor=None,
            action="partnersync.webhook",
            outcome=AuditOutcome.DENIED,
            entity_type="partner",
            entity_id=partner_code,
            details={"reason": exc.code},
            client_ip=client_ip,
        )
        raise
    try:
        envelope = json.loads(body)
        webhook_id = str(envelope["webhook_id"])
        event_type = str(envelope["event_type"])
        data = envelope["data"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        log_request(
            session,
            integration,
            direction=RequestDirection.INBOUND,
            method="POST",
            endpoint=endpoint,
            status_code=400,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error="malformed envelope",
            at=received_at,
        )
        raise ValidationFailedError("Malformed webhook envelope: expected webhook_id, event_type and data") from exc
    record_type = WEBHOOK_EVENT_TYPES.get(event_type)
    if record_type is None:
        log_request(
            session,
            integration,
            direction=RequestDirection.INBOUND,
            method="POST",
            endpoint=endpoint,
            status_code=422,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=f"unsupported event_type {event_type}",
            at=received_at,
        )
        raise ValidationFailedError(f"Unsupported webhook event_type '{event_type}'")
    if record_type == RecordType.SERIAL_MANIFEST and isinstance(data, dict) and isinstance(data.get("serials"), list):
        records: list[Any] = [
            {
                "wo": data.get("wo"),
                "batch_no": data.get("batch_no"),
                "serial": s,
                "reported_at": data.get("reported_at"),
            }
            for s in data["serials"]
        ]
    else:
        records = data if isinstance(data, list) else [data]
    outcome = ingest_records(
        session,
        partner_code=partner_code,
        record_type=record_type,
        raw_records=records,
        channel=SourceChannel.WEBHOOK,
        source_name=f"webhook:{webhook_id}",
        triggered_by=f"webhook:{partner_code}",
        content_sha256=sha256_bytes(body),
        integration=integration,
        received_at=received_at,
    )
    log_request(
        session,
        integration,
        direction=RequestDirection.INBOUND,
        method="POST",
        endpoint=endpoint,
        status_code=200,
        latency_ms=int((time.perf_counter() - started) * 1000),
        records=len(records),
        at=received_at,
    )
    return outcome


# ----------------------------------------------------------------------------- files (ACW CSV, SPA JSON)
def infer_record_type(filename: str) -> RecordType:
    name = filename.lower()
    if "summary" in name:
        return RecordType.PRODUCTION_SUMMARY
    if "manifest" in name or "serial" in name:
        return RecordType.SERIAL_MANIFEST
    if "asn" in name or "shipment" in name:
        return RecordType.SHIPMENT_NOTICE
    return RecordType.PRODUCTION_EVENT


def ingest_file(
    session: Session,
    actor: Principal,
    partner_code: str,
    filename: str,
    content: bytes,
    *,
    record_type: RecordType | None = None,
    channel: SourceChannel | None = None,
    received_at: datetime | None = None,
) -> IngestionOutcome:
    record_type = record_type or infer_record_type(filename)
    if filename.lower().endswith(".csv"):
        records, _ = parse_csv(content)
        channel = channel or SourceChannel.CSV_BATCH
    elif filename.lower().endswith(".json"):
        records = parse_json_records(content)
        channel = channel or SourceChannel.JSON_UPLOAD
    else:
        raise ValidationFailedError("Only .csv and .json partner files are supported")
    method = IntegrationMethod(channel.value)
    integration = get_integration(session, partner_code, method=method)
    return ingest_records(
        session,
        partner_code=partner_code,
        record_type=record_type,
        raw_records=records,
        channel=channel,
        source_name=filename,
        triggered_by=actor.username,
        content_sha256=sha256_bytes(content),
        integration=integration,
        actor=actor,
        received_at=received_at,
    )


# ----------------------------------------------------------------------------- event stream (SPA)
def enqueue_stream_records(
    session: Session,
    partner_code: str,
    raw_records: list[Any],
    *,
    source_name: str,
    received_at: datetime | None = None,
) -> IngestionRun:
    """Write records to the queue (status RECEIVED). The stream processor consumes them."""
    ctx = start_run(
        session,
        partner_code=partner_code,
        record_type=RecordType.PRODUCTION_EVENT,
        channel=SourceChannel.EVENT_STREAM,
        source_name=source_name,
        triggered_by="stream",
        received_at=received_at,
        status=RunStatus.RECEIVED,
    )
    from forgeops.partnersync.parsers import record_hash

    for i, raw in enumerate(raw_records):
        payload = raw if isinstance(raw, dict) else {"_raw": str(raw)}
        session.add(
            IngestionRecord(
                run_id=ctx.run.id,
                partner_id=ctx.partner_id,
                record_type=ctx.record_type,
                record_index=i,
                payload=payload,
                content_sha256=record_hash(payload),
                status=RecordStatus.RECEIVED,
                received_at=ctx.received_at,
            )
        )
    ctx.run.records_received = len(raw_records)
    log_request(
        session,
        ctx.integration,
        direction=RequestDirection.INBOUND,
        method="STREAM",
        endpoint=f"stream://{partner_code.lower()}/production-events",
        status_code=202,
        latency_ms=5,
        records=len(raw_records),
        at=ctx.received_at,
    )
    session.flush()
    return ctx.run


def process_stream_queue(
    session: Session, *, max_runs: int = 20, received_at: datetime | None = None
) -> list[IngestionOutcome]:
    """Consume queued stream records run by run (``FOR UPDATE SKIP LOCKED`` = safe concurrent workers)."""
    run_ids = list(
        session.scalars(
            select(IngestionRecord.run_id)
            .where(IngestionRecord.status == RecordStatus.RECEIVED)
            .group_by(IngestionRecord.run_id)
            .order_by(IngestionRecord.run_id)
            .limit(max_runs)
        )
    )
    outcomes: list[IngestionOutcome] = []
    for run_id in run_ids:
        records = list(
            session.scalars(
                select(IngestionRecord)
                .where(IngestionRecord.run_id == run_id, IngestionRecord.status == RecordStatus.RECEIVED)
                .order_by(IngestionRecord.record_index)
                .with_for_update(skip_locked=True)
            )
        )
        if not records:
            continue
        run = session.get(IngestionRun, run_id)
        partner_code = _partner_code(session, run.partner_id)
        integration = session.get(PartnerIntegration, run.integration_id)
        from forgeops.partnersync.masterdata import load_master_data
        from forgeops.partnersync.pipeline import RunContext
        from forgeops.partnersync.schema_registry import load_schemas

        run.status = RunStatus.PROCESSING
        ctx = RunContext(
            session=session,
            integration=integration,
            partner_code=partner_code,
            partner_id=run.partner_id,
            record_type=run.record_type or RecordType.PRODUCTION_EVENT,
            channel=run.channel,
            run=run,
            versions=load_schemas(session, partner_code, run.record_type or RecordType.PRODUCTION_EVENT),
            md=load_master_data(session),
            received_at=received_at or records[0].received_at,
            actor=SYSTEM_PRINCIPAL,
        )
        for rec in records:
            process_raw(ctx, rec.record_index, rec.payload.get("_raw", rec.payload), existing=rec)
        outcomes.append(finish_run(ctx))
    return outcomes


def _partner_code(session: Session, partner_id: int) -> str:
    from forgeops.db.models import ManufacturingPartner

    return session.get(ManufacturingPartner, partner_id).partner_code


def simulate_stream(
    session: Session, actor: Principal, partner_code: str = "SPA", *, n_devices: int = 3, process: bool = True
) -> dict[str, Any]:
    events, batch = generate_live_devices(session, partner_code, n_devices)
    if not events:
        return {"message": f"No open {partner_code} batch with remaining capacity - nothing to stream", "events": 0}
    run = enqueue_stream_records(
        session,
        partner_code,
        [partner_formats.spa_event(e) for e in events],
        source_name=f"stream:{partner_code.lower()}:{batch.batch_number}",
    )
    record_audit(
        session,
        actor=actor,
        action="partnersync.stream.simulate",
        entity_type="ingestion_run",
        entity_id=run.run_uid,
        details={"events": len(events), "batch": batch.batch_number},
    )
    result: dict[str, Any] = {
        "run_uid": run.run_uid,
        "events": len(events),
        "batch": batch.batch_number,
        "queued": True,
    }
    if process:
        outcomes = process_stream_queue(session)
        result["processed"] = [o.as_dict() for o in outcomes]
        result["message"] = "; ".join(o.message for o in outcomes)
    else:
        result["message"] = f"{len(events)} events queued in {run.run_uid} (status RECEIVED)"
    return result


def build_test_webhook(session: Session, partner_code: str = "NDS", n_devices: int = 2) -> tuple[bytes, int]:
    """Create a realistic signed-webhook body for an open NDS batch (used by the UI 'send test webhook')."""
    events, _ = generate_live_devices(session, partner_code, n_devices)
    if not events:
        raise ValidationFailedError(f"No open {partner_code} batch with remaining capacity")
    envelope = partner_formats.nds_envelope(
        f"wh_{uuid.uuid4().hex[:16]}", "production.event", [partner_formats.nds_event(e) for e in events], utcnow()
    )
    return json.dumps(envelope).encode(), len(events)
