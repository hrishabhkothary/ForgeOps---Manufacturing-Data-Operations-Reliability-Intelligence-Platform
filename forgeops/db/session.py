"""Engines and sessions for the three least-privilege database roles.

* ``app``      - runtime role used by the API (DML only).
* ``readonly`` - SQL Investigation Lab, ResolveIQ tools and the MCP server. Every
  connection is forced into read-only transactions with a statement timeout, in
  addition to the role-level settings applied by ``create_database.sql``.
* ``owner``    - schema owner, used only for migrations and seeding.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Literal

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from forgeops.config import get_settings

EngineKind = Literal["app", "readonly", "owner"]

_lock = threading.Lock()
_engines: dict[tuple[EngineKind, str], Engine] = {}
_factories: dict[tuple[EngineKind, str], sessionmaker[Session]] = {}


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, set | frozenset | tuple):
        return list(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def json_dumps(value: Any) -> str:
    """JSON serializer used for every JSONB column (handles Decimal, dates and enums)."""
    return json.dumps(value, default=_json_default)


def _build_engine(kind: EngineKind, database: str) -> Engine:
    settings = get_settings()
    if kind == "app":
        url = settings.app_database_url(database)
        options = f"-c statement_timeout=60000 -c TimeZone=UTC"
    elif kind == "readonly":
        url = settings.readonly_database_url(database)
        options = (
            f"-c default_transaction_read_only=on -c statement_timeout={settings.sql_statement_timeout_ms} "
            "-c TimeZone=UTC"
        )
    else:
        url = settings.owner_database_url(database)
        options = "-c TimeZone=UTC"
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_recycle=1800,
        json_serializer=json_dumps,
        connect_args={"application_name": f"forgeops-{kind}", "options": options, "connect_timeout": 10},
    )


def get_engine(kind: EngineKind = "app", database: str | None = None) -> Engine:
    database = database or get_settings().db_name
    key = (kind, database)
    with _lock:
        if key not in _engines:
            _engines[key] = _build_engine(kind, database)
            _factories[key] = sessionmaker(bind=_engines[key], expire_on_commit=False, autoflush=False)
        return _engines[key]


def _factory(kind: EngineKind, database: str | None = None) -> sessionmaker[Session]:
    database = database or get_settings().db_name
    get_engine(kind, database)
    return _factories[(kind, database)]


@contextmanager
def _session(kind: EngineKind, database: str | None = None) -> Iterator[Session]:
    session = _factory(kind, database)()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def app_session(database: str | None = None):
    """Context manager for the runtime role. Callers commit explicitly."""
    return _session("app", database)


def readonly_session(database: str | None = None):
    """Context manager for the read-only diagnostics role."""
    return _session("readonly", database)


def owner_session(database: str | None = None):
    """Context manager for the schema-owner role (migrations, seeding, KB loading)."""
    return _session("owner", database)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one app-role session per request."""
    with app_session() as session:
        yield session


def get_readonly_db() -> Iterator[Session]:
    """FastAPI dependency: one read-only session per request."""
    with readonly_session() as session:
        yield session


def dispose_engines() -> None:
    with _lock:
        for engine in _engines.values():
            engine.dispose()
        _engines.clear()
        _factories.clear()


def check_database_roles(database: str | None = None) -> dict[str, dict[str, object]]:
    """Connect with each role and report server version / read-only status."""
    results: dict[str, dict[str, object]] = {}
    for kind in ("owner", "app", "readonly"):
        try:
            with get_engine(kind, database).connect() as conn:  # type: ignore[arg-type]
                version = conn.execute(text("SHOW server_version")).scalar_one()
                read_only = conn.execute(text("SHOW transaction_read_only")).scalar_one()
                user = conn.execute(text("SELECT current_user")).scalar_one()
            results[kind] = {"ok": True, "user": user, "server_version": version, "read_only": read_only}
        except Exception as exc:  # report, never raise: used by health checks and verify scripts
            results[kind] = {"ok": False, "error": type(exc).__name__ + ": " + str(exc).splitlines()[0][:200]}
    return results
