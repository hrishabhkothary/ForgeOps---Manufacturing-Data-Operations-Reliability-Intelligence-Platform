"""Schema/migration consistency, least-privilege roles, audit immutability and seed idempotency."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from forgeops.db.session import get_engine

pytestmark = pytest.mark.integration


def test_migrations_are_at_head(seeded_database):
    from forgeops.db.migrate import migration_status

    status = migration_status()
    assert status["up_to_date"], status


def test_models_and_migrations_describe_the_same_schema(seeded_database):
    """Alembic autogenerate finds nothing to change: the migration matches the SQLAlchemy models."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import forgeops.db.models  # noqa: F401
    from forgeops.db.base import Base

    with get_engine("owner").connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": True})
        differences = compare_metadata(context, Base.metadata)
    assert differences == [], differences


def _fails(kind: str, sql: str) -> str:
    """Run ``sql`` as the given role and return the PostgreSQL error message (the statement must fail)."""
    with get_engine(kind).connect() as conn:
        try:
            conn.execute(text(sql))
        except DBAPIError as exc:
            conn.rollback()
            return str(exc.orig)
        conn.rollback()
    raise AssertionError(f"{kind} was allowed to run: {sql}")


def test_read_only_role_cannot_write(seeded_database):
    message = _fails("readonly", "UPDATE regions SET name = name")
    assert "read-only transaction" in message or "permission denied" in message


def test_read_only_role_cannot_read_credentials(seeded_database):
    assert "permission denied" in _fails("readonly", "SELECT password_hash FROM users")
    assert "permission denied" in _fails("readonly", "SELECT email FROM users")
    with get_engine("readonly").connect() as conn:
        assert conn.execute(text("SELECT count(username) FROM users")).scalar_one() > 0


def test_app_role_cannot_change_the_schema(seeded_database):
    assert "permission denied" in _fails("app", "CREATE TABLE should_not_exist (id int)")


@pytest.mark.parametrize("kind", ["app", "owner"])
def test_audit_trail_is_append_only_for_every_role(seeded_database, kind):
    message = _fails(kind, "UPDATE audit_logs SET action = 'tampered' WHERE id = (SELECT min(id) FROM audit_logs)")
    assert "append-only" in message or "permission denied" in message
    message = _fails(kind, "DELETE FROM audit_logs WHERE id = (SELECT min(id) FROM audit_logs)")
    assert "append-only" in message or "permission denied" in message


def test_owner_cannot_truncate_the_audit_trail(seeded_database):
    assert "append-only" in _fails("owner", "TRUNCATE audit_logs")


def test_seeding_twice_adds_nothing(seeded_database):
    from forgeops.seed.loader import seed_database

    with get_engine("owner").connect() as conn:
        before = conn.execute(text("SELECT count(*) FROM production_events")).scalar_one()
    result = seed_database(profile="small")
    assert result["status"] == "skipped"
    with get_engine("owner").connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM production_events")).scalar_one() == before


def test_seeded_volumes_and_business_numbers(seeded_database):
    totals = seeded_database["totals"]
    assert totals["production_events"] > 1_000  # small profile (the default profile has ~40k)
    assert totals["support_tickets"] >= 15
    assert totals["dq_findings"] >= 10
    with get_engine("readonly").connect() as conn:
        numbers = conn.execute(text("SELECT ticket_number FROM support_tickets")).scalars().all()
    assert all(n.startswith("FOPS-") and int(n[-6:]) >= 1000 for n in numbers)
    assert len(set(numbers)) == len(numbers)


def test_serial_numbers_are_globally_unique(seeded_database):
    with get_engine("readonly").connect() as conn:
        dupes = conn.execute(text("SELECT serial_number FROM devices GROUP BY serial_number HAVING count(*) > 1")).all()
    assert dupes == []
