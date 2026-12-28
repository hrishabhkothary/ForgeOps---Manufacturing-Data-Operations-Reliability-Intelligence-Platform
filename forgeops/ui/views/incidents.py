"""Incident Management: ticket queue, lifecycle actions, SLA tracking and history."""

from __future__ import annotations

from datetime import timedelta

import pandas as pd
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, facility_codes, header, partner_codes, reference_period, table
from forgeops.ui.theme import SEVERITY_STATUS, SLA_STATUS, badge, fmt_minutes, fmt_pct

STATUSES = ["NEW", "ASSIGNED", "INVESTIGATING", "WAITING_FOR_PARTNER", "ESCALATED", "RESOLVED", "CLOSED"]
CATEGORIES = [
    "DATA_SYNC",
    "DATA_QUALITY",
    "INTEGRATION_FAILURE",
    "SCHEMA_CHANGE",
    "SERIAL_NUMBER",
    "SHIPMENT_DISCREPANCY",
    "EVENT_SEQUENCE",
    "FIRMWARE",
    "ACCESS",
    "OTHER",
]
TYPES = ["INCIDENT", "SERVICE_REQUEST", "DATA_CORRECTION", "PARTNER_QUERY"]
RESOLUTIONS = [
    "FIXED",
    "DATA_CORRECTED",
    "PARTNER_FIXED",
    "CONFIGURATION_CHANGE",
    "NO_FAULT_FOUND",
    "DUPLICATE",
    "WONT_FIX",
]


def render() -> None:
    header("Incident Management", "Support requests and incidents: queue, ownership, SLA, escalation and history.")
    tab_queue, tab_new, tab_metrics = st.tabs(["Queue", "Create ticket", "SLA & performance"])
    with tab_queue:
        queue()
    with tab_new:
        create()
    with tab_metrics:
        metrics()


def queue() -> None:
    start, end = reference_period()
    c = st.columns([1.6, 1.2, 1, 1, 1.1, 1.3])
    status = c[0].multiselect("Status", STATUSES, key="in_status")
    severity = c[1].multiselect("Severity", ["SEV1", "SEV2", "SEV3", "SEV4"], key="in_sev")
    partner = c[2].selectbox("Partner", ["All", *partner_codes()], key="in_partner")
    facility = c[3].selectbox("Facility", ["All", *facility_codes()], key="in_fac")
    assignees = call(lambda: api.get("/api/v1/incidents/assignees")) or []
    owner = c[4].selectbox("Owner", ["All", "unassigned", *[a["username"] for a in assignees]], key="in_owner")
    created = c[5].date_input("Created", value=(start - timedelta(days=30), end + timedelta(days=1)), key="in_created")
    c2 = st.columns([3, 1, 1])
    text = c2[0].text_input("Search", placeholder="words in title/description, or a ticket number", key="in_text")
    priority = c2[1].multiselect("Priority", ["P1", "P2", "P3", "P4"], key="in_pri")
    open_only = c2[2].toggle("Open only", key="in_open")
    params = {
        "status": status or None,
        "severity": severity or None,
        "priority": priority or None,
        "partner_code": None if partner == "All" else partner,
        "facility_code": None if facility == "All" else facility,
        "assignee": None if owner == "All" else owner,
        "text": text or None,
        "open_only": open_only,
        "limit": 300,
    }
    if isinstance(created, tuple) and len(created) == 2:
        params.update(created_from=created[0].isoformat(), created_to=created[1].isoformat())
    data = call(lambda: api.get("/api/v1/incidents", **params))
    if not data:
        return
    rows = [
        {
            "ticket": t["ticket_number"],
            "severity": badge(t["severity"], SEVERITY_STATUS),
            "priority": t["priority"],
            "status": t["status"],
            "title": t["title"],
            "category": t["category"],
            "partner": t["partner_code"],
            "facility": t["facility_code"],
            "owner": t["assignee"] or "-",
            "SLA": badge(t["sla"]["resolution"], SLA_STATUS),
            "time left": fmt_minutes(t["sla"]["remaining_minutes"])
            if t["sla"]["remaining_minutes"] is not None
            else "-",
            "created": t["created_at"][:16].replace("T", " "),
        }
        for t in data["items"]
    ]
    st.caption(f"{data['total']} ticket(s). Select a row to open it.")
    selected = table(rows, key="in_queue", selectable=True, height=360, download="tickets.csv")
    number = selected["ticket"] if selected else st.session_state.get("in_open_ticket")
    if number:
        st.session_state["in_open_ticket"] = number
        detail(number)


def detail(number: str) -> None:
    t = call(lambda: api.get(f"/api/v1/incidents/{number}"))
    if not t:
        return
    st.divider()
    st.markdown(f"### {t['ticket_number']} · {t['title']}")
    c = st.columns(6)
    c[0].markdown(f"**Status**  \n{t['status']}")
    c[1].markdown(f"**Severity / priority**  \n{badge(t['severity'], SEVERITY_STATUS)} / {t['priority']}")
    c[2].markdown(f"**Owner**  \n{t['assignee_name'] or 'unassigned'}")
    c[3].markdown(f"**Response SLA**  \n{badge(t['sla']['response'], SLA_STATUS)}")
    c[4].markdown(
        f"**Resolution SLA**  \n{badge(t['sla']['resolution'], SLA_STATUS)} "
        f"({fmt_minutes(t['sla']['remaining_minutes'])} left)"
        if t["sla"]["remaining_minutes"] is not None
        else f"**Resolution SLA**  \n{badge(t['sla']['resolution'], SLA_STATUS)}"
    )
    c[5].markdown(f"**Escalation level**  \n{t['escalation_level']}")
    st.caption(
        f"{t['ticket_type']} · {t['category']} · source {t['source']} · partner {t['partner_code'] or '-'} · "
        f"facility {t['facility_code'] or '-'} · line {t['line_code'] or '-'} · reporter {t['reporter_name']} · "
        f"created {t['created_at'][:16]} · SLA policy {t['sla_policy']['name']} "
        f"({t['sla_policy']['response_minutes']} / {t['sla_policy']['resolution_minutes']} min)"
    )
    left, right = st.columns([1.5, 1])
    with left:
        st.markdown("**Description**")
        st.text(t["description"])
        if t.get("incident"):
            inc = t["incident"]
            st.markdown(
                f"**Impact:** {inc['impact_summary']}  \n"
                f"Detection: {inc['detection_method']} · affected records {inc['affected_records'] or '-'} · "
                f"units {inc['affected_units'] or '-'}"
            )
        if t.get("resolution_code"):
            st.success(f"Resolved: {t['resolution_code']} - {t['resolution_notes']}")
        st.markdown("**History**")
        hist = pd.DataFrame(
            [
                {
                    "time": a["created_at"][:16].replace("T", " "),
                    "activity": a["activity_type"],
                    "change": f"{a['from_value'] or ''} -> {a['to_value']}" if a["to_value"] else "",
                    "by": a["actor_name"],
                    "note": a["note"] or "",
                    "visibility": "internal" if a["is_internal"] else "shared",
                }
                for a in t["activities"]
            ]
        )
        table(hist, key=f"in_hist_{number}", height=280)
    with right:
        st.markdown("**Evidence**")
        if t["evidence"]:
            for e in t["evidence"]:
                st.markdown(f"- `{e['evidence_type']}` **{e['reference']}** - {e['title']}")
        else:
            st.caption("No evidence attached yet.")
        if t.get("rca"):
            st.info(f"RCA {t['rca']['status']} (v{t['rca']['version']}) - open the Root Cause Analysis page.")
        if can("incidents:write") and t["status"] != "CLOSED":
            actions(t)


def actions(t: dict) -> None:
    number = t["ticket_number"]
    with st.expander("Change status", expanded=True):
        target = st.selectbox("Move to", t["allowed_transitions"], key=f"in_to_{number}")
        note = st.text_area("Note", key=f"in_tn_{number}", height=70)
        code = notes = None
        if target == "RESOLVED":
            code = st.selectbox("Resolution code", RESOLUTIONS, key=f"in_rc_{number}")
            notes = st.text_area("Resolution notes (required)", key=f"in_rn_{number}", height=70)
        if st.button("Apply", type="primary", key=f"in_apply_{number}"):
            if call(
                lambda: api.post(
                    f"/api/v1/incidents/{number}/transition",
                    {"to_status": target, "note": note or None, "resolution_code": code, "resolution_notes": notes},
                )
            ):
                st.rerun()
    with st.expander("Assign"):
        assignees = call(lambda: api.get("/api/v1/incidents/assignees")) or []
        who = st.selectbox(
            "Owner",
            [a["username"] for a in assignees],
            key=f"in_as_{number}",
            format_func=lambda u: next((f"{a['full_name']} ({u})" for a in assignees if a["username"] == u), u),
        )
        if st.button("Assign", key=f"in_asb_{number}"):
            if call(lambda: api.post(f"/api/v1/incidents/{number}/assign", {"assignee_username": who})):
                st.rerun()
    with st.expander("Add investigation note"):
        text = st.text_area("Note", key=f"in_note_{number}", height=90)
        internal = st.checkbox("Internal (hidden from partner users)", value=True, key=f"in_int_{number}")
        if st.button("Add note", key=f"in_nb_{number}", disabled=not text.strip()):
            if call(lambda: api.post(f"/api/v1/incidents/{number}/notes", {"note": text, "is_internal": internal})):
                st.rerun()
    with st.expander("Attach evidence / reference"):
        etype = st.selectbox(
            "Type",
            [
                "SQL_QUERY_RUN",
                "DQ_FINDING",
                "RECONCILIATION_RUN",
                "INGESTION_RUN",
                "DLQ_EVENT",
                "SCHEMA_DRIFT",
                "LOG_REFERENCE",
                "URL",
                "FILE_REFERENCE",
            ],
            key=f"in_et_{number}",
        )
        ref = st.text_input("Reference (id, path or URL)", key=f"in_er_{number}")
        title = st.text_input("Title", key=f"in_etl_{number}")
        if st.button("Attach", key=f"in_eb_{number}", disabled=not (ref and title)):
            if call(
                lambda: api.post(
                    f"/api/v1/incidents/{number}/evidence", {"evidence_type": etype, "reference": ref, "title": title}
                )
            ):
                st.rerun()
    with st.expander("Escalate"):
        reason = st.text_area("Reason (required)", key=f"in_esc_{number}", height=70)
        if st.button("Escalate", key=f"in_escb_{number}", disabled=len(reason.strip()) < 5):
            if call(lambda: api.post(f"/api/v1/incidents/{number}/escalate", {"reason": reason})):
                st.rerun()


def create() -> None:
    partner_user = (st.session_state.get("user") or {}).get("role") == "PARTNER_VIEWER"
    if not can("incidents:write") and not partner_user:
        st.info("Your role cannot create tickets.")
        return
    with st.form("in_create", border=True):
        title = st.text_input("Title")
        description = st.text_area("Description", height=140)
        c = st.columns(4)
        ttype = c[0].selectbox("Type", ["PARTNER_QUERY"] if partner_user else TYPES)
        category = c[1].selectbox("Category", CATEGORIES)
        severity = c[2].selectbox(
            "Severity",
            ["SEV1", "SEV2", "SEV3", "SEV4"],
            index=2,
            help="SEV1 data flow stopped / multi-facility integrity risk; SEV2 major degradation;"
            " SEV3 limited impact; SEV4 informational",
        )
        partner = c[3].selectbox("Partner", ["-", *partner_codes()], disabled=partner_user)
        c2 = st.columns(3)
        facility = c2[0].selectbox("Facility", ["-", *facility_codes(None if partner == "-" else partner)])
        assignees = [] if partner_user else (call(lambda: api.get("/api/v1/incidents/assignees")) or [])
        owner = c2[1].selectbox("Owner", ["-", *[a["username"] for a in assignees]], disabled=partner_user)
        impact = c2[2].text_input("Impact summary (incidents)")
        if st.form_submit_button("Create ticket", type="primary"):
            body = {
                "title": title,
                "description": description,
                "ticket_type": ttype,
                "category": category,
                "severity": severity,
                "partner_code": None if partner == "-" else partner,
                "facility_code": None if facility == "-" else facility,
                "assignee_username": None if owner == "-" else owner,
            }
            if ttype == "INCIDENT" and impact:
                body["incident"] = {"impact_summary": impact}
            result = call(lambda: api.post("/api/v1/incidents", body))
            if result:
                st.success(f"Created {result['ticket_number']} (response due {result['response_due_at'][:16]}).")
                st.session_state["in_open_ticket"] = result["ticket_number"]


def metrics() -> None:
    start, end = reference_period()
    data = call(
        lambda: api.get("/api/v1/incidents/metrics", start=(end - timedelta(days=29)).isoformat(), end=end.isoformat())
    )
    if not data:
        return
    st.caption("Last 30 days of tickets (by creation date). MTTR excludes time waiting for the partner.")
    c = st.columns(6)
    c[0].metric("Created", data["tickets_created"], border=True)
    c[1].metric("Resolved", data["tickets_resolved"], border=True)
    c[2].metric("MTTR", fmt_minutes(data["mttr_minutes"]), border=True)
    c[3].metric("First response", fmt_minutes(data["first_response_minutes"]), border=True)
    c[4].metric("Resolution SLA met", fmt_pct(data["resolution_sla_compliance_pct"]), border=True)
    c[5].metric("Response SLA met", fmt_pct(data["response_sla_compliance_pct"]), border=True)
    st.markdown("**Recurring incident fingerprints**")
    table(data["recurring_incidents"], key="in_recur")
    st.markdown("**Breaching or at risk now**")
    risky = call(lambda: api.get("/api/v1/incidents/sla-at-risk")) or []
    table(
        [
            {
                "ticket": t["ticket_number"],
                "title": t["title"],
                "severity": t["severity"],
                "status": t["status"],
                "SLA": badge(t["sla"]["resolution"], SLA_STATUS),
                "time left": fmt_minutes(t["sla"]["remaining_minutes"]),
            }
            for t in risky
        ],
        key="in_risky",
    )
    st.markdown("**SLA policies**")
    table(call(lambda: api.get("/api/v1/incidents/sla-policies")) or [], key="in_policies")
