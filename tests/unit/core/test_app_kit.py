"""Plugin kit on the App: plugin_state per App, per-test plugin config."""

from __future__ import annotations

from pathlib import Path

import pytest

from roombook.core import config
from roombook.core.clock import FakeClock
from roombook.core.registry import App
from roombook.payments.gateway import FakeGateway
from roombook.web.app import create_app


def test_plugin_state_is_per_app(app: App, clock: FakeClock) -> None:
    app.plugin_state("counter")["n"] = 1
    assert app.plugin_state("counter") == {"n": 1} and app.plugin_state("other") == {}
    second = create_app(":memory:", clock, FakeGateway(), plugins=[])
    try:
        assert second.plugin_state("counter") == {}
    finally:
        second.close()


@pytest.mark.plugin_config(demo={"rooms": {"A101": {"x": 2}}, "tags": ["b"]})
def test_plugin_config_marker_deep_merges(app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "config.json").write_text('{"rooms": {"A101": {"x": 1}, "B110": {"x": 1}}, "tags": ["a"]}')
    monkeypatch.setattr(config, "PLUGINS_DIR", tmp_path)
    assert app.config.plugin("demo") == {"rooms": {"A101": {"x": 2}, "B110": {"x": 1}}, "tags": ["b"]}
