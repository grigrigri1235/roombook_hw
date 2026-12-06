"""The _example plugin, loaded the real way: plugins=None reads config/plugins.txt."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from roombook.core.clock import FakeClock
from roombook.core.registry import App
from roombook.payments.gateway import FakeGateway
from roombook.plugins import _example
from roombook.web.app import create_app
from roombook.web.testclient import Client


@pytest.fixture
def app_plugins() -> None:
    return None  # load what config/plugins.txt lists


def test_loaded_from_plugins_txt_with_its_migration(app: App) -> None:
    assert "_example" in app.plugins
    assert app.db.query_one("SELECT 1 FROM schema_migrations WHERE namespace = '_example' AND version = 1")
    rep = app.report()
    assert any("_example:" in h for h in rep["events"]["booking.cancelled"])
    assert "GET /example/audit [staff] _example" in rep["routes"]


def test_cancel_writes_one_audit_line(
    client: Client, book: Callable[..., dict[str, Any]], make_user: Callable[..., tuple[dict[str, Any], str]],
    admin_token: str,
) -> None:
    user, token = make_user()
    b = book(client, token)
    assert client.as_user(admin_token).get("/example/audit").json == []
    client.post(f"/bookings/{b['id']}/cancel", {"reason": "ill"}, token=token)
    rows = client.as_user(admin_token).get("/example/audit").json
    assert [(r["booking_id"], r["line"]) for r in rows] == [(b["id"], f"{b['id']} held -> cancelled by {user['id']}: ill")]
    assert client.as_user(token).get("/example/audit").status == 403
    assert client.app.plugin_state("_example") == {"cancelled": 1}
    paged = client.as_user(admin_token).get("/example/audit", limit="1", offset="1")
    assert paged.json == [] and paged.headers["X-Total-Count"] == "1"
    assert client.as_user(admin_token).get("/example/audit", limit="x").status == 400


def test_unlisted_folder_is_reported_not_loaded(clock: FakeClock, gateway: FakeGateway, tmp_path: Path) -> None:
    empty = tmp_path / "plugins.txt"
    empty.write_text("# nothing enabled\n", encoding="utf-8")
    app = create_app(":memory:", clock, gateway, plugins=None, config={"plugins_file": str(empty)})
    try:
        assert app.plugins == []
        assert "plugin folder '_example' is not listed in config/plugins.txt; not loaded" in app.startup_messages
        assert app.db.query_one("SELECT name FROM sqlite_master WHERE name = 'example_audit'") is None
    finally:
        app.close()


def test_demo_prints_the_audit_line(app: App, capsys: pytest.CaptureFixture[str]) -> None:
    _example.demo(app)
    assert "-> cancelled by" in capsys.readouterr().out
