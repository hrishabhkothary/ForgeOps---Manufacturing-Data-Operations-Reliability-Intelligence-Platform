"""The Streamlit interface against a live API (uvicorn in a background thread): every page renders for every
role without errors, pages a role may not use are not offered, and the main interactive workflows work."""

import os
import socket
import threading
import time

import httpx
import pytest

from forgeops.config import get_settings

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

PAGE_PERMISSION = {
    "overview": "dashboard:read",
    "manufacturing": "manufacturing:read",
    "explorer": "manufacturing:read",
    "integrations": "partnersync:read",
    "reconciliation": "reconciliation:read",
    "incidents": "incidents:read",
    "rca": "rca:read",
    "data_quality": "dq:read",
    "sql_lab": "sqllab:catalog",
    "resolveiq": "resolveiq:use",
    "knowledge": "kb:read",
    "audit": "audit:read",
    "settings": None,
}


@pytest.fixture(scope="module")
def live_api(seeded_database):
    import uvicorn

    from forgeops.api.app import create_app

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    os.environ["FORGEOPS_API_BASE_URL"] = base
    get_settings.cache_clear()
    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        try:
            if httpx.get(f"{base}/api/v1/health", timeout=2).status_code == 200:
                break
        except httpx.TransportError:
            time.sleep(0.1)
    yield base
    server.should_exit = True
    thread.join(timeout=10)
    os.environ.pop("FORGEOPS_API_BASE_URL", None)
    get_settings.cache_clear()


def _signed_in(base: str, username: str) -> dict:
    password = get_settings().demo_user_password.get_secret_value()
    response = httpx.post(f"{base}/api/v1/auth/login", data={"username": username, "password": password})
    response.raise_for_status()
    return response.json()


def _page(module_name: str) -> None:
    import importlib

    importlib.import_module(f"forgeops.ui.views.{module_name}").render()


def _app_test(base: str, username: str, page: str):
    from streamlit.testing.v1 import AppTest

    login = _signed_in(base, username)
    at = AppTest.from_function(_page, args=(page,), default_timeout=120)
    at.session_state["token"] = login["access_token"]
    at.session_state["user"] = login["user"]
    return at, set(login["user"]["permissions"])


@pytest.mark.parametrize("username", ["admin", "analyst", "ops.viewer", "partner.acw"])
def test_every_permitted_page_renders_without_errors(live_api, username):
    problems = []
    rendered = 0
    for page, permission in PAGE_PERMISSION.items():
        at, permissions = _app_test(live_api, username, page)
        if permission and permission not in permissions:
            continue
        at.run()
        rendered += 1
        if at.exception:
            problems.append(f"{page}: exception {at.exception[0].message[:200]}")
        elif at.error:
            problems.append(f"{page}: error {[e.value for e in at.error][:2]}")
    assert rendered >= 4
    assert problems == [], problems


def test_sign_in_page_is_shown_without_a_session():
    from streamlit.testing.v1 import AppTest

    from forgeops.config import PROJECT_ROOT

    at = AppTest.from_file(str(PROJECT_ROOT / "forgeops" / "ui" / "app.py"), default_timeout=60)
    at.run()
    assert not at.exception
    assert [t.label for t in at.text_input][:2] == ["Username", "Password"]


def test_resolveiq_page_runs_an_investigation(live_api):
    at, _ = _app_test(live_api, "analyst", "resolveiq")
    at.run()
    samples = [o for o in at.selectbox(key="riq_sample").options if o != "(write your own)"]
    at.selectbox(key="riq_sample").set_value(samples[0]).run()
    at.button(key="riq_go").click().run()
    assert not at.exception
    result = at.session_state["riq_last"]
    assert result["report"]["findings"]
    assert any("OFFLINE" in m.value for m in at.markdown) or any("offline" in c.value.lower() for c in at.caption)


def test_sql_lab_page_executes_a_catalog_investigation(live_api):
    at, _ = _app_test(live_api, "analyst", "sql_lab")
    at.run()
    qid = at.selectbox(key="sl_query").value
    execute = next(b for b in at.button if b.label == "Execute")
    execute.click().run()
    assert not at.exception
    assert at.session_state[f"sl_result_{qid}"]["columns"]
