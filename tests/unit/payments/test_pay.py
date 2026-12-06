"""payments.pay.pay: the three steps, idempotent across timeouts, late capture, free bookings."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import (
    Forbidden,
    InvalidTransition,
    NotFound,
    PaymentDeclined,
    PaymentPending,
)
from roombook.core.models import Booking, Role, User
from roombook.core.models import BookingStatus as S
from roombook.core.registry import App
from roombook.payments import idempotency as idem
from roombook.payments import pay as paymod
from roombook.payments.gateway import FakeGateway

Held = tuple[Booking, User]


def names(app: App, prefix: str = "payment.") -> list[str]:
    return [e.name for e in app.events.log if e.name.startswith(prefix)]


def test_pay_confirms_and_records(app: App, gateway: FakeGateway, fake_ledger: Any, held: Held) -> None:
    b, user = held
    done = paymod.pay(app, b.id, by=user)
    key = idem.charge_key(b.id)
    assert done.status == S.CONFIRMED and done.version == b.version + 1
    assert fake_ledger.charges == {key: 1000} and gateway.charges_for(key) == 1
    intent = idem.get(app, key)
    assert intent is not None and (intent.status, intent.gateway_ref, intent.attempts) == ("captured", "ch_0001", 1)
    assert names(app) == ["payment.captured"]
    payload = [e for e in app.events.log if e.name == "payment.captured"][0].payload
    assert payload == {"booking_id": b.id, "payment_id": intent.id, "kind": "charge", "amount": 1000,
                       "key": key, "reason": ""}
    hist = app.db.query("SELECT by_user_id, reason FROM booking_history WHERE booking_id = ? ORDER BY id", (b.id,))
    assert tuple(hist[-1]) == (None, "paid")


def test_pay_twice_charges_once(app: App, gateway: FakeGateway, fake_ledger: Any, held: Held) -> None:
    b, user = held
    first = paymod.pay(app, b.id, by=user)
    assert paymod.pay(app, b.id, by=user) == first
    assert gateway.charges_for(idem.charge_key(b.id)) == 1 and names(app) == ["payment.captured"]


def test_checks_in_order(app: App, fake_ledger: Any, held: Held, mk_user: Callable[..., User]) -> None:
    b, user = held
    with pytest.raises(NotFound):
        paymod.pay(app, "bk_999999", by=user)
    with pytest.raises(Forbidden):
        paymod.pay(app, b.id, by=mk_user(Role.STAFF))
    lifecycle.transition(app, b.id, S.CANCELLED, by=user)
    with pytest.raises(InvalidTransition):
        paymod.pay(app, b.id, by=user)


def test_pay_after_deadline_is_rejected(app: App, gateway: FakeGateway, fake_ledger: Any, held: Held) -> None:
    b, user = held
    app.clock.advance(minutes=15)  # type: ignore[attr-defined]
    with pytest.raises(InvalidTransition):
        paymod.pay(app, b.id, by=user)
    assert gateway.log == [] and app.db.query("SELECT id FROM payments") == []


def test_cannot_pay_inside_a_transaction(app: App, held: Held) -> None:
    b, user = held
    with app.db.tx(), pytest.raises(RuntimeError):
        paymod.pay(app, b.id, by=user)


def test_free_booking_confirms_without_gateway_or_ledger(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held
) -> None:
    b, user = held
    app.db.execute("UPDATE bookings SET price = 0 WHERE id = ?", (b.id,))
    assert paymod.pay(app, b.id, by=user).status == S.CONFIRMED
    assert gateway.log == [] and fake_ledger.charges == {} and names(app) == []
    assert app.db.query("SELECT id FROM payments") == []


def test_decline_emits_failed_and_allows_a_new_try(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held
) -> None:
    b, user = held
    key = idem.charge_key(b.id)
    gateway.fail_next("decline")
    with pytest.raises(PaymentDeclined):
        paymod.pay(app, b.id, by=user)
    declined = idem.get(app, key)
    assert declined is not None and declined.status == "declined"
    assert names(app) == ["payment.failed"] and "declined" in [e for e in app.events.log if e.name == "payment.failed"][0].payload["reason"]
    assert lifecycle.get_booking(app, b.id).status == S.HELD and fake_ledger.charges == {}
    assert paymod.pay(app, b.id, by=user).status == S.CONFIRMED  # second try works
    assert names(app) == ["payment.failed", "payment.captured"]


def test_timeout_keeps_booking_held_then_retry_does_not_double_charge(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held
) -> None:
    b, user = held
    key = idem.charge_key(b.id)
    gateway.fail_next("timeout", times=2)
    with pytest.raises(PaymentPending):
        paymod.pay(app, b.id, by=user)
    pending = idem.get(app, key)
    assert pending is not None and pending.status == "unknown" and names(app) == []
    assert lifecycle.get_booking(app, b.id).status == S.HELD
    assert paymod.pay(app, b.id, by=user).status == S.CONFIRMED
    assert gateway.charges_for(key) == 1


def test_lost_answer_after_accept_charges_once(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held
) -> None:
    b, user = held
    key = idem.charge_key(b.id)
    gateway.fail_next("timeout_after_accept", times=2)  # both tries: the bank took it, answer lost
    assert paymod.pay(app, b.id, by=user).status == S.CONFIRMED  # lookup found the first charge
    assert gateway.charges_for(key) == 1 and fake_ledger.charges == {key: 1000}


def test_late_capture_opens_refund_in_the_same_tx(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held, monkeypatch: pytest.MonkeyPatch
) -> None:
    b, user = held
    real = paymod.retry.charge_once

    def cancel_while_charging(app_: App, key: str, amount: int) -> object:
        result = real(app_, key, amount)
        lifecycle.transition(app_, b.id, S.CANCELLED, by=user)  # the user cancels meanwhile
        return result

    monkeypatch.setattr(paymod.retry, "charge_once", cancel_while_charging)
    with pytest.raises(InvalidTransition):  # raised after the late capture committed
        paymod.pay(app, b.id, by=user)
    assert fake_ledger.charges == {idem.charge_key(b.id): 1000} and fake_ledger.refund_opens == [b.id]
    intent = idem.get(app, idem.charge_key(b.id))
    assert intent is not None and intent.status == "captured"
    assert names(app) == ["payment.captured"]


def test_step_three_failure_rolls_back_everything(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held
) -> None:
    b, user = held
    fake_ledger.fail_charge = True
    with pytest.raises(ValueError):
        paymod.pay(app, b.id, by=user)
    assert lifecycle.get_booking(app, b.id).status == S.HELD and names(app) == []
    intent = idem.get(app, idem.charge_key(b.id))
    assert intent is not None and intent.status == "started"
    fake_ledger.fail_charge = False
    assert paymod.pay(app, b.id, by=user).status == S.CONFIRMED  # money was taken once; lookup finds it
    assert gateway.charges_for(idem.charge_key(b.id)) == 1


def test_unexpected_gateway_error_is_unknown_not_a_crash(
    app: App, gateway: FakeGateway, fake_ledger: Any, held: Held, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit W3b #4: a ConnectionError used to escape as a 500 with the intent stuck on "started"."""
    b, user = held
    key = idem.charge_key(b.id)

    def boom(k: str, amount: int) -> None:
        raise ConnectionError("reset by peer")

    monkeypatch.setattr(gateway, "charge", boom)
    with pytest.raises(PaymentPending):
        paymod.pay(app, b.id, by=user)
    intent = idem.get(app, key)
    assert intent is not None and intent.status == "unknown"
    assert lifecycle.get_booking(app, b.id).status == S.HELD
    monkeypatch.undo()
    assert paymod.pay(app, b.id, by=user).status == S.CONFIRMED  # retry-safe, charged once
    assert gateway.charges_for(key) == 1
