"""Liveness / readiness probes and public system information."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import text

from forgeops import __version__
from forgeops.common.timeutils import utcnow
from forgeops.config import get_settings
from forgeops.db.session import get_engine

router = APIRouter(prefix="/api/v1/health", tags=["Health"])


@router.get("", summary="Liveness probe")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "forgeops-api", "version": __version__, "time": utcnow()}


@router.get("/ready", summary="Readiness: database connectivity and migration revision")
def ready() -> dict[str, Any]:
    checks: dict[str, Any] = {}
    status = "ready"
    try:
        with get_engine("app").connect() as conn:
            conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
            revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            checks["schema_revision"] = revision
            seeded = conn.execute(text("SELECT count(*) FROM seed_metadata")).scalar()
            checks["demo_data_loaded"] = bool(seeded)
    except Exception as exc:  # readiness must report, not raise
        status = "not_ready"
        checks["database"] = f"error: {type(exc).__name__}"
    settings = get_settings()
    checks["llm_provider"] = settings.llm_provider
    checks["configuration_problems"] = len(settings.configuration_problems())
    return {"status": status, "checks": checks, "version": __version__}
