"""Alembic environment: connects as the schema-owner role built from FORGEOPS_* settings."""

from __future__ import annotations

import logging

from alembic import context
from sqlalchemy import create_engine, pool

from forgeops.config import get_settings
from forgeops.db.models import Base
from forgeops.db.privileges import apply_role_privileges

config = context.config
settings = get_settings()

if not logging.getLogger().handlers:
    from forgeops.logging_config import configure_logging

    configure_logging()

database = config.attributes.get("database") or context.get_x_argument(as_dictionary=True).get("database")
url = settings.owner_database_url(database)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool, connect_args={"application_name": "forgeops-migrate"})
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
            apply_role_privileges(connection, settings)
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
