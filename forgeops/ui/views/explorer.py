"""Production Data Explorer: device traceability, events, work orders, batches, shipments, lot impact."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, chart, facility_codes, header, kv, reference_period, table
from forgeops.ui.theme import SERIES, STATUS

STAGES = ["KITTING", "SMT_PLACEMENT", "ASSEMBLY", "FIRMWARE_FLASH", "FUNCTIONAL_TEST", "FINAL_QA", "PACKAGING", "SCRAP"]


def render() -> None:
    header(
        "Production Data Explorer",
        "Search serialised devices, production events, work orders, batches and shipments; trace component lots.",
    )
    tabs = st.tabs(
        ["Device traceability", "Production events", "Batches", "Work orders", "Shipments", "Component lot impact"]
    )
    with tabs[0]:
        device_tab()
    with tabs[1]:
        events_tab()
    with tabs[2]:
        start, end = reference_period()
        fac = st.selectbox("Facility", ["All", *facility_codes()], key="ex_b_fac")
        status = st.selectbox(
            "Status", ["All", "PLANNED", "IN_PROGRESS", "COMPLETED", "ON_HOLD", "QUARANTINED"], key="ex_b_status"
        )
        rows = (
            call(
                lambda: api.get(
                    "/api/v1/manufacturing/batches",
                    facility_code=None if fac == "All" else fac,
                    status=None if status == "All" else status,
                    limit=1000,
                )
            )
            or []
        )
        table(rows, key="ex_batches", download="batches.csv", height=420)
    with tabs[3]:
        fac = st.selectbox("Facility", ["All", *facility_codes()], key="ex_wo_fac")
        rows = (
            call(
                lambda: api.get(
                    "/api/v1/manufacturing/work-orders", facility_code=None if fac == "All" else fac, limit=500
                )
            )
            or []
        )
        table(rows, key="ex_wo", download="work_orders.csv", height=420)
    with tabs[4]:
        fac = st.selectbox("Facility", ["All", *facility_codes()], key="ex_sh_fac")
        rows = (
            call(
                lambda: api.get(
                    "/api/v1/manufacturing/shipments", facility_code=None if fac == "All" else fac, limit=500
                )
            )
            or []
        )
        table(rows, key="ex_ship", download="shipments.csv", height=420)
    with tabs[5]:
        lot_tab()


def device_tab() -> None:
    serial = st.text_input("Serial number", placeholder="e.g. HB2-001400668", key="ex_serial").strip().upper()
    if not serial:
        st.caption("Enter a serial number to see its full production history, components and shipment.")
        return
    d = call(lambda: api.get(f"/api/v1/manufacturing/devices/{serial}"))
    if not d:
        return
    cols = st.columns(6)
    with cols[0]:
        kv("Product", f"{d['product']} ({d['sku']})")
    with cols[1]:
        kv("Status", d["status"])
    with cols[2]:
        kv("Firmware", f"{d['firmware_version'] or '-'} ({d.get('firmware_status') or 'n/a'})")
    with cols[3]:
        kv("Batch / work order", f"{d['batch_number']} / {d['work_order_number']}")
    with cols[4]:
        kv("Facility / line", f"{d['facility_code']} / {d['line_code']} ({d['partner_code']})")
    with cols[5]:
        kv("Shipment", d.get("shipment_number") or "not shipped")
    if not d["sequence_ok"]:
        st.warning("⚠️ This device's events are not in the expected stage order (see the timeline).")
    events = pd.DataFrame(d["events"])
    if not events.empty:
        st.markdown("**Production timeline** (factory time, UTC)")
        fig = go.Figure(
            go.Scatter(
                x=events["event_timestamp"],
                y=events["event_type"],
                mode="lines+markers",
                line={"color": SERIES[0], "width": 2},
                marker={
                    "size": 10,
                    "color": [STATUS["critical"] if r == "FAIL" else SERIES[0] for r in events["result"]],
                    "line": {"color": "#ffffff", "width": 2},
                },
                customdata=events[["station_code", "result", "arrival_delay_min"]],
                hovertemplate="%{y} at %{x}<br>station %{customdata[0]} · %{customdata[1]}<br>arrived "
                "%{customdata[2]} min later<extra></extra>",
            )
        )
        fig.update_yaxes(categoryorder="array", categoryarray=STAGES, rangemode=None)
        chart(fig, events, key="ex_dev_timeline", height=300, legend=False)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Installed components**")
        table(d["components"], key="ex_dev_comp")
    with c2:
        st.markdown("**Upstream lot genealogy** (recursive)")
        table(d["upstream_lots"], key="ex_dev_up")


def events_tab() -> None:
    start, end = reference_period()
    cols = st.columns(5)
    fac = cols[0].selectbox("Facility", ["All", *facility_codes()], key="ex_ev_fac")
    etype = cols[1].selectbox("Stage", ["All", *STAGES], key="ex_ev_type")
    batch = cols[2].text_input("Batch", key="ex_ev_batch").strip().upper()
    period = cols[3].date_input("Period", value=(end - timedelta(days=2), end), key="ex_ev_period")
    limit = cols[4].number_input("Max rows", 50, 5000, 500, step=50, key="ex_ev_limit")
    s, e = period if isinstance(period, tuple) and len(period) == 2 else (end - timedelta(days=2), end)
    rows = (
        call(
            lambda: api.get(
                "/api/v1/manufacturing/events",
                facility_code=None if fac == "All" else fac,
                event_type=None if etype == "All" else etype,
                batch_number=batch or None,
                start=s.isoformat(),
                end=e.isoformat(),
                limit=int(limit),
            ),
            spinner="Querying events...",
        )
        or []
    )
    st.caption(f"{len(rows)} event(s) - newest first.")
    table(rows, key="ex_events", download="production_events.csv", height=460)


def lot_tab() -> None:
    lot = st.text_input("Component lot number", placeholder="e.g. LOT-SOC-01-2651", key="ex_lot").strip().upper()
    st.caption(
        "Recursive genealogy: finds every sub-assembly lot built from this lot and every device containing it (SQL-04)."
    )
    if not lot:
        return
    data = call(lambda: api.get(f"/api/v1/manufacturing/component-lots/{lot}/trace"))
    if not data:
        return
    st.markdown(
        f"**{data['lot_number']}** · {data['component_type']} · {data['supplier_name']} · status "
        f"**{data['status']}** · received at {data['facility_code']}"
    )
    impact = data["downstream_impact"]
    total = sum(r["devices"] for r in impact)
    shipped = sum(r["devices_already_shipped"] for r in impact)
    c1, c2 = st.columns(2)
    c1.metric("Devices containing the lot", f"{total:,}", border=True)
    c2.metric("Already shipped", f"{shipped:,}", border=True)
    table(impact, key="ex_lot_impact", download=f"lot_impact_{lot}.csv")
