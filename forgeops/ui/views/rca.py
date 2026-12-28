"""Root Cause Analysis: structured RCA editor, review/approval workflow and report export."""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, header, is_admin

VERIFICATION = ["CONFIRMED", "SUSPECTED", "NEEDS_VERIFICATION"]
RC_STATUS = ["CONFIRMED", "SUSPECTED", "UNRESOLVED"]
RC_CATEGORY = [
    "PARTNER_CHANGE",
    "INFRASTRUCTURE",
    "CONFIGURATION",
    "DATA_ENTRY",
    "SOFTWARE_DEFECT",
    "PROCESS_GAP",
    "UNKNOWN",
]


def render() -> None:
    header(
        "Root Cause Analysis",
        "Document what happened, the evidence, what is confirmed versus suspected, the "
        "resolution and the preventive actions.",
    )
    tickets = call(lambda: api.get("/api/v1/incidents", ticket_type=["INCIDENT"], limit=300)) or {"items": []}
    options = [t["ticket_number"] for t in tickets["items"]]
    if not options:
        st.info("No incidents available.")
        return
    labels = {t["ticket_number"]: f"{t['ticket_number']} · {t['status']} · {t['title'][:70]}" for t in tickets["items"]}
    default = st.session_state.get("in_open_ticket")
    number = st.selectbox(
        "Incident",
        options,
        index=options.index(default) if default in options else 0,
        format_func=lambda n: labels[n],
        key="rca_ticket",
    )
    data = call(lambda: api.get(f"/api/v1/incidents/{number}/rca"))
    if data is None:
        return
    rca = data.get("rca")
    doc = rca["document"] if rca else data["template"]
    status = rca["status"] if rca else "not started"
    st.markdown(
        f"**RCA status:** `{status}`"
        + (
            f" · version {rca['version']} · author {rca['author_name']}"
            + (" (ResolveIQ draft, human-edited)" if rca["authored_by"] == "RESOLVEIQ_DRAFT" else "")
            if rca
            else ""
        )
    )
    if rca and data.get("approval_problems"):
        with st.expander(f"⚠️ {len(data['approval_problems'])} item(s) block approval", expanded=False):
            for p in data["approval_problems"]:
                st.write(f"- {p}")
    editable = can("rca:write") and status in ("not started", "DRAFT")
    with st.form(f"rca_form_{number}", border=False):
        summary = st.text_area("1. Incident summary", doc["incident_summary"], height=90, disabled=not editable)
        impact = st.text_area(
            "2. Business and operational impact", doc["business_impact"], height=70, disabled=not editable
        )
        observations = st.text_area(
            "3. Initial observations", doc["initial_observations"], height=70, disabled=not editable
        )
        st.markdown("**4. Investigation timeline (UTC)**")
        timeline = st.data_editor(
            pd.DataFrame(doc["timeline"] or [], columns=["at", "description", "source"]),
            num_rows="dynamic",
            width="stretch",
            key=f"rca_tl_{number}",
            disabled=not editable,
        )
        st.markdown("**5. Evidence collected**")
        evidence = st.data_editor(
            pd.DataFrame(doc["evidence"] or [], columns=["ref", "description", "link"]),
            num_rows="dynamic",
            width="stretch",
            key=f"rca_ev_{number}",
            disabled=not editable,
        )
        st.markdown("**6. SQL queries executed**")
        sql = st.data_editor(
            pd.DataFrame(
                doc["sql_queries"] or [], columns=["label", "query_id", "run_uid", "purpose", "result_summary", "sql"]
            ),
            num_rows="dynamic",
            width="stretch",
            key=f"rca_sql_{number}",
            disabled=not editable,
        )
        st.markdown("**7. Findings** - mark each as confirmed, suspected or still requiring verification")
        findings_df = pd.DataFrame(
            [{**f, "evidence_refs": ", ".join(f.get("evidence_refs", []))} for f in doc["findings"]] or [],
            columns=["statement", "verification", "evidence_refs"],
        )
        findings = st.data_editor(
            findings_df,
            num_rows="dynamic",
            width="stretch",
            key=f"rca_f_{number}",
            disabled=not editable,
            column_config={
                "verification": st.column_config.SelectboxColumn(options=VERIFICATION, required=True),
                "evidence_refs": st.column_config.TextColumn(help="Comma-separated refs"),
            },
        )
        c = st.columns([3, 1, 1])
        root = c[0].text_area("8. Root cause", doc["root_cause"], height=90, disabled=not editable)
        rc_status = c[1].selectbox(
            "Root cause status", RC_STATUS, index=RC_STATUS.index(doc["root_cause_status"]), disabled=not editable
        )
        rc_cat = c[2].selectbox(
            "Category", RC_CATEGORY, index=RC_CATEGORY.index(doc["root_cause_category"]), disabled=not editable
        )
        resolution = st.text_area("9. Resolution", doc["resolution"], height=70, disabled=not editable)
        st.markdown("**10. Preventive actions**")
        actions = st.data_editor(
            pd.DataFrame(doc["preventive_actions"] or [], columns=["action", "owner", "due_date", "status"]),
            num_rows="dynamic",
            width="stretch",
            key=f"rca_pa_{number}",
            disabled=not editable,
            column_config={
                "status": st.column_config.SelectboxColumn(options=["OPEN", "IN_PROGRESS", "DONE"], required=True)
            },
        )
        save = st.form_submit_button("Save draft", type="primary", disabled=not editable)
    if save:
        body = {
            "incident_summary": summary,
            "business_impact": impact,
            "initial_observations": observations,
            "timeline": [
                _clean({**r, "at": _ts(r.get("at"))}) for r in timeline.to_dict("records") if r.get("description")
            ],
            "evidence": [_clean(r) for r in evidence.to_dict("records") if r.get("ref")],
            "sql_queries": [_clean(r) for r in sql.to_dict("records") if r.get("label")],
            "findings": [
                {
                    "statement": r["statement"],
                    "verification": r.get("verification") or "NEEDS_VERIFICATION",
                    "evidence_refs": [x.strip() for x in str(r.get("evidence_refs") or "").split(",") if x.strip()],
                }
                for r in findings.to_dict("records")
                if r.get("statement")
            ],
            "root_cause": root,
            "root_cause_status": rc_status,
            "root_cause_category": rc_cat,
            "resolution": resolution,
            "preventive_actions": [_clean(r) for r in actions.to_dict("records") if r.get("action")],
        }
        if call(lambda: api.put(f"/api/v1/incidents/{number}/rca", body)):
            st.success("RCA saved.")
            st.rerun()
    if rca:
        workflow(number, rca["status"])
        report = call(lambda: api.request("GET", f"/api/v1/incidents/{number}/rca/report.md"))
        if report:
            with st.expander("Report preview (Markdown)"):
                st.markdown(report)
            st.download_button(
                "Download RCA report (.md)", report.encode("utf-8"), file_name=f"RCA_{number}.md", mime="text/markdown"
            )


def workflow(number: str, status: str) -> None:
    c = st.columns(3)
    if status == "DRAFT" and can("rca:write"):
        if c[0].button("Submit for review", key="rca_review"):
            if call(lambda: api.post(f"/api/v1/incidents/{number}/rca/status", {"status": "IN_REVIEW"})):
                st.rerun()
    if status == "IN_REVIEW":
        if is_admin() and c[0].button("Approve RCA", type="primary", key="rca_approve"):
            if call(lambda: api.post(f"/api/v1/incidents/{number}/rca/status", {"status": "APPROVED"})):
                st.rerun()
        if can("rca:write") and c[1].button("Return to draft", key="rca_back"):
            if call(lambda: api.post(f"/api/v1/incidents/{number}/rca/status", {"status": "DRAFT"})):
                st.rerun()
        if not is_admin():
            c[2].caption("Approval requires an administrator (separation of duties).")
    if status == "APPROVED" and is_admin() and c[0].button("Re-open for revision", key="rca_reopen"):
        if call(lambda: api.post(f"/api/v1/incidents/{number}/rca/status", {"status": "DRAFT"})):
            st.rerun()


def _clean(row: dict) -> dict:
    return {k: (None if (isinstance(v, float) and pd.isna(v)) or v == "" else v) for k, v in row.items()}


def _ts(value) -> str:
    if value in (None, "") or (isinstance(value, float) and pd.isna(value)):
        return datetime.now(UTC).isoformat()
    return str(value)
