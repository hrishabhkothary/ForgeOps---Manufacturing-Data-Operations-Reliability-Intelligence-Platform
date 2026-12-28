"""Operational helpers behind the CLI: simulated live partner traffic and installation verification.

Both are used by the PowerShell scripts (``start.ps1`` / ``verify.ps1``) and are available directly as
``python -m forgeops.cli traffic`` and ``python -m forgeops.cli verify``.
"""

from __future__ import annotations

import contextlib
import importlib
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from importlib import metadata
from typing import Any

import httpx

from forgeops.common.masking import mask_text
from forgeops.config import PROJECT_ROOT, get_settings

# --------------------------------------------------------------------------- simulated partner traffic


def simulate_partner_traffic(
    *, kag_pages: int = 2, stream_devices: int = 3, webhook_devices: int = 2
) -> dict[str, Any]:
    """Run one round of *live* partner traffic through the real connectors.

    - Kestrel (KAG): polls the simulated partner REST API (retries/backoff, cursor, dead-lettering).
    - Sundara (SPA): publishes stream messages to the queue and processes them.
    - Nordhavn (NDS): sends a correctly signed webhook through signature verification.

    New devices are only created inside open batches that still have capacity, so repeated runs are bounded.
    Without traffic, integration health correctly decays to STALE - that is the monitor doing its job.
    """
    from forgeops.audit.service import record_audit_now
    from forgeops.common.errors import ForgeOpsError
    from forgeops.db.enums import AuditOutcome
    from forgeops.db.session import app_session
    from forgeops.partnersync import connectors
    from forgeops.partnersync.credentials import sign_webhook
    from forgeops.security.rbac import SYSTEM_PRINCIPAL

    results: dict[str, Any] = {}

    def step(partner: str, action: Callable[[Any], Any]) -> None:
        with app_session() as session:
            try:
                results[partner] = action(session)
                session.commit()
            except ForgeOpsError as exc:
                session.rollback()
                results[partner] = {"skipped": exc.message}

    step("KAG", lambda s: connectors.pull_rest_events(s, SYSTEM_PRINCIPAL, "KAG", max_pages=kag_pages).as_dict())
    step("SPA", lambda s: connectors.simulate_stream(s, SYSTEM_PRINCIPAL, "SPA", n_devices=stream_devices))

    def webhook(s: Any) -> dict[str, Any]:
        body, _ = connectors.build_test_webhook(s, "NDS", webhook_devices)
        return connectors.handle_webhook(s, "NDS", body, sign_webhook("NDS", body)).as_dict()

    step("NDS", webhook)
    record_audit_now(
        actor=SYSTEM_PRINCIPAL,
        action="partnersync.simulator.traffic",
        outcome=AuditOutcome.SUCCESS,
        details={k: sorted(v.keys()) if isinstance(v, dict) else str(v) for k, v in results.items()},
    )
    return results


# --------------------------------------------------------------------------- verification


@dataclass
class Check:
    area: str
    name: str
    status: str  # OK | WARN | FAIL | SKIP
    detail: str = ""


REQUIRED_MODULES = [
    "forgeops.api.app",
    "forgeops.core.incidents",
    "forgeops.core.rca",
    "forgeops.core.dashboard",
    "forgeops.core.manufacturing",
    "forgeops.partnersync.pipeline",
    "forgeops.partnersync.connectors",
    "forgeops.partnersync.reconciliation",
    "forgeops.partnersync.scheduler",
    "forgeops.quality.engine",
    "forgeops.sqllab.executor",
    "forgeops.knowledge.service",
    "forgeops.resolveiq.agent",
    "forgeops.resolveiq.offline_engine",
    "forgeops.resolveiq.providers.anthropic_provider",
    "forgeops.resolveiq.mcp_server",
    "forgeops.seed.loader",
    "forgeops.ui.components",
    "forgeops.ui.views.overview",
    "forgeops.ui.views.resolveiq",
]

# (method, path, expected status, role) - the essential journeys behind each page of the UI.
ESSENTIAL_ENDPOINTS = [
    ("GET", "/api/v1/auth/me", 200, "analyst"),
    ("GET", "/api/v1/dashboard/overview", 200, "analyst"),
    ("GET", "/api/v1/manufacturing/partners", 200, "analyst"),
    ("GET", "/api/v1/incidents?limit=5", 200, "analyst"),
    ("GET", "/api/v1/data-quality/findings?limit=5", 200, "analyst"),
    ("GET", "/api/v1/partnersync/integrations", 200, "analyst"),
    ("GET", "/api/v1/reconciliation/runs?limit=5", 200, "analyst"),
    ("GET", "/api/v1/sqllab/queries", 200, "analyst"),
    ("GET", "/api/v1/resolveiq/status", 200, "analyst"),
    ("GET", "/api/v1/kb/articles?q=schema", 200, "analyst"),
    ("POST", "/api/v1/sqllab/adhoc", 403, "ops.viewer"),
    ("GET", "/api/v1/audit/logs?limit=5", 403, "analyst"),
]


def _safe(exc: BaseException) -> str:
    return mask_text(f"{type(exc).__name__}: {exc}")[:300]


def _check(checks: list[Check], area: str, name: str, func: Callable[[], tuple[str, str]]) -> None:
    try:
        status, detail = func()
    except Exception as exc:  # verification reports problems, it never crashes
        status, detail = "FAIL", _safe(exc)
    checks.append(Check(area, name, status, detail))


def _pinned_requirements() -> dict[str, str]:
    path = PROJECT_ROOT / "requirements.txt"
    pins: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "==" in line:
                name, version = line.split("==", 1)
                pins[name.strip()] = version.strip()
    return pins


def check_environment(checks: list[Check]) -> None:
    def python_version() -> tuple[str, str]:
        v = sys.version_info
        ok = (v.major, v.minor) == (3, 12)
        return ("OK" if ok else "FAIL"), f"Python {platform_version()} at {sys.executable}" + (
            "" if ok else " - ForgeOps requires Python 3.12"
        )

    def venv() -> tuple[str, str]:
        in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
        return ("OK" if in_venv else "WARN"), sys.prefix if in_venv else "not running inside a virtual environment"

    def dependencies() -> tuple[str, str]:
        pins = _pinned_requirements()
        if not pins:
            return "WARN", "requirements.txt not found - cannot compare pinned versions"
        missing, different = [], []
        for name, version in pins.items():
            try:
                installed = metadata.version(name)
            except metadata.PackageNotFoundError:
                missing.append(name)
                continue
            if installed != version:
                different.append(f"{name} {installed} (pinned {version})")
        if missing:
            return "FAIL", "missing: " + ", ".join(missing[:10])
        if different:
            return "WARN", f"{len(pins)} pinned packages; version differences: " + ", ".join(different[:5])
        return "OK", f"all {len(pins)} pinned packages installed at the pinned versions"

    def modules() -> tuple[str, str]:
        # UI modules use st.cache_data; outside a Streamlit server that only logs a harmless warning.
        import streamlit.logger

        streamlit.logger.set_log_level("error")
        failed = []
        for name in REQUIRED_MODULES:
            try:
                importlib.import_module(name)
            except Exception as exc:  # report every failing module
                failed.append(f"{name} ({type(exc).__name__})")
        return (
            ("FAIL", "cannot import: " + ", ".join(failed))
            if failed
            else (
                "OK",
                f"{len(REQUIRED_MODULES)} application modules import cleanly",
            )
        )

    _check(checks, "Python", "Interpreter version", python_version)
    _check(checks, "Python", "Virtual environment", venv)
    _check(checks, "Python", "Pinned dependencies", dependencies)

    def sql_catalog() -> tuple[str, str]:
        from forgeops.sqllab.catalog import CATALOG, load_sql

        for q in CATALOG:
            load_sql(q.id)
        return "OK", f"{len(CATALOG)} catalog investigations with SQL files"

    _check(checks, "Application", "Required modules", modules)
    _check(checks, "Application", "SQL investigation catalog", sql_catalog)


def platform_version() -> str:
    return ".".join(str(p) for p in sys.version_info[:3])


def check_configuration_and_database(checks: list[Check]) -> None:
    settings = get_settings()

    def env_file() -> tuple[str, str]:
        path = PROJECT_ROOT / ".env"
        return ("OK", str(path)) if path.exists() else ("FAIL", ".env missing - run: python -m forgeops.cli init-env")

    def configuration() -> tuple[str, str]:
        problems = settings.configuration_problems()
        if problems:
            return "FAIL", "; ".join(problems)
        mode = "live provider configured" if settings.llm_provider == "anthropic" else "offline engine"
        return "OK", f"environment={settings.env}, database={settings.db_name}, ResolveIQ={mode}"

    def connectivity() -> tuple[str, str]:
        from forgeops.db.session import check_database_roles

        results = check_database_roles()
        bad = [role for role, r in results.items() if not r.get("ok")]
        if bad:
            return "FAIL", "cannot connect as: " + ", ".join(bad) + " - see docs/12 troubleshooting"
        version = next(iter(results.values())).get("server_version", "")
        return "OK", f"owner/app/read-only roles connect ({version})".replace(" ()", "")

    def migrations() -> tuple[str, str]:
        from forgeops.db.migrate import migration_status

        alembic_logger = logging.getLogger("alembic")
        previous = alembic_logger.level
        alembic_logger.setLevel(logging.WARNING)  # status checks need no migration chatter
        try:
            status = migration_status()
        finally:
            alembic_logger.setLevel(previous)
        head = ", ".join(status["head"])
        if status["up_to_date"]:
            return "OK", f"schema at head revision {head}"
        current = ", ".join(status["current"]) or "empty database"
        return "FAIL", f"current {current} != head {head} - run: python -m forgeops.cli migrate"

    def demo_data() -> tuple[str, str]:
        from sqlalchemy import text

        from forgeops.db.session import readonly_session

        with readonly_session() as s:
            seeded = s.execute(text("SELECT profile, anchor_date, seed FROM seed_metadata LIMIT 1")).first()
            articles = s.execute(text("SELECT count(*) FROM kb_articles")).scalar_one()
            events = s.execute(text("SELECT count(*) FROM production_events")).scalar_one()
        if not seeded:
            return "WARN", "no demo data yet - run: .\\scripts\\seed_demo_data.ps1"
        return "OK", (
            f"profile={seeded.profile}, anchor date={seeded.anchor_date}, seed={seeded.seed}, "
            f"{events:,} production events, {articles} knowledge-base articles"
        )

    _check(checks, "Configuration", ".env file", env_file)
    _check(checks, "Configuration", "Settings validation", configuration)
    _check(checks, "Database", "Connectivity (3 roles)", connectivity)
    _check(checks, "Database", "Migration status", migrations)
    _check(checks, "Database", "Demo data and knowledge base", demo_data)


def check_running_services(checks: list[Check], *, include_ui: bool = True) -> None:
    settings = get_settings()
    base = settings.api_base_url.rstrip("/")

    with httpx.Client(base_url=base, timeout=15.0, headers={"X-ForgeOps-Client": "verify"}) as client:

        def health() -> tuple[str, str]:
            r = client.get("/api/v1/health")
            return (
                ("OK", f"{base} version {r.json().get('version')}")
                if r.status_code == 200
                else (
                    "FAIL",
                    f"HTTP {r.status_code}",
                )
            )

        try:
            client.get("/api/v1/health")
        except httpx.HTTPError:
            checks.append(
                Check("Backend", "API health", "FAIL", f"API not reachable at {base} - start it: .\\scripts\\start.ps1")
            )
            return

        def ready() -> tuple[str, str]:
            body = client.get("/api/v1/health/ready").json()
            status = "OK" if body.get("status") == "ready" else "FAIL"
            return status, ", ".join(f"{k}={v}" for k, v in body.get("checks", {}).items())

        _check(checks, "Backend", "API health", health)
        _check(checks, "Backend", "API readiness", ready)

        tokens: dict[str, str] = {}
        password = settings.demo_user_password.get_secret_value()

        def token_for(username: str) -> str:
            if username not in tokens:
                r = client.post("/api/v1/auth/login", data={"username": username, "password": password})
                if r.status_code != 200:
                    raise RuntimeError(f"login as {username} failed with HTTP {r.status_code}")
                tokens[username] = r.json()["access_token"]
            return tokens[username]

        def endpoints() -> tuple[str, str]:
            failures = []
            for method, path, expected, role in ESSENTIAL_ENDPOINTS:
                headers = {"Authorization": f"Bearer {token_for(role)}"}
                body = {"sql": "SELECT 1"} if method == "POST" else None
                r = client.request(method, path, headers=headers, json=body)
                if r.status_code != expected:
                    failures.append(f"{method} {path} as {role}: {r.status_code} (expected {expected})")
            if failures:
                return "FAIL", "; ".join(failures)
            return "OK", f"{len(ESSENTIAL_ENDPOINTS)} endpoint checks incl. role restrictions"

        _check(checks, "Backend", "Essential API endpoints", endpoints)
        for token in tokens.values():
            with contextlib.suppress(httpx.HTTPError):  # best effort: tokens expire anyway
                client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})

    if include_ui:

        def ui_health() -> tuple[str, str]:
            url = f"http://127.0.0.1:{settings.ui_port}/_stcore/health"
            try:
                r = httpx.get(url, timeout=10.0)
            except httpx.HTTPError:
                return "FAIL", f"Streamlit not reachable on port {settings.ui_port} - start it: .\\scripts\\start.ps1"
            return (
                ("OK", f"http://127.0.0.1:{settings.ui_port}")
                if r.status_code == 200
                else (
                    "FAIL",
                    f"HTTP {r.status_code}",
                )
            )

        _check(checks, "Frontend", "Streamlit health", ui_health)


def check_mcp_server(checks: list[Check]) -> None:
    """Start the MCP server as a stdio subprocess (exactly as Claude Code does) and call a tool."""
    import anyio
    from mcp import Client, StdioServerParameters

    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "forgeops.resolveiq.mcp_server"], env=env, cwd=str(PROJECT_ROOT)
    )

    async def probe() -> tuple[str, str]:
        async with Client(params) as client:
            tools = await client.list_tools()
            names = sorted(t.name for t in tools.tools)
            result = await client.call_tool("list_sql_diagnostics", {})
            if result.is_error:
                return "FAIL", "list_sql_diagnostics returned an error"
            return "OK", f"{len(names)} tools over stdio; list_sql_diagnostics answered"

    _check(checks, "ResolveIQ", "MCP server (stdio)", lambda: anyio.run(probe))


def run_verification(*, services: bool = True, ui: bool = True, mcp: bool = True) -> list[Check]:
    checks: list[Check] = []
    check_environment(checks)
    check_configuration_and_database(checks)
    if services:
        check_running_services(checks, include_ui=ui)
    if mcp:
        check_mcp_server(checks)
    return checks


def checks_as_dicts(checks: list[Check]) -> list[dict[str, Any]]:
    return [asdict(c) for c in checks]
