"""Data Reconciliation: partner-declared data vs ForgeOps records."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, chart, facility_codes, header, partner_codes, reference_period, table
from forgeops.ui.theme import SERIES, STATUS, fmt_int

OUTCOME_COLORS = {
    "MISSING_INTERNAL": STATUS["critical"],
    "MISSING_PARTNER": STATUS["serious"],
    "MISMATCHED": STATUS["warning"],
    "DUPLICATE": STATUS["neutral"],
}


def render() -> None:
    header(
        "Data Reconciliation",
        "Compare what partners declare with what ForgeOps recorded - production totals, "
        "serial manifests, shipments and event completeness.",
    )
    types = call(lambda: api.get("/api/v1/reconciliation/types")) or []
    descriptions = {t["recon_type"]: t["description"] for t in types}
    start, end = reference_period()
    with st.form("recon_form", border=True):
        c = st.columns([2, 1.4, 1, 1])
        rtype = c[0].selectbox("Reconciliation", list(descriptions), format_func=lambda t: t.replace("_", " ").title())
        period = c[1].date_input("Period", value=(end - timedelta(days=6), end))
        partner = c[2].selectbox("Partner", ["All", *partner_codes()])
        facility = c[3].selectbox("Facility", ["All", *facility_codes()])
        st.caption(descriptions.get(rtype, ""))
        run = st.form_submit_button("Run reconciliation", type="primary", disabled=not can("reconciliation:run"))
    if not can("reconciliation:run"):
        st.caption("Your role can view reconciliation results but not run new reconciliations.")
    if run:
        s, e = period if isinstance(period, tuple) and len(period) == 2 else (end - timedelta(days=6), end)
        result = call(
            lambda: api.post(
                "/api/v1/reconciliation/runs",
                {
                    "recon_type": rtype,
                    "period_start": s.isoformat(),
                    "period_end": e.isoformat(),
                    "partner_code": None if partner == "All" else partner,
                    "facility_code": None if facility == "All" else facility,
                },
            ),
            spinner="Reconciling...",
        )
        if result:
            st.session_state["recon_result"] = result
    result = st.session_state.get("recon_result")
    runs = call(lambda: api.get("/api/v1/reconciliation/runs", limit=100)) or []
    if not result and runs:
        st.subheader("Recent reconciliation runs")
        selected = table(runs, key="rc_runs", selectable=True, height=260)
        if selected:
            result = call(lambda: api.get(f"/api/v1/reconciliation/runs/{selected['run_uid']}"))
    elif result:
        if st.button("Show recent runs instead"):
            st.session_state.pop("recon_result", None)
            st.rerun()
    if result:
        show_result(result)


def show_result(r: dict) -> None:
    st.subheader(f"{r['run_uid']} · {r['recon_type'].replace('_', ' ').title()}")
    st.caption(
        f"Period {r['period_start']} .. {r['period_end']} · partner {r['partner_code'] or 'all'} · facility "
        f"{r['facility_code'] or 'all'} · executed by {r['executed_by']} at {r['executed_at']}"
    )
    c = st.columns(6)
    c[0].metric("Checked", fmt_int(r["total_checked"]), border=True)
    c[1].metric("Matched", fmt_int(r["matched"]), border=True)
    c[2].metric("Missing", fmt_int(r["missing"]), border=True)
    c[3].metric("Duplicate", fmt_int(r["duplicate"]), border=True)
    c[4].metric("Mismatched", fmt_int(r["mismatched"]), border=True)
    c[5].metric(
        "Reconciliation", f"{r['reconciliation_pct']:.2f}%", border=True, help="matched keys / keys checked x 100"
    )
    items = pd.DataFrame(r.get("items") or [])
    if items.empty:
        st.success("✅ Every checked key matched.")
        return
    counts = items.groupby("outcome").size().reset_index(name="exceptions")
    fig = go.Figure(
        go.Bar(
            x=counts["outcome"],
            y=counts["exceptions"],
            text=counts["exceptions"],
            textposition="outside",
            marker_color=[OUTCOME_COLORS.get(o, SERIES[0]) for o in counts["outcome"]],
            hovertemplate="%{x}: %{y}<extra></extra>",
        )
    )
    chart(fig, counts, key=f"rc_counts_{r['run_uid']}", height=240, legend=False)
    st.markdown("**Exceptions** (matched keys are counted, not listed)")
    items["details"] = items["details"].apply(lambda d: ", ".join(f"{k}={v}" for k, v in (d or {}).items()))
    table(items, key=f"rc_items_{r['run_uid']}", download=f"{r['run_uid']}_exceptions.csv", height=320)
