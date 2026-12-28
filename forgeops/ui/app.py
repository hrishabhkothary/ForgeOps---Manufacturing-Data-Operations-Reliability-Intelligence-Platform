"""ForgeOps Streamlit application entry point.

Run:  streamlit run forgeops/ui/app.py   (the API must be running - see scripts/start.ps1)
Navigation is built from the signed-in user's permissions, so no role sees a page it
cannot use.
"""

from __future__ import annotations

import streamlit as st

from forgeops.ui import api, theme
from forgeops.ui.views import (
    audit,
    data_quality,
    explorer,
    incidents,
    integrations,
    knowledge,
    login,
    manufacturing,
    overview,
    rca,
    reconciliation,
    resolveiq,
    settings,
    sql_lab,
)

st.set_page_config(page_title="ForgeOps", page_icon="🏭", layout="wide", initial_sidebar_state="expanded")
st.markdown(theme.CSS, unsafe_allow_html=True)


def _sign_out() -> None:
    api.logout()
    for key in list(st.session_state.keys()):
        if key != "_http":
            del st.session_state[key]


def _page(fn, title: str, icon: str, path: str, *, default: bool = False) -> st.Page:
    return st.Page(fn, title=title, icon=icon, url_path=path, default=default)


if not st.session_state.get("token"):
    st.navigation([_page(login.render, "Sign in", ":material/login:", "login", default=True)], position="hidden").run()
else:
    user = st.session_state["user"]
    perms = set(user.get("permissions", []))
    catalog = {
        "Operations": [
            ("dashboard:read", overview.render, "Overview", ":material/dashboard:", "overview"),
            (
                "manufacturing:read",
                manufacturing.render,
                "Manufacturing Operations",
                ":material/factory:",
                "manufacturing",
            ),
            (
                "manufacturing:read",
                explorer.render,
                "Production Data Explorer",
                ":material/travel_explore:",
                "explorer",
            ),
        ],
        "PartnerSync": [
            ("partnersync:read", integrations.render, "Partner Integrations", ":material/hub:", "integrations"),
            (
                "reconciliation:read",
                reconciliation.render,
                "Data Reconciliation",
                ":material/balance:",
                "reconciliation",
            ),
        ],
        "Support": [
            ("incidents:read", incidents.render, "Incident Management", ":material/support_agent:", "incidents"),
            ("rca:read", rca.render, "Root Cause Analysis", ":material/troubleshoot:", "rca"),
            ("dq:read", data_quality.render, "Data Quality", ":material/rule:", "data-quality"),
        ],
        "Investigation": [
            ("sqllab:catalog", sql_lab.render, "SQL Investigation Lab", ":material/database:", "sql-lab"),
            ("resolveiq:use", resolveiq.render, "ResolveIQ AI Copilot", ":material/psychology:", "resolveiq"),
            ("kb:read", knowledge.render, "Knowledge Base", ":material/menu_book:", "knowledge"),
        ],
        "Administration": [
            ("audit:read", audit.render, "Audit Logs", ":material/policy:", "audit"),
            (None, settings.render, "System Settings", ":material/settings:", "settings"),
        ],
    }
    nav: dict[str, list[st.Page]] = {}
    first = True
    for section, entries in catalog.items():
        pages = []
        for perm, fn, title, icon, path in entries:
            if perm is None or perm in perms:
                pages.append(_page(fn, title, icon, path, default=first))
                first = False
        if pages:
            nav[section] = pages
    with st.sidebar:
        st.markdown(
            f"### 🏭 ForgeOps\n**{user['full_name']}**  \n`{user['role']}`"
            + (f" · partner **{user['partner_code']}**" if user.get("partner_code") else "")
        )
        st.button("Sign out", on_click=_sign_out, width="stretch", icon=":material/logout:")
        st.caption("Synthetic demonstration data. All organisations are fictional.")
    st.navigation(nav).run()
