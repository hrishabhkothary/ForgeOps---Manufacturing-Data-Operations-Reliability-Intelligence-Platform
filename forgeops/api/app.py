"""FastAPI application factory.

Run:  uvicorn forgeops.api.app:app --host 127.0.0.1 --port 8000
Docs: http://127.0.0.1:8000/docs (Swagger UI) and /redoc
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from forgeops import __version__
from forgeops.api.errors import install_error_handlers
from forgeops.api.middleware import RequestContextMiddleware
from forgeops.api.routers import (
    admin,
    audit,
    auth,
    dashboard,
    health,
    incidents,
    kb,
    manufacturing,
    partnersync,
    quality,
    reconciliation,
    resolveiq,
    sqllab,
)
from forgeops.config import get_settings
from forgeops.db.session import dispose_engines, readonly_session
from forgeops.logging_config import configure_logging

log = logging.getLogger(__name__)

DESCRIPTION = """
**ForgeOps** - Enterprise Manufacturing Data Operations & Reliability Intelligence Platform.

Modules: **ForgeOps Core** (manufacturing data, dashboards, incidents, RCA), **PartnerSync** (partner integration,
ingestion, monitoring, reconciliation, recovery) and **ResolveIQ** (AI investigation copilot + MCP server).

Authenticate with `POST /api/v1/auth/login` (form fields `username`, `password`) or the **Authorize** button, then call
endpoints with `Authorization: Bearer <token>`. All data is synthetic; all organisations are fictional.
"""

TAGS = [
    {"name": "Authentication"},
    {"name": "Health"},
    {"name": "Dashboard"},
    {"name": "Manufacturing data"},
    {"name": "Incidents & RCA"},
    {"name": "Data quality"},
    {"name": "PartnerSync"},
    {"name": "Reconciliation"},
    {"name": "SQL Investigation Lab"},
    {"name": "ResolveIQ AI copilot"},
    {"name": "Knowledge base"},
    {"name": "Audit"},
    {"name": "Administration"},
    {
        "name": "Partner API simulator",
        "description": "Simulated Kestrel REST API used by the REST pull connector. "
        "Demonstration only - not a real partner system.",
    },
]


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = get_settings()
    for problem in settings.configuration_problems():
        log.warning("Configuration problem: %s", problem)
    scheduler = None
    if settings.scheduler_enabled:
        from forgeops.partnersync.scheduler import BackgroundScheduler

        scheduler = BackgroundScheduler(settings.scheduler_interval_seconds)
        scheduler.start()
        log.info("Background scheduler started (every %ss)", settings.scheduler_interval_seconds)
    log.info("ForgeOps API %s started (env=%s, llm=%s)", __version__, settings.env, settings.llm_provider)
    yield
    if scheduler:
        scheduler.stop()
    dispose_engines()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="ForgeOps API",
        version=__version__,
        description=DESCRIPTION,
        openapi_tags=TAGS,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Request-ID",
            "X-ForgeOps-Client",
            "X-Partner-Api-Key",
            "X-ForgeOps-Signature",
        ],
    )
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    for module in (
        health,
        auth,
        dashboard,
        manufacturing,
        incidents,
        quality,
        partnersync,
        reconciliation,
        sqllab,
        resolveiq,
        kb,
        audit,
        admin,
    ):
        app.include_router(module.router)

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse(url="/docs")

    if settings.partner_simulator_enabled:
        from forgeops.partnersync.simulator import PartnerApiSimulator

        simulator = PartnerApiSimulator(readonly_session)

        @app.get(
            "/simulator/{partner}/v2/production-events",
            tags=["Partner API simulator"],
            summary="Simulated partner production-events API (Bearer = partner API key)",
        )
        def simulated_partner_api(partner: str, request: Request) -> JSONResponse:
            proxied = httpx.Request(
                "GET",
                f"simulator://{partner.lower()}/v2/production-events?{request.url.query}",
                headers=dict(request.headers),
            )
            try:
                response = simulator(proxied)
            except httpx.TimeoutException:
                return JSONResponse({"error": "simulated_timeout"}, status_code=504)
            return JSONResponse(
                response.json(),
                status_code=response.status_code,
                headers={k: v for k, v in response.headers.items() if k.lower() == "retry-after"},
            )

    return app


app = create_app()
