"""Shared test configuration.

Safety first: before any ForgeOps module touches the database, the tests switch every connection to the
*test* database (FORGEOPS_DB_TEST_NAME) and refuse to run if it is the same as the main database. The
integration fixtures reset that test database and load the small demo profile once per test session.
ResolveIQ is forced into offline mode so no test can call a paid API.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

os.environ["FORGEOPS_ENV"] = "test"
os.environ["FORGEOPS_LLM_PROVIDER"] = "offline"
os.environ["FORGEOPS_SCHEDULER_ENABLED"] = "false"
os.environ.pop("ANTHROPIC_API_KEY", None)

from forgeops.config import get_settings  # noqa: E402

get_settings.cache_clear()
_settings = get_settings()
TEST_DB = _settings.db_test_name
if _settings.db_name == TEST_DB and os.environ.get("FORGEOPS_DB_NAME") != TEST_DB:
    raise pytest.UsageError(
        "FORGEOPS_DB_TEST_NAME equals FORGEOPS_DB_NAME - refusing to run tests against the main database"
    )
os.environ["FORGEOPS_DB_NAME"] = TEST_DB
get_settings.cache_clear()

# Fixed dataset: the same seed and anchor date always produce the same data.
TEST_ANCHOR_DATE = "2026-11-30"
TEST_SEED = 42
DEMO_USERS = ("admin", "analyst", "analyst2", "ops.viewer", "partner.acw", "partner.nds")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Run unit -> integration -> e2e whatever the invocation: the end-to-end journey resolves the
    demonstration scenarios that some integration tests read in their seeded (unresolved) state."""
    rank = {"unit": 0, "integration": 1, "e2e": 2}

    def key(item: pytest.Item) -> int:
        parts = item.path.parts
        return next((r for name, r in rank.items() if name in parts), 1)

    items.sort(key=key)  # stable sort: file and test order are kept within each group


@pytest.fixture(scope="session")
def seeded_database() -> Iterator[dict[str, Any]]:
    """Reset the TEST database to an empty schema and load the small demo profile (once per session)."""
    from forgeops.db.migrate import reset_schema
    from forgeops.db.session import dispose_engines
    from forgeops.seed.loader import seed_database

    assert get_settings().db_name == TEST_DB  # never the main database
    reset_schema(TEST_DB)
    summary = seed_database(profile="small", seed=TEST_SEED, anchor_date=TEST_ANCHOR_DATE)
    assert summary["status"] == "seeded", summary
    yield summary
    dispose_engines()


class ApiClient:
    """TestClient wrapper that signs in demo users once and caches their bearer tokens."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self._tokens: dict[str, str] = {}

    def token(self, username: str) -> str:
        if username not in self._tokens:
            password = get_settings().demo_user_password.get_secret_value()
            response = self.client.post("/api/v1/auth/login", data={"username": username, "password": password})
            assert response.status_code == 200, response.text
            self._tokens[username] = response.json()["access_token"]
        return self._tokens[username]

    def headers(self, username: str | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(username)}"} if username else {}

    def request(self, method: str, path: str, *, user: str | None = "analyst", **kwargs: Any) -> Any:
        headers = {**self.headers(user), **kwargs.pop("headers", {})}
        return self.client.request(method, path, headers=headers, **kwargs)

    def get(self, path: str, *, user: str | None = "analyst", **kwargs: Any) -> Any:
        return self.request("GET", path, user=user, **kwargs)

    def post(self, path: str, *, user: str | None = "analyst", **kwargs: Any) -> Any:
        return self.request("POST", path, user=user, **kwargs)

    def put(self, path: str, *, user: str | None = "analyst", **kwargs: Any) -> Any:
        return self.request("PUT", path, user=user, **kwargs)

    def patch(self, path: str, *, user: str | None = "analyst", **kwargs: Any) -> Any:
        return self.request("PATCH", path, user=user, **kwargs)

    def forget(self, username: str) -> None:
        self._tokens.pop(username, None)


@pytest.fixture(scope="session")
def api(seeded_database: dict[str, Any]) -> Iterator[ApiClient]:
    from fastapi.testclient import TestClient

    from forgeops.api.app import create_app

    with TestClient(create_app(), raise_server_exceptions=False) as client:
        yield ApiClient(client)


@pytest.fixture()
def ro_session(seeded_database: dict[str, Any]) -> Iterator[Any]:
    from forgeops.db.session import readonly_session

    with readonly_session() as session:
        yield session


@pytest.fixture()
def app_session(seeded_database: dict[str, Any]) -> Iterator[Any]:
    """App-role session; the test decides whether to commit."""
    from forgeops.db.session import app_session as factory

    with factory() as session:
        yield session
        session.rollback()


@pytest.fixture(autouse=True)
def _reset_partner_simulator() -> Iterator[None]:
    """Failure injection on the simulated partner API is process-wide state: never leak it between tests."""
    yield
    from forgeops.partnersync.simulator import reset_simulator_state

    reset_simulator_state()


@pytest.fixture(scope="session")
def scenario(seeded_database: dict[str, Any]) -> dict[str, Any]:
    """Facts recorded by the seeder about the demonstration scenarios (ticket numbers, run ids, ...)."""
    return {"tickets": seeded_database["scenario_tickets"], **seeded_database["facts"]}
