"""Validation for ad-hoc SQL (first line of defence).

Ad-hoc SQL is additionally protected by the database itself: it runs as the read-only
role inside a READ ONLY transaction with a statement timeout, and that role cannot read
credential columns. The guard rejects anything that is not a single SELECT / WITH /
EXPLAIN statement, data-modifying keywords and dangerous server functions.
"""

from __future__ import annotations

import re

from forgeops.common.errors import QueryRejectedError

MAX_SQL_LENGTH = 20_000

FORBIDDEN_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "MERGE",
    "UPSERT",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
    "COPY",
    "CALL",
    "DO",
    "VACUUM",
    "CLUSTER",
    "REINDEX",
    "REFRESH",
    "LOCK",
    "LISTEN",
    "NOTIFY",
    "UNLISTEN",
    "PREPARE",
    "EXECUTE",
    "DEALLOCATE",
    "SET",
    "RESET",
    "DISCARD",
    "COMMENT",
    "SECURITY",
    "IMPORT",
    "CHECKPOINT",
    "LOAD",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
)
FORBIDDEN_FUNCTIONS = (
    "pg_sleep",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "lo_import",
    "lo_export",
    "dblink",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "set_config",
    "pg_reload_conf",
    "pg_rotate_logfile",
    "pg_advisory_lock",
    "pg_advisory_xact_lock",
    "pg_try_advisory_lock",
    "query_to_xml",
    "pg_logical_emit_message",
)
_KEYWORD_RE = re.compile(r"\b(" + "|".join(FORBIDDEN_KEYWORDS) + r")\b", re.IGNORECASE)
_FUNCTION_RE = re.compile(r"\b(" + "|".join(FORBIDDEN_FUNCTIONS) + r")\s*\(", re.IGNORECASE)
_LOCKING_RE = re.compile(r"\bFOR\s+(NO\s+KEY\s+)?(UPDATE|SHARE|KEY\s+SHARE)\b", re.IGNORECASE)


def strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", sql)


def _strip_literals(sql: str) -> str:
    """Blank out string literals and quoted identifiers so their contents are not scanned."""
    sql = re.sub(r"\$([A-Za-z_]*)\$.*?\$\1\$", "''", sql, flags=re.DOTALL)  # dollar-quoted strings
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return re.sub(r'"(?:[^"]|"")*"', '""', sql)


def validate_adhoc_sql(sql: str) -> tuple[str, bool]:
    """Return (normalised SQL, is_explain) or raise QueryRejectedError."""
    if not sql or not sql.strip():
        raise QueryRejectedError("SQL is empty")
    if len(sql) > MAX_SQL_LENGTH:
        raise QueryRejectedError(f"SQL exceeds {MAX_SQL_LENGTH} characters")
    cleaned = strip_comments(sql).strip()
    while cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    scan = _strip_literals(cleaned)
    if ";" in scan:
        raise QueryRejectedError("Only a single SQL statement is allowed")
    first = scan.lstrip("( \n\t").split(None, 1)[0].upper() if scan.strip() else ""
    if first not in ("SELECT", "WITH", "EXPLAIN", "VALUES", "TABLE"):
        raise QueryRejectedError("Only SELECT / WITH / EXPLAIN statements are allowed")
    is_explain = first == "EXPLAIN"
    body = scan
    if is_explain:
        # EXPLAIN [ANALYZE] [(options)] <select>; ANALYZE executes the query, still read-only.
        body = re.sub(r"^\s*EXPLAIN\s*(\([^)]*\))?\s*(ANALYZE\s+)?(VERBOSE\s+)?", "", scan, flags=re.IGNORECASE)
        inner_first = body.lstrip("( \n\t").split(None, 1)[0].upper() if body.strip() else ""
        if inner_first not in ("SELECT", "WITH", "VALUES", "TABLE"):
            raise QueryRejectedError("EXPLAIN is only allowed for SELECT / WITH queries")
    match = _KEYWORD_RE.search(body)
    if match:
        raise QueryRejectedError(f"Keyword '{match.group(1).upper()}' is not allowed in the SQL Lab")
    match = _FUNCTION_RE.search(body)
    if match:
        raise QueryRejectedError(f"Function '{match.group(1)}' is not allowed in the SQL Lab")
    if _LOCKING_RE.search(body):
        raise QueryRejectedError("Row-locking clauses (FOR UPDATE / FOR SHARE) are not allowed")
    return cleaned, is_explain
