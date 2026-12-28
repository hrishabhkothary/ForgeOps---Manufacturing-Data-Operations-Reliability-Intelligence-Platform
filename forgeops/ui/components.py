"""Reusable UI building blocks."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forgeops.ui import api
from forgeops.ui.theme import style_figure


def can(permission: str) -> bool:
    return permission in (st.session_state.get("user") or {}).get("permissions", [])


def is_admin() -> bool:
    return (st.session_state.get("user") or {}).get("role") == "ADMIN"


def header(title: str, subtitle: str) -> None:
    st.title(title)
    st.caption(subtitle)


def show_error(exc: Exception) -> None:
    if isinstance(exc, api.ApiError):
        extra = f" (request {exc.request_id})" if exc.request_id else ""
        st.error(f"{exc.message}{extra}")
        problems = exc.details.get("problems") if exc.details else None
        if problems:
            for p in problems:
                st.write(f"- {p if isinstance(p, str) else p.get('field', '') + ': ' + str(p.get('message'))}")
    else:
        st.error(f"Unexpected error: {exc}")


def call(fn: Callable[[], Any], *, spinner: str | None = None) -> Any | None:
    """Run an API call and render errors instead of raising. Returns None on failure."""
    try:
        if spinner:
            with st.spinner(spinner):
                return fn()
        return fn()
    except api.ApiError as exc:
        show_error(exc)
        return None


@st.cache_data(ttl=300, show_spinner=False)
def _reference(path: str, token: str) -> Any:  # token keys the cache per session
    return api.get(path)


def reference(path: str) -> list[dict[str, Any]]:
    try:
        return _reference(path, st.session_state.get("token", ""))
    except api.ApiError:
        return []


def partner_codes() -> list[str]:
    return [p["partner_code"] for p in reference("/api/v1/manufacturing/partners")]


def facility_codes(partner: str | None = None) -> list[str]:
    return [f["facility_code"] for f in reference("/api/v1/manufacturing/facilities")
            if not partner or f["partner_code"] == partner]


def reference_period() -> tuple[date, date]:
    """Dashboard default period from the API (ends at the data reference date)."""
    if "ref_period" not in st.session_state:
        data = call(lambda: api.get("/api/v1/sqllab/queries/SQL-01")) if can("sqllab:catalog") else None
        end = date.today() - timedelta(days=1)
        if data:
            for p in data.get("parameters", []):
                if p["name"] == "end_date" and p.get("default"):
                    end = date.fromisoformat(str(p["default"])[:10])
        st.session_state["ref_period"] = (end - timedelta(days=13), end)
    return st.session_state["ref_period"]


def filter_row(key: str, *, partner: bool = True, facility: bool = True, period: bool = True,
               days_default: int = 14) -> dict[str, Any]:
    """One filter row above the charts it scopes."""
    cols = st.columns([2.2, 1.2, 1.2, 3])
    out: dict[str, Any] = {}
    if period:
        start_default, end_default = reference_period()
        start_default = end_default - timedelta(days=days_default - 1)
        value = cols[0].date_input("Period", value=(start_default, end_default), key=f"{key}_period",
                                   help="Defaults to the 14 days ending at the data reference date")
        if isinstance(value, tuple) and len(value) == 2:
            out["start"], out["end"] = value
        else:
            out["start"], out["end"] = start_default, end_default
    if partner:
        options = ["All partners", *partner_codes()]
        choice = cols[1].selectbox("Partner", options, key=f"{key}_partner")
        out["partner_code"] = None if choice == "All partners" else choice
    if facility:
        options = ["All facilities", *facility_codes(out.get("partner_code"))]
        choice = cols[2].selectbox("Facility", options, key=f"{key}_facility")
        out["facility_code"] = None if choice == "All facilities" else choice
    return out


def table(data: list[dict[str, Any]] | pd.DataFrame, *, key: str, height: int | None = None,
          download: str | None = None, column_config: dict[str, Any] | None = None, selectable: bool = False):
    df = data if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    if df.empty:
        st.info("No rows match the current filters.")
        return None
    kwargs: dict[str, Any] = {"hide_index": True, "width": "stretch", "column_config": column_config or {}}
    if height:
        kwargs["height"] = height
    if selectable:
        kwargs.update(on_select="rerun", selection_mode="single-row", key=key)
        event = st.dataframe(df, **kwargs)
    else:
        st.dataframe(df, key=key, **kwargs)
        event = None
    if download:
        st.download_button("Download CSV", df.to_csv(index=False).encode("utf-8"), file_name=download,
                           mime="text/csv", key=f"{key}_dl")
    if event is not None and event.selection.rows:
        return df.iloc[event.selection.rows[0]].to_dict()
    return None


def chart(fig: go.Figure, data: list[dict[str, Any]] | pd.DataFrame, *, key: str, **style: Any) -> None:
    """A chart with its table-view twin (values stay readable without colour or hover)."""
    st.plotly_chart(style_figure(fig, **style), width="stretch", config={"displaylogo": False,
                                                                        "modeBarButtonsToRemove": ["lasso2d",
                                                                                                   "select2d"]},
                    key=key)
    with st.expander("Table view", expanded=False):
        table(data, key=f"{key}_table")


def kv(label: str, value: Any) -> None:
    st.markdown(f"<span class='fo-muted'>{label}</span><br><b>{value if value not in (None, '') else '-'}</b>",
                unsafe_allow_html=True)


def json_block(value: Any, *, expanded: bool = False, label: str = "Details") -> None:
    with st.expander(label, expanded=expanded):
        st.code(json.dumps(value, indent=2, default=str), language="json")


def empty_state(message: str, hint: str | None = None) -> None:
    st.info(message + (f"\n\n{hint}" if hint else ""))
