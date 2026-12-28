"""Least-privilege grants, applied by the schema owner after every migration.

Model:
    owner     owns all objects (DDL); used only by migrations / seeding.
    app       DML on business tables; audit_logs is INSERT/SELECT only (append-only);
              alembic_version is read-only.
    readonly  SELECT only, and no access to credential columns (password hashes,
              token denylist, e-mail addresses). The role is also forced into
              read-only transactions server-side (see scripts/sql/create_database.sql).
"""

from __future__ import annotations

import logging
import re

from sqlalchemy import Connection, text

from forgeops.config import Settings

log = logging.getLogger(__name__)
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

READONLY_USER_COLUMNS = (
    "id",
    "username",
    "full_name",
    "role",
    "partner_id",
    "is_active",
    "is_service_account",
    "last_login_at",
    "created_at",
    "updated_at",
)


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"Unsafe PostgreSQL role name: {name!r}")
    return name


def privilege_statements(app: str, readonly: str) -> list[str]:
    app, readonly = _ident(app), _ident(readonly)
    cols = ", ".join(READONLY_USER_COLUMNS)
    return [
        f"GRANT USAGE ON SCHEMA public TO {app}, {readonly}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {readonly}",
        # Append-only audit trail (also enforced by trigger for every role).
        f"REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM {app}",
        # Only migrations may change the schema version.
        f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM {app}",
        # Credentials are never visible to diagnostics / AI tooling.
        f"REVOKE ALL ON users, revoked_tokens FROM {readonly}",
        f"GRANT SELECT ({cols}) ON users TO {readonly}",
        # Future tables created by the owner inherit the same model.
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {app}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {app}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {readonly}",
    ]


def apply_role_privileges(connection: Connection, settings: Settings) -> list[str]:
    """Apply grants if the app/readonly roles exist (single-role setups are skipped)."""
    roles = {
        r
        for (r,) in connection.execute(
            text("SELECT rolname FROM pg_roles WHERE rolname IN (:a, :r)"),
            {"a": settings.db_app_user, "r": settings.db_readonly_user},
        )
    }
    if {settings.db_app_user, settings.db_readonly_user} - roles:
        log.warning("Least-privilege roles not found (%s); skipping grants", sorted(roles))
        return []
    owner = connection.execute(text("SELECT current_user")).scalar_one()
    if owner in (settings.db_app_user, settings.db_readonly_user):
        log.warning("Migrations are running as %s instead of the owner role; skipping grants", owner)
        return []
    tables = {t for (t,) in connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))}
    applied: list[str] = []
    for stmt in privilege_statements(settings.db_app_user, settings.db_readonly_user):
        # Skip table-specific statements whose tables don't exist yet (e.g. after downgrade base).
        if " ON audit_logs " in stmt and "audit_logs" not in tables:
            continue
        if " ON alembic_version " in stmt and "alembic_version" not in tables:
            continue
        if " ON users" in stmt and "users" not in tables:
            continue
        connection.execute(text(stmt))
        applied.append(stmt)
    return applied
