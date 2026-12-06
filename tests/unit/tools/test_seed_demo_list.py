"""seed/, python -m roombook.demo, python -m roombook.plugins --list, web --seed."""

from __future__ import annotations

import json
import logging

import pytest

from roombook import demo, seed
from roombook.bookings import lifecycle
from roombook.core.models import BookingStatus, Role
from roombook.core.registry import App
from roombook.payments.gateway import FakeGateway
from roombook.plugins import __main__ as plugins_cli
from roombook.rooms import catalog
from roombook.web import __main__ as web_main

PAID = {BookingStatus.CONFIRMED, BookingStatus.COMPLETED, BookingStatus.NO_SHOW}


def test_seed_is_realistic(app: App, gateway: FakeGateway) -> None:
    loaded = seed.load(app)
    assert {u.role for u, _ in loaded["users"].values()} == {Role.STUDENT, Role.STAFF}
    assert len({r.building for r in catalog.list_rooms(app)}) == 3
    counts = loaded["bookings"]
    assert {"pending", "held", "confirmed", "completed", "no_show", "expired", "cancelled"} <= set(counts)
    assert sum(counts.values()) >= 30
    bookings = lifecycle.list_bookings(app)
    assert len({b.start.date() for b in bookings}) >= 15  # about three weeks
    assert gateway.charged_total() - gateway.refunded_total() == sum(b.price for b in bookings if b.status in PAID)
    assert app.clock.now().isoformat() == "2026-03-02T07:00:00"  # clock restored


def test_seed_works_at_another_time_of_day(app: App, clock) -> None:
    clock.set("2026-03-02T21:30:00")
    assert sum(seed.load(app)["bookings"].values()) >= 30


def test_demo_runs_the_plugin_demo(capsys: pytest.CaptureFixture[str]) -> None:
    assert demo.main(["_example"]) == 0
    out = capsys.readouterr().out
    assert "_example registered" in out and "GET /example/audit" in out
    assert "cancelled by" in out and "new mails" in out


def test_demo_unknown_plugin(capsys: pytest.CaptureFixture[str]) -> None:
    assert demo.main(["nope"]) == 2
    assert "_example" in capsys.readouterr().out


def test_list_shows_handlers_in_run_order(capsys: pytest.CaptureFixture[str]) -> None:
    assert plugins_cli.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "plugins: _example" in out and "pricing.lines" in out
    block = out.split("  booking.cancelled\n", 1)[1].split("\n  booking.", 1)[0]
    orders = [int(line.split()[0]) for line in block.splitlines()]
    assert orders == sorted(orders) and "_example:" in block
    assert "0x" not in out  # no memory addresses


def test_list_json_and_no_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert plugins_cli.main(["--list", "--json"]) == 0
    assert "booking.cancelled" in json.loads(capsys.readouterr().out)["events"]
    assert plugins_cli.main([]) == 2


def test_web_seed_once(app: App, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="roombook.web"):
        web_main.seed_if_empty(app)
        n = len(lifecycle.list_bookings(app))
        web_main.seed_if_empty(app)
    assert n >= 30 and len(lifecycle.list_bookings(app)) == n
    assert "already has bookings" in caplog.text and "token" in caplog.text

