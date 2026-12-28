"""Programmatic Alembic helpers used by the CLI, setup scripts and tests."""

from __future__ import annotations

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from forgeops.config import PROJECT_ROOT
from forgeops.db.session import dispose_engines, get_engine


def alembic_config(database: str | None = None) -> Config:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "forgeops" / "db" / "migrations"))
    if database:
        cfg.attributes["database"] = database
    return cfg


def upgrade(revision: str = "head", database: str | None = None) -> None:
    command.upgrade(alembic_config(database), revision)


def migration_status(database: str | None = None) -> dict[str, object]:
    script = ScriptDirectory.from_config(alembic_config(database))
    heads = list(script.get_heads())
    with get_engine("owner", database).connect() as conn:
        current = MigrationContext.configure(conn).get_current_heads()
    return {"current": list(current), "head": heads, "up_to_date": sorted(current) == sorted(heads)}


def reset_schema(database: str | None = None) -> None:
    """DESTRUCTIVE: downgrade to base (drops every ForgeOps table) and upgrade to head.

    Only reachable through the explicitly confirmed ``reset-db`` command,
    ``scripts/reset_database.ps1`` and the isolated test database fixtures.
    """
    dispose_engines()
    cfg = alembic_config(database)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
