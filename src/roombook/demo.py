"""python -m roombook.demo <plugin> : fresh :memory: app with FakeClock + FakeGateway,
seed/ data loaded, that plugin enabled, then plugin.demo(app). Under 60 s, no setup."""

from __future__ import annotations

import argparse
import importlib
from typing import Any

from roombook.core.errors import RoombookError


def owned_by(report: dict[str, Any], name: str) -> list[str]:
    """What the plugin registered: report lines (events, hooks, routes, jobs, nav) it owns."""
    lines: list[str] = []
    for kind in ("events", "hooks"):
        for chain, handlers in report[kind].items():
            lines += [f"{kind[:-1]} {chain}: {h}" for h in handlers if f" {name}:" in f" {h}"]
    for kind in ("routes", "jobs", "nav"):
        lines += [f"{kind[:-1]} {line}" for line in report[kind] if line.endswith(f" {name}")]
    return lines


def main(argv: list[str] | None = None) -> int:
    from roombook import seed
    from roombook.notify.outbox import list_mail
    from roombook.payments.gateway import FakeGateway
    from roombook.plugins.loader import available
    from roombook.web.app import create_app
    from roombook.core.clock import FakeClock

    parser = argparse.ArgumentParser(prog="python -m roombook.demo", description=__doc__)
    parser.add_argument("plugin", help="plugin folder name, e.g. _example")
    name = parser.parse_args(argv).plugin
    if name not in available():
        print(f"no plugin {name!r}. Folders: {', '.join(available())}")
        return 2
    module = importlib.import_module(f"roombook.plugins.{name}")
    if not callable(getattr(module, "demo", None)):
        print(f"plugin {name!r} has no demo(app)")
        return 2
    gateway = FakeGateway()
    app = create_app(":memory:", FakeClock("2026-03-02T07:00:00"), gateway, plugins=[name])
    try:
        loaded = seed.load(app)
        print(f"== seed: {len(loaded['users'])} users, {sum(loaded['bookings'].values())} bookings {loaded['bookings']}")
        print(f"== {name} registered:")
        for line in owned_by(app.report(), name) or ["(nothing)"]:
            print(f"   {line}")
        mails, charged = len(list_mail(app)), gateway.charged_total()
        print(f"== {name}.demo(app), clock {app.clock.now():%d/%m/%Y %H:%M}:")
        try:
            module.demo(app)
        except RoombookError as exc:
            print(f"== demo failed: {type(exc).__name__}: {exc}")
            return 1
        print(f"== after: {len(list_mail(app)) - mails} new mails, {gateway.charged_total() - charged} agorot charged")
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
