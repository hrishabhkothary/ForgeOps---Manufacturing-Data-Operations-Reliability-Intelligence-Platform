"""ResolveIQ AI Copilot: evidence-backed investigations (offline engine or live LLM)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, header, json_block, table

CONFIDENCE = {"CONFIRMED": "✅ Confirmed", "LIKELY": "🟢 Likely", "POSSIBLE": "🟡 Possible"}
HYPOTHESIS = {"SUSPECTED": "🔎 Suspected", "NEEDS_VERIFICATION": "❓ Needs verification", "RULED_OUT": "✖ Ruled out"}


def render() -> None:
    header(
        "ResolveIQ AI Copilot",
        "Describe a problem; ResolveIQ gathers evidence with approved, read-only tools "
        "and returns findings, hypotheses, recommendations, an RCA draft and a "
        "stakeholder update. It cannot change data.",
    )
    status = call(lambda: api.get("/api/v1/resolveiq/status")) or {}
    if status.get("live_available"):
        st.markdown(
            f"<div class='fo-banner live'>🟢 <b>Live provider:</b> Anthropic, model "
            f"<code>{status['model']}</code> (effort {status['effort']}). {status['credential_note']} "
            f"Fallback to offline engine on failure: {status['fallback_to_offline']}.</div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f"<div class='fo-banner offline'>⚙️ <b>Offline demonstration engine</b> - deterministic rules over "
            f"real tool results; <b>no language model is used</b>. {status.get('credential_note', '')} "
            "Configure FORGEOPS_LLM_PROVIDER=anthropic to enable live AI (see docs/09).</div>",
            unsafe_allow_html=True,
        )
    tab_new, tab_history = st.tabs(["Investigate", "History"])
    with tab_new:
        new_investigation(status)
    with tab_history:
        rows = call(lambda: api.get("/api/v1/resolveiq/investigations", limit=50)) or []
        selected = table(rows, key="riq_hist", selectable=True, height=320)
        if selected:
            data = call(lambda: api.get(f"/api/v1/resolveiq/investigations/{selected['investigation_uid']}"))
            if data:
                show_report(data)


def new_investigation(status: dict) -> None:
    samples = call(lambda: api.get("/api/v1/resolveiq/sample-questions")) or []
    pick = st.selectbox("Sample questions", ["(write your own)", *samples], key="riq_sample")
    question = st.text_area(
        "What should ResolveIQ investigate?",
        value="" if pick == "(write your own)" else pick,
        height=110,
        key=f"riq_q_{hash(pick)}",
    )
    c = st.columns([1.2, 1, 2])
    ticket = c[0].text_input("Link ticket (optional)", placeholder="FOPS-INC-001050", key="riq_ticket")
    modes = ["auto", "offline"] + (["live"] if status.get("live_available") else [])
    mode = c[1].selectbox(
        "Engine", modes, key="riq_mode", help="auto = the configured provider; offline = deterministic engine"
    )
    if c[2].button("Investigate", type="primary", disabled=len(question.strip()) < 10, key="riq_go"):
        result = call(
            lambda: api.post(
                "/api/v1/resolveiq/investigations",
                {"question": question, "ticket_number": ticket.strip().upper() or None, "mode": mode},
            ),
            spinner="Gathering evidence with approved tools...",
        )
        if result:
            st.session_state["riq_last"] = result
    if st.session_state.get("riq_last"):
        show_report(st.session_state["riq_last"])


def show_report(data: dict) -> None:
    r = data["report"] or {}
    st.divider()
    mode = r.get("mode", data["mode"])
    label = {
        "LIVE": f"🟢 LIVE model ({r.get('model') or data.get('model')})",
        "OFFLINE": "⚙️ OFFLINE deterministic engine (no LLM)",
        "OFFLINE_FALLBACK": "⚠️ OFFLINE engine used because the live provider failed",
    }.get(mode, mode)
    st.markdown(f"### {data['investigation_uid']} · {label}")
    st.caption(
        f"Requested by {data['requested_by']} · {len(data['tool_calls'])} tool call(s) · "
        f"ticket {data.get('ticket_number') or '-'}"
        + (
            f" · tokens in/out {data['usage'].get('input_tokens')}/{data['usage'].get('output_tokens')}"
            if data.get("usage")
            else ""
        )
    )
    for w in r.get("warnings", []):
        st.warning(w)
    st.markdown(f"**Summary.** {r.get('summary', '')}")
    if r.get("understanding"):
        st.caption(r["understanding"])
    st.markdown("#### Findings (observed facts, each with evidence)")
    if r.get("findings"):
        for f in r["findings"]:
            refs = " ".join(f"<span class='fo-ref'>{x}</span>" for x in f["evidence_refs"])
            st.markdown(
                f"- {CONFIDENCE.get(f['confidence'], f['confidence'])} - {f['statement']} {refs}",
                unsafe_allow_html=True,
            )
    else:
        st.caption("No findings supported by evidence.")
    if r.get("hypotheses"):
        st.markdown("#### Hypotheses (explanations still to verify)")
        for h in r["hypotheses"]:
            refs = " ".join(f"<span class='fo-ref'>{x}</span>" for x in h.get("supporting_refs", []))
            steps = "; ".join(h.get("verification_steps", []))
            st.markdown(
                f"- {HYPOTHESIS.get(h['status'], h['status'])} - {h['statement']} {refs}"
                + (f"<br><span class='fo-muted'>Verify: {steps}</span>" if steps else ""),
                unsafe_allow_html=True,
            )
    st.markdown("#### Root cause assessment")
    st.info(r.get("root_cause_assessment") or "-")
    if r.get("recommendations"):
        st.markdown("#### Recommendations (proposed actions - ResolveIQ does not execute them)")
        for rec in r["recommendations"]:
            flag = "🔐 **Requires human approval** - " if rec.get("requires_human_approval") else ""
            st.markdown(
                f"- {flag}{rec['action']}"
                + (f"<br><span class='fo-muted'>{rec['rationale']}</span>" if rec.get("rationale") else ""),
                unsafe_allow_html=True,
            )
    c1, c2 = st.columns(2)
    with c1:
        if r.get("similar_incidents"):
            st.markdown("**Similar incidents**")
            table(
                [
                    {k: t.get(k) for k in ("ticket_number", "title", "status", "resolution_notes")}
                    for t in r["similar_incidents"]
                ],
                key=f"riq_sim_{data['investigation_uid']}",
            )
        if r.get("runbooks"):
            st.markdown("**Relevant runbooks**")
            for b in r["runbooks"]:
                st.markdown(f"- {b['title']} (`{b['slug']}`)")
    with c2:
        if r.get("injection_flags"):
            st.markdown("**Prompt-injection flags (ignored)**")
            table(r["injection_flags"], key=f"riq_flags_{data['investigation_uid']}")
    st.markdown("#### Evidence (tool calls)")
    calls = pd.DataFrame(
        [
            {
                "ref": c["evidence_ref"],
                "tool": c["tool"],
                "status": c["status"],
                "ms": c["duration_ms"],
                "summary": c["summary"],
            }
            for c in data["tool_calls"]
        ]
    )
    table(calls, key=f"riq_calls_{data['investigation_uid']}")
    with st.expander("Tool call arguments and raw results"):
        for c in data["tool_calls"]:
            st.markdown(f"**{c['evidence_ref']} · {c['tool']}** `{c['arguments']}`")
            json_block(c["result"], label=f"{c['evidence_ref']} result")
    st.markdown("#### Stakeholder update (draft - not sent)")
    st.text_area(
        "Copy and adapt", r.get("stakeholder_update", ""), height=180, key=f"riq_upd_{data['investigation_uid']}"
    )
    if r.get("rca_draft"):
        with st.expander("RCA draft (preview)"):
            st.json(r["rca_draft"])
    actions(data)
    if r.get("disclaimer"):
        st.caption(r["disclaimer"])


def actions(data: dict) -> None:
    uid = data["investigation_uid"]
    ticket = data.get("ticket_number")
    with st.container(border=True):
        st.markdown("**Human actions** (performed by you, with your permissions, and audited)")
        target = st.text_input("Ticket", value=ticket or "", key=f"riq_target_{uid}").strip().upper()
        c = st.columns(2)
        confirm = c[0].checkbox("I reviewed the draft and want to save it as an RCA DRAFT", key=f"riq_conf_{uid}")
        if c[0].button(
            "Save RCA draft to ticket", disabled=not (confirm and target and can("rca:write")), key=f"riq_save_{uid}"
        ):
            result = call(
                lambda: api.post(
                    f"/api/v1/resolveiq/investigations/{uid}/save-rca-draft", {"ticket_number": target, "confirm": True}
                )
            )
            if result:
                st.success(f"Saved as RCA {result['rca_status']} v{result['version']} on {result['ticket_number']}.")
        if c[1].button(
            "Attach investigation to ticket as evidence",
            disabled=not (target and can("incidents:write")),
            key=f"riq_attach_{uid}",
        ):
            result = call(lambda: api.post(f"/api/v1/resolveiq/investigations/{uid}/attach", {"ticket_number": target}))
            if result:
                st.success(f"Attached {uid} to {result['ticket_number']}.")
