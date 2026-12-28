"""Partner Integrations (PartnerSync): health, traffic, runs, dead-letter queue, schemas, ingestion."""

from __future__ import annotations

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, chart, header, is_admin, json_block, partner_codes, table
from forgeops.ui.theme import HEALTH_STATUS, SERIES, STATUS, badge, fmt_int, fmt_pct

RECORD_TYPES = [
    "(infer from file name)",
    "PRODUCTION_EVENT",
    "PRODUCTION_SUMMARY",
    "SERIAL_MANIFEST",
    "SHIPMENT_NOTICE",
]


def render() -> None:
    header(
        "Partner Integrations",
        "PartnerSync monitoring and recovery: integration health, request traffic, "
        "ingestion runs, the dead-letter queue, schema drift and data ingestion.",
    )
    tabs = st.tabs(
        ["Health & traffic", "Ingestion runs", "Dead-letter queue", "Schema drift & registry", "Ingest data"]
    )
    with tabs[0]:
        health_tab()
    with tabs[1]:
        runs_tab()
    with tabs[2]:
        dlq_tab()
    with tabs[3]:
        schema_tab()
    with tabs[4]:
        ingest_tab()


def health_tab() -> None:
    window = (
        st.segmented_control("Window", [24, 72, 168, 720], default=72, format_func=lambda h: f"{h} h", key="pi_window")
        or 72
    )
    rows = call(lambda: api.get("/api/v1/partnersync/integrations", window_hours=window)) or []
    if not rows:
        st.info("No integrations configured.")
        return
    stale = [r for r in rows if r["health"] == "STALE"]
    if stale:
        st.markdown(
            "<div class='fo-banner warn'>⏸️ Some integrations are <b>STALE</b>: no successful traffic recently. "
            "In this demo environment partner traffic only flows when you generate it - use the <b>Ingest "
            "data</b> tab (REST pull, stream, webhook) to create live traffic.</div>",
            unsafe_allow_html=True,
        )
    for r in rows:
        with st.container(border=True):
            c = st.columns([1.6, 1, 1, 1, 1, 1, 1])
            c[0].markdown(
                f"**{badge(r['health'], HEALTH_STATUS)} · {r['integration_code']}**  \n"
                f"<span class='fo-muted'>{r['name']} · {r['method']} · {r['direction']}</span>",
                unsafe_allow_html=True,
            )
            c[1].metric("Requests", fmt_int(r["requests_window"]))
            c[2].metric("Error rate", fmt_pct(r["error_rate_pct"]))
            c[3].metric("p95 latency", f"{r['p95_ms']:.0f} ms" if r["p95_ms"] is not None else "-")
            c[4].metric("Retries", fmt_int(r["retries_window"]))
            c[5].metric("Open DLQ", fmt_int(r["open_dlq"]))
            c[6].metric(
                "p95 data delay",
                f"{r['lag_p95_min']:.0f} min" if r["lag_p95_min"] is not None else "-",
                help=f"SLA {r['expected_latency_minutes']} min",
            )
            st.caption(
                " · ".join(r["health_reasons"]) + f" · rejected records {fmt_int(r['records_rejected'])} · "
                f"unprocessed queue {fmt_int(r['unprocessed'])} · open drift {fmt_int(r['open_drift'])}"
            )
    code = st.selectbox("Traffic for integration", [r["integration_code"] for r in rows], key="pi_ts_code")
    bucket = 60 if window <= 72 else 360
    ts = call(
        lambda: api.get(f"/api/v1/partnersync/integrations/{code}/timeseries", hours=window, bucket_minutes=bucket)
    )
    if not ts:
        return
    series = pd.DataFrame(ts["series"])
    if series.empty:
        st.info("No requests recorded in this window.")
        return
    c1, c2 = st.columns(2)
    with c1:
        st.markdown(f"**Requests per {bucket // 60} h - success vs failure**")
        fig = go.Figure(
            [
                go.Bar(
                    x=series["bucket"],
                    y=series["successes"],
                    name="✅ Success",
                    marker_color=STATUS["good"],
                    hovertemplate="%{x}<br>%{y} successful<extra></extra>",
                ),
                go.Bar(
                    x=series["bucket"],
                    y=series["failures"],
                    name="⛔ Failure",
                    marker_color=STATUS["critical"],
                    hovertemplate="%{x}<br>%{y} failed<extra></extra>",
                ),
            ]
        )
        fig.update_layout(barmode="stack")
        chart(fig, series, key="pi_ts_req", y_title="Requests")
    with c2:
        st.markdown("**p95 latency (ms)**")
        fig = go.Figure(
            go.Scatter(
                x=series["bucket"],
                y=series["p95_latency_ms"],
                mode="lines+markers",
                line_color=SERIES[0],
                name="p95 latency",
                hovertemplate="%{x}<br>p95 %{y} ms<extra></extra>",
            )
        )
        chart(fig, series, key="pi_ts_lat", y_title="Milliseconds", legend=False)
    st.markdown("**HTTP status codes**")
    table(ts["status_codes"], key="pi_codes")


def runs_tab() -> None:
    status = st.selectbox(
        "Status", ["All", "FAILED", "COMPLETED_WITH_ERRORS", "COMPLETED", "DUPLICATE", "RECEIVED"], key="pi_run_status"
    )
    runs = (
        call(lambda: api.get("/api/v1/partnersync/runs", status=None if status == "All" else status, limit=300)) or []
    )
    st.caption(
        "Runs named ING-H... are aggregated historical loads; other runs carry full record-level lineage. "
        "Select a run to inspect it."
    )
    selected = table(runs, key="pi_runs", selectable=True, height=330, download="ingestion_runs.csv")
    if not selected:
        return
    run = call(lambda: api.get(f"/api/v1/partnersync/runs/{selected['run_uid']}"))
    if not run:
        return
    st.markdown(f"#### {run['run_uid']} · {run['partner_code']} · {run['channel']} · {run['status']}")
    c = st.columns(4)
    c[0].metric("Received", fmt_int(run["records_received"]), border=True)
    c[1].metric("Accepted", fmt_int(run["records_accepted"]), border=True)
    c[2].metric("Duplicate (ignored)", fmt_int(run["records_duplicate"]), border=True)
    c[3].metric("Rejected -> DLQ", fmt_int(run["records_rejected"]), border=True)
    if run["error_summary"]:
        st.warning(run["error_summary"])
    if run["drift"]:
        st.markdown("**Schema drift detected in this run**")
        for d in run["drift"]:
            st.markdown(f"- `{d['drift_type']}` **{d['field_name']}** - {d['message']}")
    if run["records"]:
        recs = pd.DataFrame([{k: v for k, v in r.items() if k != "payload"} for r in run["records"]])
        table(recs, key="pi_run_records", height=300)
        idx = st.number_input("Show raw payload of record index", 0, len(run["records"]) - 1, 0, key="pi_rec_idx")
        json_block(run["records"][int(idx)]["payload"], label=f"Raw payload of record {int(idx)}")
    else:
        st.info("Historical aggregate run - per-record lineage is not stored for the bulk-loaded baseline.")


def dlq_tab() -> None:
    cols = st.columns(4)
    status = cols[0].multiselect(
        "Status",
        ["OPEN", "RETRY_SCHEDULED", "REPROCESSED", "DISCARDED"],
        default=["OPEN", "RETRY_SCHEDULED"],
        key="pi_dlq_status",
    )
    partner = cols[1].selectbox("Partner", ["All", *partner_codes()], key="pi_dlq_partner")
    category = cols[2].selectbox(
        "Category",
        [
            "All",
            "SCHEMA_VALIDATION",
            "REFERENTIAL_INTEGRITY",
            "BUSINESS_RULE",
            "DUPLICATE_CONFLICT",
            "FETCH_FAILURE",
            "PROCESSING_ERROR",
        ],
        key="pi_dlq_cat",
    )
    run_uid = cols[3].text_input("Run", key="pi_dlq_run").strip().upper()
    data = call(
        lambda: api.get(
            "/api/v1/partnersync/dlq",
            status=status or None,
            partner_code=None if partner == "All" else partner,
            category=None if category == "All" else category,
            run_uid=run_uid or None,
            limit=500,
        )
    )
    if not data:
        return
    st.caption(
        f"{data['total']} entr{'y' if data['total'] == 1 else 'ies'} match. Nothing in the dead-letter queue "
        "has been written to production tables."
    )
    with st.expander("Summary by partner and error"):
        table(data["summary"], key="pi_dlq_summary")
    selected = table(data["items"], key="pi_dlq", selectable=True, height=300, download="dead_letter.csv")
    if can("partnersync:reprocess") and run_uid and data["total"]:
        with st.container(border=True):
            st.markdown(f"**Bulk reprocess all open entries of run {run_uid}**")
            st.caption("Each record is replayed through full validation; existing valid records are never overwritten.")
            confirm = st.checkbox("I confirm the fix (e.g. an approved schema version) is in place", key="pi_bulk_ok")
            if st.button("Bulk reprocess", disabled=not confirm, key="pi_bulk"):
                result = call(
                    lambda: api.post("/api/v1/partnersync/dlq/reprocess-batch", {"run_uid": run_uid}),
                    spinner="Reprocessing...",
                )
                if result:
                    st.success(
                        f"{result['succeeded']} of {result['attempted']} reprocessed; "
                        f"{result['still_failing']} still failing."
                    )
    if not selected:
        return
    entry = call(lambda: api.get(f"/api/v1/partnersync/dlq/{selected['dlq_uid']}"))
    if not entry:
        return
    st.markdown(f"#### {entry['dlq_uid']} · {entry['failure_category']} · `{entry['error_code']}` · {entry['status']}")
    st.error(entry["error_message"])
    st.markdown(
        f"Attempts {entry['attempts']}/{entry['max_attempts']} · retryable **{entry['is_retryable']}** · "
        f"run {entry.get('run_uid') or '-'} · next retry {entry.get('next_retry_at') or '-'}"
    )
    if entry.get("resolution_note"):
        st.info(f"Resolution: {entry['resolution_note']} ({entry['resolved_by']}, {entry['resolved_at']})")
    payload_text = json.dumps(entry["payload"], indent=2)
    if not can("partnersync:reprocess") or entry["status"] in ("REPROCESSED", "DISCARDED"):
        st.code(payload_text, language="json")
        return
    edited = st.text_area(
        "Payload (edit only to submit an approved correction)",
        payload_text,
        height=260,
        key=f"pi_payload_{entry['dlq_uid']}",
    )
    note = st.text_input("Note (recorded in the audit trail)", key=f"pi_note_{entry['dlq_uid']}")
    b1, b2 = st.columns(2)
    if b1.button("Reprocess", type="primary", key=f"pi_rep_{entry['dlq_uid']}"):
        try:
            corrected = json.loads(edited)
        except json.JSONDecodeError as exc:
            st.error(f"Payload is not valid JSON: {exc}")
            return
        body = {"note": note or None, "corrected_payload": None if corrected == entry["payload"] else corrected}
        result = call(
            lambda: api.post(f"/api/v1/partnersync/dlq/{entry['dlq_uid']}/reprocess", body),
            spinner="Replaying through the pipeline...",
        )
        if result:
            (st.success if result["success"] else st.warning)(f"{result['message']} (run {result['run_uid']})")
    reason = b2.text_input("Discard reason", key=f"pi_dis_reason_{entry['dlq_uid']}")
    if b2.button("Discard", key=f"pi_dis_{entry['dlq_uid']}", disabled=len(reason.strip()) < 5):
        result = call(lambda: api.post(f"/api/v1/partnersync/dlq/{entry['dlq_uid']}/discard", {"reason": reason}))
        if result:
            st.success(f"{result['dlq_uid']} discarded.")


def schema_tab() -> None:
    st.markdown("**Schema drift observations**")
    drift = call(lambda: api.get("/api/v1/partnersync/schema-drift", limit=200)) or []
    table([{k: v for k, v in d.items() if k not in ("sample_record_refs",)} for d in drift], key="pi_drift", height=240)
    drift_runs = sorted(
        {(d["run_uid"], d["partner_code"], d["record_type"]) for d in drift if d["status"] == "OPEN" and d["run_uid"]}
    )
    if drift_runs and can("partnersync:ingest"):
        with st.container(border=True):
            st.markdown("**Draft a new schema version from detected drift**")
            st.caption(
                "Applies the suggested renames and infers changed date formats from the quarantined records. "
                "The draft is PROPOSED - an administrator must approve it before it is used."
            )
            choice = st.selectbox(
                "Run with drift", drift_runs, format_func=lambda t: f"{t[0]} · {t[1]} · {t[2]}", key="pi_drift_run"
            )
            if st.button("Draft schema", key="pi_draft"):
                result = call(
                    lambda: api.post(
                        "/api/v1/partnersync/schemas/from-drift",
                        {"run_uid": choice[0], "partner_code": choice[1], "record_type": choice[2]},
                    )
                )
                if result:
                    st.success(f"Schema v{result['version']} created as {result['status']}.")
                    st.caption(result["notes"])
    st.markdown("**Schema registry**")
    schemas = call(lambda: api.get("/api/v1/partnersync/schemas")) or []
    table([{k: v for k, v in s.items() if k != "fields"} for s in schemas], key="pi_schemas", height=260)
    proposed = [s for s in schemas if s["status"] == "PROPOSED"]
    for s in proposed:
        with st.container(border=True):
            st.markdown(f"**PROPOSED: {s['partner_code']} {s['record_type']} v{s['version']}**")
            st.caption(s["notes"] or "")
            st.dataframe(pd.DataFrame(s["fields"]), hide_index=True, width="stretch")
            if is_admin():
                note = st.text_input("Approval / rejection note", key=f"pi_sn_{s['id']}")
                a, r = st.columns(2)
                if a.button(
                    "Approve (previous version stays accepted as DEPRECATED)", key=f"pi_ap_{s['id']}", type="primary"
                ):
                    if call(
                        lambda s=s, note=note: api.post(
                            f"/api/v1/partnersync/schemas/{s['id']}/approve", {"note": note}
                        )
                    ):
                        st.success("Approved. Reprocess the affected dead-letter entries next.")
                if r.button("Reject", key=f"pi_rj_{s['id']}"):
                    if call(
                        lambda s=s, note=note: api.post(f"/api/v1/partnersync/schemas/{s['id']}/reject", {"note": note})
                    ):
                        st.info("Rejected.")
            else:
                st.info("Awaiting administrator approval.")


def ingest_tab() -> None:
    if not can("partnersync:ingest"):
        st.info("Your role can view integrations but not ingest data.")
        return
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        st.markdown("**Upload a partner file (CSV / JSON)**")
        partner = st.selectbox("Partner", partner_codes(), key="pi_up_partner")
        rtype = st.selectbox("Record type", RECORD_TYPES, key="pi_up_type")
        upload = st.file_uploader("File", type=["csv", "json"], key="pi_up_file")
        if upload is not None and st.button("Ingest file", type="primary", key="pi_up_go"):
            files = {"file": (upload.name, upload.getvalue())}
            data = {"partner_code": partner}
            if rtype != RECORD_TYPES[0]:
                data["record_type"] = rtype
            result = call(
                lambda: api.request("POST", "/api/v1/partnersync/uploads", files=files, data=data),
                spinner="Validating and ingesting...",
            )
            if result:
                show_outcome(result)
        st.caption(
            "Tip: the seeder writes Altamira's FAC-03 replay file to data/demo/ - upload it for ACW to "
            "resolve Scenario 2."
        )
    with c2, st.container(border=True):
        st.markdown("**Live partner traffic (simulated partners)**")
        if st.button("Poll Kestrel REST API now (KAG)", key="pi_pull"):
            result = call(
                lambda: api.post("/api/v1/partnersync/pull/KAG", {"max_pages": 10}),
                spinner="Polling with retries and backoff...",
            )
            if result:
                st.success(result["message"])
                if result.get("outcome"):
                    show_outcome(result["outcome"])
        devices = st.slider("Devices per message batch", 1, 10, 3, key="pi_devices")
        if st.button("Stream Sundara events (SPA) and process the queue", key="pi_stream"):
            result = call(lambda: api.post("/api/v1/partnersync/stream/SPA/simulate", {"devices": devices}))
            if result:
                st.success(result.get("message", "done"))
        if st.button("Send a signed Nordhavn webhook (NDS)", key="pi_wh"):
            result = call(lambda: api.post("/api/v1/partnersync/webhooks/NDS/test", {"devices": devices}))
            if result:
                show_outcome(result)
        if st.button("Run scheduled batch job (drop folder + due retries)", key="pi_batch"):
            result = call(lambda: api.post("/api/v1/partnersync/batch/run"))
            if result:
                st.success(f"{len(result['files'])} file(s) processed; DLQ retries: {result['dlq_retries']}")
    with st.expander("Failure injection for the simulated Kestrel API (demonstrates retries / dead-lettering)"):
        cfg = call(lambda: api.get("/api/v1/partnersync/simulator"))
        if cfg:
            fr = st.slider("Failure rate (HTTP 5xx)", 0.0, 1.0, float(cfg["failure_rate"]), 0.05, key="sim_fr")
            to = st.slider("Timeout rate", 0.0, 1.0, float(cfg["timeout_rate"]), 0.05, key="sim_to")
            rl = st.number_input(
                "Every Nth request returns 429 (0 = off)", 0, 100, int(cfg["rate_limit_every"]), key="sim_rl"
            )
            outage = st.toggle("Hard outage (always 503)", value=bool(cfg["outage"]), key="sim_out")
            if st.button("Apply simulator settings", key="sim_apply"):
                if call(
                    lambda: api.put(
                        "/api/v1/partnersync/simulator",
                        {"failure_rate": fr, "timeout_rate": to, "rate_limit_every": int(rl), "outage": outage},
                    )
                ):
                    st.success("Simulator updated. Poll the Kestrel API to see retries and dead-lettering.")


def show_outcome(o: dict) -> None:
    (st.success if not o.get("rejected") else st.warning)(o.get("message") or o.get("run_uid"))
    if o.get("drift"):
        st.markdown("**Schema drift:**")
        for d in o["drift"]:
            st.markdown(f"- {d['message']}")
    if o.get("incident_number"):
        st.info(f"Incident {o['incident_number']} was raised or updated automatically.")
