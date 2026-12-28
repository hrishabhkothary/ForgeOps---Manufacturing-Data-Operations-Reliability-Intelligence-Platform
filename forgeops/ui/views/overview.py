"""Overview: KPIs, production trend, integration health, quality and support at a glance."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, chart, filter_row, header
from forgeops.ui.theme import (
    FACILITY_COLORS,
    HEALTH_STATUS,
    PARTNER_COLORS,
    SERIES,
    SEVERITY_STATUS,
    STATUS,
    badge,
    fmt_int,
    fmt_minutes,
    fmt_pct,
)


def render() -> None:
    header(
        "Operations Overview",
        "Manufacturing output, partner integration health, data quality and support "
        "performance for the selected period.",
    )
    f = filter_row("ov")
    data = call(
        lambda: api.get(
            "/api/v1/dashboard/overview",
            start=f["start"].isoformat(),
            end=f["end"].isoformat(),
            partner_code=f.get("partner_code"),
            facility_code=f.get("facility_code"),
        ),
        spinner="Loading metrics...",
    )
    if not data:
        return
    k, d = data["kpis"], data["definitions"]
    rows = [
        [
            ("production_events", fmt_int),
            ("completed_units", fmt_int),
            ("first_pass_yield_pct", fmt_pct),
            ("facilities", fmt_int),
            ("active_partners", fmt_int),
            ("shipment_balanced_pct", fmt_pct),
        ],
        [
            ("open_incidents", fmt_int),
            ("resolution_sla_compliance_pct", fmt_pct),
            ("mttr_minutes", fmt_minutes),
            ("first_response_minutes", fmt_minutes),
            ("open_dq_findings", fmt_int),
            ("open_dead_letters", fmt_int),
        ],
    ]
    for row in rows:
        cols = st.columns(len(row))
        for col, (key, fmt) in zip(cols, row, strict=True):
            col.metric(
                d[key]["label"],
                fmt(k.get(key)),
                help=f"{d[key]['definition']}  \nSource: {d[key]['source']}",
                border=True,
            )

    health = call(lambda: api.get("/api/v1/partnersync/integrations", window_hours=72)) or []
    if health:
        st.subheader("Partner integration health", help="Last 72 hours. Status always shown with icon and label.")
        cols = st.columns(len(health))
        for col, h in zip(cols, health, strict=True):
            col.markdown(
                f"<div class='fo-card'><h4>{badge(h['health'], HEALTH_STATUS)}</h4>"
                f"<b>{h['integration_code']}</b><br><span class='fo-muted'>{h['method']} · "
                f"{h['health_reasons'][0]}</span></div>",
                unsafe_allow_html=True,
            )

    c1, c2 = st.columns([1.6, 1])
    with c1:
        st.subheader("Completed units per day by facility")
        trend = pd.DataFrame(data["production_trend"])
        if trend.empty:
            st.info("No production in the selected period.")
        else:
            fig = go.Figure()
            for fac in sorted(trend["facility_code"].unique()):
                sub = trend[trend["facility_code"] == fac]
                fig.add_trace(
                    go.Scatter(
                        x=sub["production_date"],
                        y=sub["completed_units"],
                        name=fac,
                        mode="lines+markers",
                        line_color=FACILITY_COLORS.get(fac, "#a3a3a3"),
                        hovertemplate="%{x}<br>" + fac + ": %{y} units<extra></extra>",
                    )
                )
            fig.update_layout(hovermode="x unified")
            chart(fig, trend, key="ov_trend", y_title="Completed units", height=340)
    with c2:
        st.subheader("Completed units by partner")
        bp = pd.DataFrame(data["production_by_partner"])
        if not bp.empty:
            fig = go.Figure(
                go.Bar(
                    x=bp["partner_code"],
                    y=bp["completed_units"],
                    marker_color=[PARTNER_COLORS.get(p, SERIES[0]) for p in bp["partner_code"]],
                    text=bp["completed_units"],
                    textposition="outside",
                    hovertemplate="%{x}: %{y} units<extra></extra>",
                )
            )
            chart(fig, bp, key="ov_chart_partner", y_title="Completed units", height=340, legend=False)

    c3, c4, c5 = st.columns(3)
    with c3:
        st.subheader("Open data-quality findings")
        dq = pd.DataFrame(data["data_quality"]["open_by_severity"])
        if dq.empty:
            st.success("No open findings.")
        else:
            order = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
            dq["severity"] = pd.Categorical(dq["severity"], order, ordered=True)
            dq = dq.sort_values("severity")
            labels = [badge(s, SEVERITY_STATUS) for s in dq["severity"]]
            fig = go.Figure(
                go.Bar(
                    x=labels,
                    y=dq["findings"],
                    text=dq["findings"],
                    textposition="outside",
                    marker_color=[STATUS[SEVERITY_STATUS[s][0]] for s in dq["severity"]],
                    hovertemplate="%{x}: %{y} findings<extra></extra>",
                )
            )
            chart(fig, dq, key="ov_dq", height=260, legend=False)
    with c4:
        st.subheader("Tickets by status (period)")
        by_status = data["support"]["by_status"]
        if by_status:
            df = pd.DataFrame([{"status": s, "tickets": n} for s, n in by_status.items()])
            fig = go.Figure(
                go.Bar(
                    x=df["tickets"],
                    y=df["status"],
                    orientation="h",
                    marker_color=SERIES[0],
                    text=df["tickets"],
                    textposition="outside",
                    hovertemplate="%{y}: %{x}<extra></extra>",
                )
            )
            fig.update_yaxes(rangemode=None)
            chart(fig, df, key="ov_status", height=260, legend=False)
        else:
            st.info("No tickets created in the period.")
    with c5:
        st.subheader("Recurring incidents")
        rec = data["support"]["recurring_incidents"]
        if rec:
            st.dataframe(pd.DataFrame(rec), hide_index=True, width="stretch")
        else:
            st.info("No recurring incident fingerprints in the period.")
        si = data["integrations"]
        st.markdown(
            f"**Integration failures:** {fmt_int(si['failed_requests'])} failed requests of "
            f"{fmt_int(si['total_requests'])}; {fmt_int(si['failed_runs'])} fully rejected runs."
        )
        ship = data["shipment_reconciliation"]
        st.markdown(
            f"**Shipments:** {fmt_int(ship['shipped_batches'])} shipped batches - "
            f"{fmt_int(ship['balanced'])} balanced, {fmt_int(ship['over_shipped'])} over-shipped, "
            f"{fmt_int(ship['under_shipped'])} under-shipped."
        )
    with st.expander("Metric definitions and data sources"):
        st.dataframe(
            pd.DataFrame(
                [{"metric": v["label"], "definition": v["definition"], "source": v["source"]} for v in d.values()]
            ),
            hide_index=True,
            width="stretch",
        )
