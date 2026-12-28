"""Manufacturing Operations: facility output, line performance, shipment reconciliation, drill-down."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, chart, filter_row, header, table
from forgeops.ui.theme import FACILITY_COLORS, SERIES, fmt_int


def render() -> None:
    header(
        "Manufacturing Operations",
        "Output per facility and line, first-pass yield, shipment balance and drill-down from facility to batch.",
    )
    f = filter_row("mf")
    data = call(
        lambda: api.get(
            "/api/v1/dashboard/overview",
            start=f["start"].isoformat(),
            end=f["end"].isoformat(),
            partner_code=f.get("partner_code"),
            facility_code=f.get("facility_code"),
        ),
        spinner="Loading production data...",
    )
    if not data:
        return
    by_fac = pd.DataFrame(data["production_by_facility"])
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Completed units by facility")
        if by_fac.empty:
            st.info("No production in the period.")
        else:
            fig = go.Figure(
                go.Bar(
                    x=by_fac["facility_code"],
                    y=by_fac["completed_units"],
                    marker_color=[FACILITY_COLORS.get(x, SERIES[0]) for x in by_fac["facility_code"]],
                    customdata=by_fac[["city", "partner_code", "scrapped_units"]],
                    hovertemplate="%{x} (%{customdata[0]}, %{customdata[1]})<br>%{y} completed, "
                    "%{customdata[2]} scrapped<extra></extra>",
                )
            )
            chart(fig, by_fac, key="mf_fac", y_title="Completed units", legend=False)
    lines = pd.DataFrame(data["line_performance"])
    with c2:
        st.subheader("First-pass yield by line")
        if not lines.empty:
            ranked = lines.dropna(subset=["first_pass_yield_pct"]).sort_values("first_pass_yield_pct")
            fig = go.Figure(
                go.Bar(
                    x=ranked["first_pass_yield_pct"],
                    y=ranked["line_code"],
                    orientation="h",
                    marker_color=SERIES[0],
                    hovertemplate="%{y}: %{x:.2f}% FPY<extra></extra>",
                )
            )
            fig.update_xaxes(range=[max(0, ranked["first_pass_yield_pct"].min() - 3), 100])
            fig.update_yaxes(rangemode=None)
            chart(
                fig,
                ranked,
                key="mf_fpy",
                x_title="First-pass yield (%)",
                legend=False,
                height=max(300, 22 * len(ranked)),
            )
    st.subheader("Line performance")
    table(
        lines,
        key="mf_lines",
        download="line_performance.csv",
        column_config={
            "first_pass_yield_pct": st.column_config.NumberColumn("FPY %", format="%.2f"),
            "units_per_day": st.column_config.NumberColumn("Units / production day", format="%.1f"),
        },
    )
    ship = data["shipment_reconciliation"]
    st.subheader("Shipment reconciliation (dispatched vs completed per batch)")
    cols = st.columns(4)
    cols[0].metric("Shipped batches", fmt_int(ship["shipped_batches"]), border=True)
    cols[1].metric("Balanced", fmt_int(ship["balanced"]), border=True)
    cols[2].metric(
        "Over-shipped",
        fmt_int(ship["over_shipped"]),
        border=True,
        help="Dispatched quantity greater than completed quantity - investigate (DQ-009)",
    )
    cols[3].metric("Under-shipped", fmt_int(ship["under_shipped"]), border=True)

    st.divider()
    st.subheader("Drill-down: facility -> batches -> batch detail")
    fac_options = sorted(by_fac["facility_code"].unique()) if not by_fac.empty else []
    if not fac_options:
        return
    fac = st.selectbox("Facility", fac_options, key="mf_drill_fac")
    batches = (
        call(
            lambda: api.get(
                "/api/v1/manufacturing/batches",
                facility_code=fac,
                start=f["start"].isoformat(),
                end=f["end"].isoformat(),
                limit=500,
            )
        )
        or []
    )
    st.caption("Select a batch row to open its detail.")
    selected = table(batches, key="mf_batches", selectable=True, height=280, download=f"batches_{fac}.csv")
    if selected:
        detail = call(lambda: api.get(f"/api/v1/manufacturing/batches/{selected['batch_number']}"))
        if detail:
            render_batch(detail)


def render_batch(b: dict) -> None:
    st.markdown(f"#### Batch {b['batch_number']} · {b['facility_code']} / {b['line_code']} · {b['status']}")
    cols = st.columns(6)
    cols[0].metric("Planned", fmt_int(b["planned_quantity"]), border=True)
    cols[1].metric("Completed", fmt_int(b["completed_quantity"]), border=True)
    cols[2].metric("Scrapped", fmt_int(b["scrap_quantity"]), border=True)
    cols[3].metric("Partner reported", fmt_int(b.get("partner_reported_units")), border=True)
    cols[4].metric("Events received / expected", f"{b['events_received']} / {b['expected_events']}", border=True)
    cols[5].metric("Missing events", fmt_int(b["missing_events"]), border=True)
    c1, c2 = st.columns([1.3, 1])
    with c1:
        stages = pd.DataFrame(b["stages"])
        if not stages.empty:
            fig = go.Figure(
                go.Bar(
                    x=stages["event_type"],
                    y=stages["devices"],
                    marker_color=SERIES[0],
                    hovertemplate="%{x}: %{y} devices<extra></extra>",
                )
            )
            chart(
                fig,
                stages,
                key=f"mf_stages_{b['batch_number']}",
                y_title="Devices reaching stage",
                legend=False,
                height=260,
            )
        else:
            st.warning("No production events received for this batch.")
    with c2:
        st.markdown("**Device status**")
        table(b["device_status"], key=f"mf_ds_{b['batch_number']}")
        st.markdown("**Shipments**")
        table(b["shipments"], key=f"mf_sh_{b['batch_number']}")
