"""Shared fixtures. Owner: orchestrator. Core tests run with plugins=[] (immune to plugins).

Fixtures: clock (FakeClock, Monday 02/03/2026 07:00), gateway (FakeGateway), app,
client (in-process HTTP), admin_token, make_user(role) -> (user_json, token),
outbox(**filters) -> list[Mail],
app_plugins ([]) and app_config (None): override these two fixtures in a test module or
  tests/plugins/<name>/conftest.py to build `app` (and so client, make_user, outbox) with
  plugins or config overrides,
@pytest.mark.plugin_config(<name>={...}): one test's app gets config["plugin_config"] deep-merged
  over app_config (dicts merge key by key, lists and values are replaced),
book(client, token, room_id="A101", date="02/03/2026", start="09:00", end="10:00")
  -> booking json (asserts 201; A101 has 2 seats, so a student's booking starts held).
pytest.ini uses --import-mode=importlib: test files cannot import each other; share
helpers as fixtures here.
Option --shuffle-seed=N runs tests in a seeded random order.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import pytest

from roombook.core.clock import FakeClock
from roombook.core.models import Mail
from roombook.core.registry import App
from roombook.payments.gateway import FakeGateway
from roombook.web.testclient import Client

START = datetime(2026, 3, 2, 7, 0)  # a Monday, before opening hours


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--shuffle-seed", default=None, help="run tests in a seeded random order")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "plugin_config(**by_plugin): per-test plugin config override")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    seed = config.getoption("--shuffle-seed")
    if seed is not None:
        random.Random(int(seed)).shuffle(items)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(START)


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def app_plugins() -> list[str]:
    return []


@pytest.fixture
def app_config() -> dict[str, Any] | None:
    return None


@pytest.fixture
def app(
    request: pytest.FixtureRequest, clock: FakeClock, gateway: FakeGateway, app_plugins: list[str],
    app_config: dict[str, Any] | None,
) -> Iterator[App]:
    from roombook.core.config import deep_merge
    from roombook.web.app import create_app

    if marker := request.node.get_closest_marker("plugin_config"):
        app_config = deep_merge(app_config or {}, {"plugin_config": marker.kwargs})
    application = create_app(":memory:", clock, gateway, plugins=app_plugins, config=app_config)
    yield application
    application.close()


@pytest.fixture
def book() -> Callable[..., dict[str, Any]]:
    def _book(
        client: Client,
        token: str,
        room_id: str = "A101",
        date: str = "02/03/2026",
        start: str = "09:00",
        end: str = "10:00",
    ) -> dict[str, Any]:
        body = {"room_id": room_id, "date": date, "start": start, "end": end}
        resp = client.post("/bookings", body, token=token)
        assert resp.status == 201, resp.body
        return resp.json

    return _book


@pytest.fixture
def client(app: App) -> Client:
    return Client(app)


@pytest.fixture
def admin_token(app: App) -> str:
    return str(app.config.get("auth.admin_token"))


@pytest.fixture
def make_user(client: Client, admin_token: str) -> Callable[..., tuple[dict[str, Any], str]]:
    count = iter(range(1, 10_000))

    def _make(role: str = "student", name: str | None = None) -> tuple[dict[str, Any], str]:
        n = next(count)
        body = {"email": f"{role}{n}@campus.example", "name": name or f"{role.title()} {n}", "role": role}
        resp = client.post("/users", body, token=admin_token if role != "student" else None)
        assert resp.status == 201, resp.body
        return resp.json["user"], resp.json["token"]

    return _make


@pytest.fixture
def outbox(app: App) -> Callable[..., list[Mail]]:
    from roombook.notify.outbox import list_mail

    return lambda **filters: list_mail(app, **filters)
