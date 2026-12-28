"""Audit Logs: the append-only trail of security-relevant and business actions."""

from __future__ import annotations

from datetime import timedelta

import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, header, json_block, reference_period, table


def render() -> None:
    header(
        "Audit Logs",
        "Append-only record of sign-ins, denials, ticket changes, ingestion, reprocessing, SQL "
        "executions and every ResolveIQ / MCP tool call.",
    )
    start, end = reference_period()
    c = st.columns([1, 1.2, 1, 1, 1, 1.4])
    actor = c[0].text_input("Actor")
    action = c[1].text_input("Action prefix", placeholder="e.g. resolveiq.tool")
    outcome = c[2].selectbox("Outcome", ["All", "SUCCESS", "FAILURE", "DENIED"])
    source = c[3].selectbox("Source", ["All", "API", "UI", "MCP", "CLI", "SYSTEM", "RESOLVEIQ"])
    entity = c[4].text_input("Entity id")
    period = c[5].date_input("Period", value=(start - timedelta(days=20), end + timedelta(days=30)))
    params = {
        "actor": actor or None,
        "action": action or None,
        "outcome": None if outcome == "All" else outcome,
        "source": None if source == "All" else source,
        "entity_id": entity or None,
        "limit": 500,
    }
    if isinstance(period, tuple) and len(period) == 2:
        params.update(since=period[0].isoformat(), until=period[1].isoformat())
    rows = call(lambda: api.get("/api/v1/audit/logs", **params)) or []
    st.caption(
        "Entries with source CLI/SYSTEM dated before the seed time were produced by the demo seeder replaying "
        "the scenarios through the real services."
    )
    flat = [{k: v for k, v in r.items() if k != "details"} for r in rows]
    selected = table(flat, key="au_rows", selectable=True, height=420, download="audit_logs.csv")
    if selected:
        entry = next(r for r in rows if r["id"] == selected["id"])
        json_block(entry["details"], expanded=True, label=f"Details of audit entry {entry['id']} (secrets masked)")
    with st.expander("Summary by action"):
        summary = call(lambda: api.get("/api/v1/audit/summary"))
        if summary:
            st.caption(f"{summary['total']:,} entries in total")
            table(summary["by_action"], key="au_summary")
