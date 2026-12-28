"""Knowledge base, SQL Lab execution history, ResolveIQ investigations, seed metadata."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from forgeops.db.base import Base, enum_column
from forgeops.db.enums import (
    ExecutionSource,
    InvestigationMode,
    InvestigationStatus,
    QueryRunStatus,
    ToolCallStatus,
)


class KnowledgeArticle(Base):
    """Knowledge-base runbook or SOP loaded from knowledge_base/*.md; ``search_vector`` powers full-text search."""

    __tablename__ = "kb_articles"
    __table_args__ = (Index("ix_kb_articles_search", "search_vector", postgresql_using="gin"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(60))
    tags: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    summary: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    source_path: Mapped[str] = mapped_column(String(255))
    content_sha256: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
            "setweight(to_tsvector('english', coalesce(summary, '')), 'B') || "
            "setweight(to_tsvector('english', coalesce(content, '')), 'C')",
            persisted=True,
        ),
    )


class SqlQueryRun(Base):
    """Execution log of every SQL Investigation Lab query - catalog or ad-hoc, including rejected attempts."""

    __tablename__ = "sql_query_runs"
    __table_args__ = (Index("ix_sql_query_runs_executed_at", "executed_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_uid: Mapped[str] = mapped_column(String(24), unique=True)
    query_id: Mapped[str | None] = mapped_column(String(10), index=True)
    is_adhoc: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    is_explain: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    sql_text: Mapped[str] = mapped_column(Text)
    parameters: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    row_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    duration_ms: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    status: Mapped[QueryRunStatus] = mapped_column(enum_column(QueryRunStatus, "query_run_status"))
    error_message: Mapped[str | None] = mapped_column(Text)
    executed_by: Mapped[str] = mapped_column(String(64))
    source: Mapped[ExecutionSource] = mapped_column(enum_column(ExecutionSource, "query_run_source"))
    executed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("support_tickets.id", ondelete="SET NULL"))
    result_preview: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class Investigation(Base):
    """One ResolveIQ investigation: question, engine used (offline, live or fallback), report and warnings."""

    __tablename__ = "resolveiq_investigations"
    __table_args__ = (Index("ix_resolveiq_investigations_started", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    investigation_uid: Mapped[str] = mapped_column(String(24), unique=True)
    question: Mapped[str] = mapped_column(Text)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("support_tickets.id", ondelete="SET NULL"), index=True)
    mode: Mapped[InvestigationMode] = mapped_column(enum_column(InvestigationMode, "investigation_mode"))
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[InvestigationStatus] = mapped_column(enum_column(InvestigationStatus, "investigation_status"))
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    requested_by: Mapped[str] = mapped_column(String(64))
    report: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    error_message: Mapped[str | None] = mapped_column(Text)
    usage: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class InvestigationToolCall(Base):
    """Every tool call made during an investigation: arguments, summarised output, evidence reference."""

    __tablename__ = "resolveiq_tool_calls"
    __table_args__ = (UniqueConstraint("investigation_id", "sequence"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    investigation_id: Mapped[int] = mapped_column(ForeignKey("resolveiq_investigations.id", ondelete="CASCADE"))
    sequence: Mapped[int] = mapped_column(SmallInteger)
    tool_name: Mapped[str] = mapped_column(String(60))
    arguments: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    status: Mapped[ToolCallStatus] = mapped_column(enum_column(ToolCallStatus, "tool_call_status"))
    evidence_ref: Mapped[str] = mapped_column(String(10))
    result_summary: Mapped[str] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    duration_ms: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SeedMetadata(Base):
    """Marks the database as seeded (profile, seed, anchor date, counts) so demo data is never loaded twice."""

    __tablename__ = "seed_metadata"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile: Mapped[str] = mapped_column(String(20))
    seed: Mapped[int] = mapped_column(Integer)
    anchor_date: Mapped[date] = mapped_column(Date)
    generated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    generator_version: Mapped[str] = mapped_column(String(20))
    counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
