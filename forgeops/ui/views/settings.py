"""System Settings: profile, system information, SLA policies, users, rules, AI provider."""

from __future__ import annotations

import streamlit as st

from forgeops.ui import api
from forgeops.ui.components import call, can, header, is_admin, partner_codes, table


def render() -> None:
    header(
        "System Settings",
        "Your profile and permissions; administrators also manage users, SLA policies and "
        "view system configuration (secrets are never displayed).",
    )
    names = ["My profile", "AI provider"] + (["System", "SLA policies", "Users", "Roles"] if is_admin() else [])
    tabs = st.tabs(names)
    with tabs[0]:
        me = call(lambda: api.get("/api/v1/auth/me"))
        if me:
            st.markdown(f"**{me['full_name']}** (`{me['username']}`) · {me['email']} · role **{me['role']}**")
            st.caption(me["role_description"])
            st.markdown("**Permissions:** " + " ".join(f"`{p}`" for p in me["permissions"]))
    with tabs[1]:
        if can("resolveiq:use"):
            st.json(call(lambda: api.get("/api/v1/resolveiq/status")) or {})
            st.caption(
                "Change the provider in .env (FORGEOPS_LLM_PROVIDER, FORGEOPS_ANTHROPIC_MODEL) and restart the "
                "API. API keys are read from the environment only and are never shown here."
            )
        else:
            st.info("Your role does not use ResolveIQ.")
    if not is_admin():
        return
    with tabs[2]:
        info = call(lambda: api.get("/api/v1/admin/system"))
        if info:
            c = st.columns(4)
            c[0].metric("ForgeOps", info["version"], border=True)
            c[1].metric("PostgreSQL", info["postgresql"], border=True)
            c[2].metric("Schema revision", info["schema_revision"], border=True)
            c[3].metric(
                "Seed", f"{info['seed']['profile']} / {info['seed']['seed']}" if info["seed"] else "none", border=True
            )
            if info["configuration_problems"]:
                for p in info["configuration_problems"]:
                    st.error(p)
            st.markdown("**Data volumes**")
            table([{"table": k, "rows": v} for k, v in info["volumes"].items()], key="st_vol")
            st.markdown("**Configuration (masked)**")
            st.json(info["configuration"])
    with tabs[3]:
        policies = call(lambda: api.get("/api/v1/incidents/sla-policies")) or []
        for p in policies:
            with st.form(f"sla_{p['severity']}", border=True):
                st.markdown(
                    f"**{p['severity']} - {p['name']}**  \n<span class='fo-muted'>{p['description']}</span>",
                    unsafe_allow_html=True,
                )
                c = st.columns(3)
                resp = c[0].number_input("Response (min)", 1, 43200, int(p["response_minutes"]))
                res = c[1].number_input("Resolution (min)", 2, 129600, int(p["resolution_minutes"]))
                esc = c[2].number_input("Escalate after (min)", 1, 129600, int(p["escalation_after_minutes"]))
                if st.form_submit_button("Save"):
                    out = call(
                        lambda p=p, resp=resp, res=res, esc=esc: api.put(
                            f"/api/v1/admin/sla-policies/{p['severity']}",
                            {
                                "response_minutes": int(resp),
                                "resolution_minutes": int(res),
                                "escalation_after_minutes": int(esc),
                            },
                        )
                    )
                    if out:
                        st.success(out["note"])
    with tabs[4]:
        users = call(lambda: api.get("/api/v1/admin/users")) or []
        table([{k: v for k, v in u.items() if k != "permissions"} for u in users], key="st_users")
        with st.form("st_new_user", border=True):
            st.markdown("**Create user**")
            c = st.columns(3)
            username = c[0].text_input("Username (lower case)")
            full_name = c[1].text_input("Full name")
            email = c[2].text_input("E-mail")
            c2 = st.columns(3)
            role = c2[0].selectbox("Role", ["TECHNICAL_ANALYST", "OPERATIONS_VIEWER", "PARTNER_VIEWER", "ADMIN"])
            partner = c2[1].selectbox("Partner (partner viewers)", ["-", *partner_codes()])
            password = c2[2].text_input(
                "Initial password", type="password", help="12+ characters, three of: lower, upper, digit, symbol"
            )
            if st.form_submit_button("Create"):
                out = call(
                    lambda: api.post(
                        "/api/v1/admin/users",
                        {
                            "username": username,
                            "full_name": full_name,
                            "email": email,
                            "role": role,
                            "password": password,
                            "partner_code": None if partner == "-" else partner,
                        },
                    )
                )
                if out:
                    st.success(f"User {out['username']} created.")
        with st.form("st_upd_user", border=True):
            st.markdown("**Update user**")
            c = st.columns(4)
            who = c[0].selectbox("User", [u["username"] for u in users if not u["is_service_account"]])
            active = c[1].selectbox("Active", ["(unchanged)", "active", "inactive"])
            unlock = c[2].checkbox("Unlock account")
            new_pw = c[3].text_input("New password", type="password")
            if st.form_submit_button("Update"):
                body = {
                    "unlock": unlock,
                    "password": new_pw or None,
                    "is_active": None if active == "(unchanged)" else active == "active",
                }
                if call(lambda: api.patch(f"/api/v1/admin/users/{who}", body)):
                    st.success("Updated.")
    with tabs[5]:
        table(call(lambda: api.get("/api/v1/admin/roles")) or [], key="st_roles")
