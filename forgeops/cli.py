"""ForgeOps command-line interface.

Usage:  python -m forgeops.cli <command> [options]
Run ``python -m forgeops.cli --help`` for the list of commands.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable

Handler = Callable[[argparse.Namespace], int]
_COMMANDS: dict[str, tuple[Handler, Callable[[argparse.ArgumentParser], None] | None, str]] = {}


def command(name: str, help_text: str, configure: Callable[[argparse.ArgumentParser], None] | None = None):
    def decorator(func: Handler) -> Handler:
        _COMMANDS[name] = (func, configure, help_text)
        return func

    return decorator


def _print(obj: object) -> None:
    print(json.dumps(obj, indent=2, default=str))


# --------------------------------------------------------------------------- config
@command("init-env", "Create .env from .env.example (or fill missing values) with random secrets")
def cmd_init_env(_: argparse.Namespace) -> int:
    from forgeops.envfile import init_env

    result = init_env()
    if result.created:
        print(f"Created {result.path} with generated secrets for: {', '.join(result.generated_keys)}")
    elif result.generated_keys or result.added_keys:
        print(
            f"Updated {result.path}. Generated: {result.generated_keys or '-'}; added keys: {result.added_keys or '-'}"
        )
    else:
        print(f"{result.path} already complete - nothing changed.")
    return 0


@command("check-config", "Validate configuration and print a masked summary")
def cmd_check_config(_: argparse.Namespace) -> int:
    from forgeops.config import get_settings

    settings = get_settings()
    _print(settings.safe_summary())
    problems = settings.configuration_problems()
    for p in problems:
        print(f"PROBLEM: {p}", file=sys.stderr)
    return 1 if problems else 0


@command("db-check", "Check connectivity for the owner, app and read-only database roles")
def cmd_db_check(_: argparse.Namespace) -> int:
    from forgeops.db.session import check_database_roles

    results = check_database_roles()
    _print(results)
    return 0 if all(r["ok"] for r in results.values()) else 1


def _add_migrate_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--revision", default="head", help="Target revision (default: head)")


@command("migrate", "Apply Alembic migrations (as the owner role)", _add_migrate_args)
def cmd_migrate(args: argparse.Namespace) -> int:
    from forgeops.db.migrate import upgrade

    upgrade(args.revision)
    print(f"Database upgraded to {args.revision}.")
    return 0


@command("migration-status", "Show current and head Alembic revisions")
def cmd_migration_status(_: argparse.Namespace) -> int:
    from forgeops.db.migrate import migration_status

    status = migration_status()
    _print(status)
    return 0 if status["up_to_date"] else 1


def _add_seed_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--profile",
        choices=["small", "default", "large"],
        default="default",
        help="Data size: small (7 days, 1 line per facility), default (21 days, 2 lines), large (30 days, 3 lines)",
    )
    p.add_argument("--seed", type=int, default=None, help="Random seed (default: FORGEOPS_SEED)")
    p.add_argument("--anchor-date", default=None, help="YYYY-MM-DD 'today' for the dataset (default: today, UTC)")
    p.add_argument("--days", type=int, default=None, help="Days of history (overrides profile)")


@command("seed", "Load synthetic demo data + the 7 demonstration scenarios (skips if already seeded)", _add_seed_args)
def cmd_seed(args: argparse.Namespace) -> int:
    from forgeops.seed.loader import seed_database

    summary = seed_database(profile=args.profile, seed=args.seed, anchor_date=args.anchor_date, days=args.days)
    _print(summary)
    return 0


def _add_reset_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--confirm", default="", help="Must equal 'RESET <database name>' to proceed")


@command("reset-db", "DESTRUCTIVE: drop all ForgeOps tables and re-create the empty schema", _add_reset_args)
def cmd_reset_db(args: argparse.Namespace) -> int:
    from forgeops.config import get_settings
    from forgeops.db.migrate import reset_schema

    expected = f"RESET {get_settings().db_name}"
    if args.confirm != expected:
        print(f'Refusing to reset. Re-run with: --confirm "{expected}"', file=sys.stderr)
        return 2
    reset_schema()
    print("Schema dropped and re-created at head. Run 'seed' to load demo data again.")
    return 0


@command("kb-load", "Load/refresh knowledge-base runbooks from knowledge_base/*.md")
def cmd_kb_load(_: argparse.Namespace) -> int:
    from forgeops.db.session import owner_session
    from forgeops.knowledge.service import load_articles_from_disk

    with owner_session() as session:
        count = load_articles_from_disk(session)
        session.commit()
    print(f"Loaded {count} knowledge-base articles.")
    return 0


def _add_dq_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--rule", action="append", default=None, help="Rule code(s), e.g. DQ-001 (default: all enabled)")


@command("dq-run", "Run the data-quality rules and persist findings", _add_dq_args)
def cmd_dq_run(args: argparse.Namespace) -> int:
    from forgeops.db.session import app_session
    from forgeops.quality.engine import run_data_quality

    with app_session() as session:
        result = run_data_quality(session, rule_codes=args.rule, triggered_by="cli")
        session.commit()
    _print(result)
    return 0


def _add_scheduler_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--once", action="store_true", help="Process the drop folder once and exit")
    p.add_argument("--interval", type=int, default=None, help="Polling interval in seconds")


@command(
    "batch-ingest", "Scheduled batch ingestion: process partner files in the inbound drop folder", _add_scheduler_args
)
def cmd_batch_ingest(args: argparse.Namespace) -> int:
    from forgeops.partnersync.scheduler import run_scheduler

    run_scheduler(once=args.once, interval=args.interval)
    return 0


@command("mcp", "Start the ResolveIQ MCP server on stdio (for Claude Code and other MCP clients)")
def cmd_mcp(_: argparse.Namespace) -> int:
    from forgeops.resolveiq.mcp_server import main

    main()
    return 0


@command("mcp-config", "Print the Claude Code registration command and .mcp.json entry for this checkout")
def cmd_mcp_config(_: argparse.Namespace) -> int:
    from forgeops.config import PROJECT_ROOT

    python = sys.executable
    print("Register the ForgeOps ResolveIQ MCP server with Claude Code (run in a terminal, not inside Python):\n")
    print(f'  claude mcp add --transport stdio forgeops-resolveiq -- "{python}" -m forgeops.resolveiq.mcp_server\n')
    print("Add --scope user to make it available in every project. Check it with:  claude mcp list   or /mcp\n")
    print(f"Or put this in {PROJECT_ROOT / '.mcp.json'} (project scope; Claude Code asks you to approve it):\n")
    entry = {
        "mcpServers": {
            "forgeops-resolveiq": {
                "type": "stdio",
                "command": python.replace("\\", "/"),
                "args": ["-m", "forgeops.resolveiq.mcp_server"],
            }
        }
    }
    print(json.dumps(entry, indent=2))
    return 0


def _add_partner_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--partner", required=True, help="Partner code, e.g. NDS")


@command(
    "partner-credentials",
    "Show the derived webhook secret / API key for a partner (local admin use)",
    _add_partner_args,
)
def cmd_partner_credentials(args: argparse.Namespace) -> int:
    from forgeops.partnersync.credentials import partner_api_key, webhook_secret

    code = args.partner.upper()
    _print({"partner": code, "webhook_secret": webhook_secret(code), "api_key": partner_api_key(code)})
    return 0


@command("traffic", "Generate one round of simulated live partner traffic (REST pull, stream, signed webhook)")
def cmd_traffic(_: argparse.Namespace) -> int:
    from forgeops.ops import simulate_partner_traffic

    _print(simulate_partner_traffic())
    return 0


def _add_verify_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--no-services", action="store_true", help="Skip the API/Streamlit checks (app not running)")
    p.add_argument("--no-ui", action="store_true", help="Skip the Streamlit check")
    p.add_argument("--no-mcp", action="store_true", help="Skip starting the MCP server over stdio")
    p.add_argument("--json", action="store_true", help="Print the results as JSON")


@command("verify", "Verify the installation: Python, dependencies, config, database, API, UI and MCP", _add_verify_args)
def cmd_verify(args: argparse.Namespace) -> int:
    from forgeops.ops import checks_as_dicts, run_verification

    checks = run_verification(services=not args.no_services, ui=not args.no_ui, mcp=not args.no_mcp)
    if args.json:
        _print(checks_as_dicts(checks))
    else:
        area = None
        for c in checks:
            if c.area != area:
                area = c.area
                print(f"\n{area}")
            print(f"  [{c.status:<4}] {c.name}: {c.detail}")
    failed = sum(c.status == "FAIL" for c in checks)
    warned = sum(c.status == "WARN" for c in checks)
    print(f"\n{len(checks)} checks: {len(checks) - failed - warned} OK, {warned} warnings, {failed} failures")
    return 1 if failed else 0


def _add_serve_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--host", default=None, help="Bind address (default: FORGEOPS_API_HOST)")
    p.add_argument("--port", type=int, default=None, help="Port (default: FORGEOPS_API_PORT)")
    p.add_argument("--reload", action="store_true", help="Auto-reload on code changes (development)")


@command("serve-api", "Run the FastAPI backend in this terminal (Ctrl+C stops it)", _add_serve_args)
def cmd_serve_api(args: argparse.Namespace) -> int:
    import uvicorn

    from forgeops.config import get_settings

    settings = get_settings()
    uvicorn.run(
        "forgeops.api.app:app",
        host=args.host or settings.api_host,
        port=args.port or settings.api_port,
        reload=args.reload,
        access_log=False,  # the request middleware writes structured access logs with request ids
        log_config=None,  # keep the ForgeOps logging configuration (secrets masked)
    )
    return 0


def _add_ui_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--port", type=int, default=None, help="Port (default: FORGEOPS_UI_PORT)")


@command("serve-ui", "Run the Streamlit frontend in this terminal (Ctrl+C stops it)", _add_ui_args)
def cmd_serve_ui(args: argparse.Namespace) -> int:
    import os

    from streamlit.web import cli as streamlit_cli

    from forgeops.config import PROJECT_ROOT, get_settings

    os.chdir(PROJECT_ROOT)  # Streamlit reads .streamlit/config.toml from the working directory
    port = args.port or get_settings().ui_port
    sys.argv = ["streamlit", "run", str(PROJECT_ROOT / "forgeops" / "ui" / "app.py"), "--server.port", str(port)]
    return streamlit_cli.main()


def _add_docs_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "target",
        choices=[
            "sql-handbook",
            "database",
            "api",
            "postman",
            "cli",
            "config",
            "dependencies",
            "structure",
            "all",
            "pdf",
        ],
        help="all = every generated reference + the Postman collection; pdf = the complete documentation as one PDF",
    )


@command(
    "docs",
    "Regenerate the generated references and Postman collection, or build the complete documentation PDF",
    _add_docs_args,
)
def cmd_docs(args: argparse.Namespace) -> int:
    if args.target == "pdf":
        from forgeops.pdfbook import build_pdf

        path, pages = build_pdf()
        print(f"wrote {path} ({pages} pages)")
        return 0
    from forgeops.docsgen import generate

    for path in generate(args.target):
        print(f"wrote {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m forgeops.cli", description="ForgeOps command-line interface")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, (_, configure, help_text) in _COMMANDS.items():
        p = sub.add_parser(name, help=help_text, description=help_text)
        if configure:
            configure(p)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "init-env":  # init-env must work with a plain Python, before dependencies are installed
        from forgeops.logging_config import configure_logging

        configure_logging()
    handler = _COMMANDS[args.command][0]
    try:
        return handler(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
