"""Ad-hoc SQL guard: only single read-only statements reach the (read-only) database role."""

import pytest

from forgeops.common.errors import QueryRejectedError
from forgeops.sqllab.guard import validate_adhoc_sql

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "select serial_number from devices limit 5;",
        "WITH x AS (SELECT 1 AS n) SELECT n FROM x",
        "VALUES (1), (2)",
        "TABLE regions",
        "SELECT 'please delete from devices' AS harmless_literal",
        'SELECT 1 AS "update"',
        "SELECT 1 -- DROP TABLE devices\n",
        "/* DELETE FROM x */ SELECT 2",
        "SELECT offset_minutes FROM facilities",
    ],
)
def test_read_only_statements_are_accepted(sql):
    cleaned, is_explain = validate_adhoc_sql(sql)
    assert not is_explain
    assert not cleaned.endswith(";")


def test_explain_is_accepted_and_flagged():
    _, is_explain = validate_adhoc_sql("EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM devices")
    assert is_explain


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("", "empty"),
        ("DELETE FROM devices", "Only SELECT"),
        ("UPDATE devices SET status = 'X'", "Only SELECT"),
        ("SELECT 1; DROP TABLE devices", "single SQL statement"),
        ("WITH d AS (DELETE FROM devices RETURNING *) SELECT * FROM d", "DELETE"),
        ("SELECT pg_sleep(10)", "pg_sleep"),
        ("SELECT pg_read_file('postgresql.conf')", "pg_read_file"),
        ("SELECT * FROM devices FOR UPDATE", "UPDATE"),
        ("SELECT * FROM devices FOR SHARE", "Row-locking"),
        ("SELECT * FROM devices FOR NO KEY UPDATE", "UPDATE"),
        ("SELECT set_config('statement_timeout', '0', false)", "set_config"),
        ("SET statement_timeout = 0", "Only SELECT"),
        ("EXPLAIN ANALYZE DELETE FROM devices", "EXPLAIN is only allowed"),
        ("COPY devices TO 'C:/temp/x.csv'", "Only SELECT"),
        ("SELECT * FROM dblink('host=x', 'select 1') AS t(a int)", "dblink"),
    ],
)
def test_unsafe_statements_are_rejected(sql, reason):
    with pytest.raises(QueryRejectedError) as excinfo:
        validate_adhoc_sql(sql)
    assert reason.lower() in excinfo.value.message.lower()


def test_oversized_sql_is_rejected():
    with pytest.raises(QueryRejectedError):
        validate_adhoc_sql("SELECT " + "1," * 15_000 + "1")
