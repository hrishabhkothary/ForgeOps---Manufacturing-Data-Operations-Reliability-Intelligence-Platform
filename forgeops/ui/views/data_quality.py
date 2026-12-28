"""Data Quality: rules, runs, findings and trends."""

from __future__ import annotations

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, chart, header, is_admin, json_block, partner_codes, table
from forgeops.ui.theme import SEVERITY_STATUS, STATUS, badge

SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]


def render() -> None:
    header(
        "Data Quality",
        "Validation rules over production, partner and shipment data - findings with evidence, "
        "lifecycle and verification after resolution.",
    )
    tabs = st.tabs(["Findings", "Trends", "Rules & runs"])
    with tabs[0]:
        findings()
    with tabs[1]:
        trends()
    with tabs[2]:
        rules()


def findings() -> None:
    c = st.columns([1.6, 1.4, 1, 1, 1])
    status = c[0].multiselect(
        "Status",
        ["OPEN", "ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED", "FALSE_POSITIVE"],
        default=["OPEN", "ACKNOWLEDGED", "IN_PROGRESS"],
        key="dq_status",
    )
    severity = c[1].multiselect("Severity", SEVERITY_ORDER, key="dq_sev")
    rules_list = call(lambda: api.get("/api/v1/data-quality/rules")) or []
    rule = c[2].selectbox("Rule", ["All", *[r["rule_code"] for r in rules_list]], key="dq_rule")
    partner = c[3].selectbox("Partner", ["All", *partner_codes()], key="dq_partner")
    if can("dq:run") and c[4].button("Run all checks now", type="primary", key="dq_run_now"):
        result = call(lambda: api.post("/api/v1/data-quality/runs", {}), spinner="Running 13 rules...")
        if result:
            st.success(
                f"{result['run_uid']}: {result['findings_new']} new, {result['findings_reopened']} re-opened, "
                f"{result['findings_still_open']} still open. Incidents raised: "
                f"{', '.join(result['incidents_created']) or 'none'}."
            )
    data = call(
        lambda: api.get(
            "/api/v1/data-quality/findings",
            status=status or None,
            severity=severity or None,
            rule_code=None if rule == "All" else rule,
            partner_code=None if partner == "All" else partner,
            limit=500,
        )
    )
    if not data:
        return
    rows = [
        {
            "finding": f["finding_number"],
            "rule": f["rule_code"],
            "severity": badge(f["severity"], SEVERITY_STATUS),
            "status": f["status"],
            "summary": f["summary"],
            "affected": f["affected_count"],
            "partner": f["partner_code"],
            "facility": f["facility_code"],
            "detected": f["detected_at"][:16].replace("T", " "),
            "seen": f["occurrence_count"],
            "ticket": f["ticket_number"],
        }
        for f in data["items"]
    ]
    st.caption(f"{data['total']} finding(s). Select one to see its evidence and act on it.")
    selected = table(rows, key="dq_findings", selectable=True, height=360, download="dq_findings.csv")
    if selected:
        detail(selected["finding"])


def detail(number: str) -> None:
    f = call(lambda: api.get(f"/api/v1/data-quality/findings/{number}"))
    if not f:
        return
    st.markdown(
        f"#### {f['finding_number']} · {f['rule_code']} {f['rule_name']} · "
        f"{badge(f['severity'], SEVERITY_STATUS)} · {f['status']}"
    )
    st.write(f["summary"])
    st.caption(
        f"Rule: {f['rule_description']} · entity {f['entity_type']} `{f['entity_ref']}` · detected "
        f"{f['detected_at'][:16]} · last seen {f['last_seen_at'][:16]} · occurrences {f['occurrence_count']}"
    )
    c1, c2 = st.columns([1.4, 1])
    with c1:
        json_block(f["evidence"], expanded=True, label="Evidence")
        if f["affected_record_refs"]:
            st.markdown("**Affected records:** " + ", ".join(f"`{r}`" for r in f["affected_record_refs"][:30]))
        if f.get("resolution_notes"):
            st.info(f["resolution_notes"])
    with c2:
        if not can("dq:manage"):
            return
        target = st.selectbox("Change status", f["allowed_transitions"], key=f"dq_to_{number}")
        note = st.text_area("Note (required to resolve or mark false positive)", key=f"dq_note_{number}")
        if st.button("Apply", key=f"dq_apply_{number}"):
            if call(
                lambda: api.patch(f"/api/v1/data-quality/findings/{number}", {"status": target, "note": note or None})
            ):
                st.rerun()
        if st.button(
            "Verify fix (re-run rule)",
            key=f"dq_verify_{number}",
            help="Resolves the finding only if the rule no longer reproduces it",
        ):
            result = call(lambda: api.post(f"/api/v1/data-quality/findings/{number}/verify"))
            if result:
                (st.success if not result["still_present"] else st.warning)(result["message"])
        if not f.get("ticket_number") and can("incidents:write"):
            if st.button("Raise incident", key=f"dq_inc_{number}"):
                result = call(lambda: api.post(f"/api/v1/data-quality/findings/{number}/incident"))
                if result:
                    st.success(f"Linked to {result['ticket_number']}.")
        elif f.get("ticket_number"):
            st.caption(f"Linked ticket: {f['ticket_number']}")


def trends() -> None:
    days = st.segmented_control("Days", [14, 30, 60, 90], default=30, key="dq_days") or 30
    rows = call(lambda: api.get("/api/v1/data-quality/trends", days=days)) or []
    df = pd.DataFrame(rows)
    if df.empty:
        st.info("No findings detected in this window.")
        return
    df["day"] = pd.to_datetime(df["day"]).dt.date
    pivot = df.groupby(["day", "severity"])["findings"].sum().reset_index()
    fig = go.Figure()
    for sev in SEVERITY_ORDER:
        sub = pivot[pivot["severity"] == sev]
        if sub.empty:
            continue
        fig.add_trace(
            go.Bar(
                x=sub["day"],
                y=sub["findings"],
                name=badge(sev, SEVERITY_STATUS),
                marker_color=STATUS[SEVERITY_STATUS[sev][0]],
                hovertemplate="%{x}<br>" + sev + ": %{y} new findings<extra></extra>",
            )
        )
    fig.update_layout(barmode="stack")
    st.markdown("**New findings detected per day, by severity**")
    chart(fig, pivot, key="dq_trend", y_title="Findings")
    by_rule = df.groupby("rule_code")["findings"].sum().reset_index().sort_values("findings")
    st.markdown("**New findings by rule**")
    fig2 = go.Figure(
        go.Bar(
            x=by_rule["findings"],
            y=by_rule["rule_code"],
            orientation="h",
            marker_color="#257de0",
            hovertemplate="%{y}: %{x}<extra></extra>",
        )
    )
    fig2.update_yaxes(rangemode=None)
    chart(fig2, by_rule, key="dq_by_rule", legend=False, height=max(260, 24 * len(by_rule)))


def rules() -> None:
    rows = call(lambda: api.get("/api/v1/data-quality/rules")) or []
    table(rows, key="dq_rules", height=420, column_config={"parameters": st.column_config.JsonColumn()})
    if is_admin():
        with st.expander("Configure a rule (administrators)"):
            code = st.selectbox("Rule", [r["rule_code"] for r in rows], key="dq_cfg_rule")
            current = next(r for r in rows if r["rule_code"] == code)
            enabled = st.toggle("Enabled", value=current["is_enabled"], key=f"dq_en_{code}")
            auto = st.toggle("Auto-create incident", value=current["auto_create_incident"], key=f"dq_auto_{code}")
            params = st.text_area("Parameters (JSON)", value=json.dumps(current["parameters"]), key=f"dq_par_{code}")
            if st.button("Save rule settings", key=f"dq_save_{code}"):
                try:
                    parsed = json.loads(params or "{}")
                except json.JSONDecodeError as exc:
                    st.error(f"Invalid JSON: {exc}")
                    return
                if call(
                    lambda: api.patch(
                        f"/api/v1/data-quality/rules/{code}",
                        {"is_enabled": enabled, "auto_create_incident": auto, "parameters": parsed},
                    )
                ):
                    st.success("Saved.")
    st.markdown("**Recent runs**")
    runs = call(lambda: api.get("/api/v1/data-quality/runs", limit=30)) or []
    table([{k: v for k, v in r.items() if k != "details"} for r in runs], key="dq_runs")
