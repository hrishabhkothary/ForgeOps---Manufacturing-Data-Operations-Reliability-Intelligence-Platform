"""Thin HTTP client for the ForgeOps API, bound to the signed-in Streamlit session."""

from __future__ import annotations

import contextlib
from typing import Any

import httpx
import streamlit as st

from forgeops.config import get_settings

CLIENT_HEADER = {"X-ForgeOps-Client": "streamlit-ui"}


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, details: dict[str, Any] | None = None, request_id: str | None = None
    ):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.details = details or {}
        self.request_id = request_id


def base_url() -> str:
    return get_settings().api_base_url.rstrip("/")


def _client() -> httpx.Client:
    if "_http" not in st.session_state:
        st.session_state["_http"] = httpx.Client(
            base_url=base_url(), timeout=httpx.Timeout(120.0, connect=5.0), headers=CLIENT_HEADER
        )
    return st.session_state["_http"]


def _headers() -> dict[str, str]:
    token = st.session_state.get("token")
    return {"Authorization": f"Bearer {token}"} if token else {}


def _handle(response: httpx.Response) -> Any:
    if response.status_code == 401 and st.session_state.get("token"):
        for key in ("token", "user"):
            st.session_state.pop(key, None)
        st.session_state["session_message"] = "Your session ended. Please sign in again."
        st.rerun()
    if response.status_code >= 400:
        try:
            err = response.json().get("error", {})
        except ValueError:
            err = {}
        raise ApiError(
            response.status_code,
            err.get("code", "http_error"),
            err.get("message", f"Request failed ({response.status_code})"),
            err.get("details"),
            err.get("request_id"),
        )
    if response.headers.get("content-type", "").startswith("application/json"):
        return response.json()
    return response.text


def request(method: str, path: str, **kwargs: Any) -> Any:
    try:
        response = _client().request(method, path, headers=_headers(), **kwargs)
    except httpx.ConnectError as exc:
        raise ApiError(
            0,
            "api_unreachable",
            f"Cannot reach the ForgeOps API at {base_url()}. Start it with "
            r".\scripts\start.ps1 (or: uvicorn forgeops.api.app:app).",
        ) from exc
    except httpx.TimeoutException as exc:
        raise ApiError(0, "timeout", "The API did not respond in time.") from exc
    return _handle(response)


def get(path: str, **params: Any) -> Any:
    return request("GET", path, params={k: v for k, v in params.items() if v not in (None, "", [])})


def post(path: str, json: Any = None, **kwargs: Any) -> Any:
    return request("POST", path, json=json, **kwargs)


def put(path: str, json: Any = None) -> Any:
    return request("PUT", path, json=json)


def patch(path: str, json: Any = None) -> Any:
    return request("PATCH", path, json=json)


def login(username: str, password: str) -> dict[str, Any]:
    try:
        response = _client().post("/api/v1/auth/login", data={"username": username, "password": password})
    except httpx.ConnectError as exc:
        raise ApiError(
            0,
            "api_unreachable",
            f"Cannot reach the ForgeOps API at {base_url()}. Start the backend "
            r"first: .\scripts\start.ps1",
        ) from exc
    return _handle(response)


def logout() -> None:
    with contextlib.suppress(ApiError):  # the local session is cleared either way
        request("POST", "/api/v1/auth/logout")
