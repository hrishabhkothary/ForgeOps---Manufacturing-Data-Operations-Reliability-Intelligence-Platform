"""Sign-in page."""

from __future__ import annotations

import streamlit as st

from forgeops.config import get_settings
from forgeops.ui import api


def render() -> None:
    left, mid, right = st.columns([1, 1.3, 1])
    with mid:
        st.markdown("## 🏭 ForgeOps")
        st.caption("Enterprise Manufacturing Data Operations & Reliability Intelligence Platform")
        if msg := st.session_state.pop("session_message", None):
            st.warning(msg)
        with st.form("login", border=True):
            username = st.text_input("Username", placeholder="e.g. analyst")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            if not username or not password:
                st.error("Enter your username and password.")
            else:
                try:
                    result = api.login(username, password)
                    st.session_state["token"] = result["access_token"]
                    st.session_state["user"] = result["user"]
                    st.rerun()
                except api.ApiError as exc:
                    st.error(exc.message)
        settings = get_settings()
        if not settings.is_production:
            with st.expander("Demo accounts (development only)"):
                st.markdown(
                    "| Username | Role |\n|---|---|\n| `admin` | Administrator |\n| `analyst` | Technical Analyst |\n"
                    "| `analyst2`, `analyst3` | Technical Analyst |\n| `ops.viewer` | Operations Viewer |\n"
                    "| `partner.acw` | Partner Viewer (Altamira) |\n| `partner.nds` | Partner Viewer (Nordhavn) |\n\n"
                    "The password is the value of `FORGEOPS_DEMO_USER_PASSWORD` in your `.env` "
                    "(default documented in docs/12)."
                )
        st.caption(f"API: {api.base_url()}")
