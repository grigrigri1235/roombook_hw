"""payments.pay.reconcile_unknown and payments.register wiring."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import GatewayTimeout
from roombook.core.events import Event
from roombook.core.models import Booking, User
from roombook.core.models import BookingStatus as S
from roombook.core.registry import App
from roombook.payments import idempotency as idem
from roombook.payments import pay as paymod
from roombook.payments import refunds
from roombook.payments.gateway import FakeGateway, GatewayResult

Held = tuple[Booking, User]


def test_held_booking_is_skipped(app: App, gateway: FakeGateway, fake_ledger: Any, held: Held, add_intent: Callable[..., str]) -> None:
    key = add_intent(held[0].id)
    assert paymod.reconcile_unknown(app) == 0
    intent = idem.get(app, key)
    assert intent is not None and intent.status == "unknown" and gateway.log == []


def test_lost_charge_is_booked_and_refunded(app: App, gateway: FakeGateway, fake_ledger: Any, held: Held, add_intent: Callable[..., str]) -> None:
    b, user = held
    key = add_intent(b.id, status="started")
    gateway.accepted.append(GatewayResult("ch_0001", key, 1000, "charge"))  # the bank took it, answer lost
    lifecycle.transition(app, b.id, S.CANCELLED, by=user)
    assert paymod.reconcile_unknown(app) == 1
    intent = idem.get(app, key)
    assert intent is not None and (intent.status, intent.gateway_ref) == ("captured", "ch_0001")
    assert fake_ledger.charges == {key: 1000} and fake_ledger.refund_opens == [b.id]
    assert [c.op for c in gateway.log] == ["lookup"]  # never charges
    assert paymod.reconcile_unknown(app) == 0  # nothing left open


def test_missing_charge_is_declined(app: App, gateway: FakeGateway, fake_ledger: Any, held: Held, add_intent: Callable[..., str]) -> None:
    b, user = held
    key = add_intent(b.id)
    lifecycle.transition(app, b.id, S.EXPIRED, by=None)
    assert paymod.reconcile_unknown(app) == 1
    intent = idem.get(app, key)
    assert intent is not None and intent.status == "declined"
    assert fake_ledger.charges == {} and fake_ledger.refund_opens == []


def test_lookup_timeout_leaves_intent_open(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held, add_intent: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    b, user = held
    key = add_intent(b.id)
    lifecycle.transition(app, b.id, S.CANCELLED, by=user)

    def boom(_key: str) -> None:
        raise GatewayTimeout("lookup")

    monkeypatch.setattr(gateway, "lookup", boom)
    assert paymod.reconcile_unknown(app) == 0
    intent = idem.get(app, key)
    assert intent is not None and intent.status == "unknown"


def test_any_gateway_error_is_logged_and_the_rest_continue(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held, add_intent: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    b, user = held
    bad = add_intent(b.id)
    lifecycle.transition(app, b.id, S.CANCELLED, by=user)
    real = gateway.lookup

    def flaky(key: str) -> object:
        if key == bad:
            raise ConnectionError("down")
        return real(key)

    monkeypatch.setattr(gateway, "lookup", flaky)
    assert paymod.reconcile_unknown(app) == 0
    intent = idem.get(app, bad)
    assert intent is not None and intent.status == "unknown"
    assert "left open" in caplog.text


def test_reconcile_refuses_to_run_inside_a_tx(app: App, gateway: FakeGateway) -> None:
    with app.db.tx(), pytest.raises(RuntimeError):
        paymod.reconcile_unknown(app)
    assert gateway.log == []


def test_register_wires_cancel_handler_and_job(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    """create_app already ran payments.register(app)."""
    cancelled = app.events.handlers("booking.cancelled")
    assert [s.order for s in cancelled if s.owner == "payments"] == [10]
    seen: list[str] = []
    monkeypatch.setattr(refunds, "on_cancelled", lambda a, event: seen.append(event.name))
    cancelled[0].handler(Event("booking.cancelled", {}, app.clock.now()))  # type: ignore[arg-type]
    assert seen == ["booking.cancelled"]
    job = app.jobs.jobs["retry_refunds"]
    assert (job.minutes, job.owner) == (1, "payments")
    calls: list[str] = []
    monkeypatch.setattr(refunds, "settle_open", lambda a: calls.append("settle") or 0)
    monkeypatch.setattr(paymod, "reconcile_unknown", lambda a: calls.append("reconcile") or 0)
    job.fn(app)
    assert calls == ["settle", "reconcile"]
