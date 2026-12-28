"""Business identifiers generated from database sequences (concurrency-safe)."""

from __future__ import annotations

from sqlalchemy import Sequence
from sqlalchemy.orm import Session

from forgeops.db.enums import TICKET_TYPE_PREFIX, TicketType
from forgeops.db.models import DLQ_NUMBER_SEQ, FINDING_NUMBER_SEQ, RUN_NUMBER_SEQ, TICKET_NUMBER_SEQ


def _next(session: Session, seq: Sequence) -> int:
    return int(session.execute(seq.next_value()).scalar_one())


def next_ticket_number(session: Session, ticket_type: TicketType) -> str:
    return f"FOPS-{TICKET_TYPE_PREFIX[ticket_type]}-{_next(session, TICKET_NUMBER_SEQ):06d}"


def next_finding_number(session: Session) -> str:
    return f"DQF-{_next(session, FINDING_NUMBER_SEQ):06d}"


def next_dlq_number(session: Session) -> str:
    return f"DLQ-{_next(session, DLQ_NUMBER_SEQ):06d}"


def next_run_number(session: Session, prefix: str) -> str:
    """Shared sequence for runs: REC- (reconciliation), DQR- (data quality), ING- (ingestion),
    SQLR- (SQL executions) and RIQ- (ResolveIQ investigations)."""
    return f"{prefix}-{_next(session, RUN_NUMBER_SEQ):06d}"
