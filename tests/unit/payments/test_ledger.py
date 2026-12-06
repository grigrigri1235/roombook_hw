"""Ledger: append-only entries, idempotent writes, balance, invariant."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import NotFound, ValidationError
from roombook.core.models import BookingStatus as S
from roombook.core.registry import App
from roombook.payments import ledger
from roombook.payments.gateway import FakeGateway
from roombook.web.testclient import Client

MakeBooking = Callable[..., dict[str, Any]]


@pytest.fixture
def make_booking(app: App, client: Client, make_user: Callable[..., Any], book: Callable[..., Any]) -> MakeBooking:
    """A booking created over HTTP (starts held), optionally moved to a status."""
    hour = iter(range(8, 20, 2))

    def _make(status: S = S.HELD) -> dict[str, Any]:
        _, token = make_user()
        h = next(hour)
        b = book(client, token, start=f"{h:02d}:00", end=f"{h + 1:02d}:00")
        if status != S.HELD:
            lifecycle.transition(app, b["id"], status, by=None)
        return b

    return _make


def test_record_charge_stores_entry(app: App, make_booking: MakeBooking) -> None:
    b = make_booking()
    e = ledger.record_charge(app, booking_id=b["id"], amount=b["price"], payment_key="charge-x")
    assert (e.kind, e.amount, e.payment_key, e.at) == ("charge", b["price"], "charge-x", app.clock.now())
    assert ledger.entries(app, b["id"]) == [e]


def test_record_charge_is_idempotent_per_key(app: App, make_booking: MakeBooking) -> None:
    b = make_booking()
    first = ledger.record_charge(app, booking_id=b["id"], amount=500, payment_key="charge-x")
    again = ledger.record_charge(app, booking_id=b["id"], amount=500, payment_key="charge-x")
    assert again == first
    assert ledger.balance(app, b["id"]) == 500


@pytest.mark.parametrize("amount", [0, -5])
def test_non_positive_amount_rejected(app: App, make_booking: MakeBooking, amount: int) -> None:
    b = make_booking()
    with pytest.raises(ValidationError):
        ledger.record_charge(app, booking_id=b["id"], amount=amount, payment_key="charge-x")
    with pytest.raises(ValidationError):
        ledger.record_refund(app, booking_id=b["id"], amount=amount, payment_key="refund-x")


def test_unknown_booking_is_not_found(app: App) -> None:
    with pytest.raises(NotFound):
        ledger.record_charge(app, booking_id="bk_999999", amount=100, payment_key="charge-x")


def test_refund_cannot_exceed_charges(app: App, make_booking: MakeBooking) -> None:
    b = make_booking()
    ledger.record_charge(app, booking_id=b["id"], amount=1000, payment_key="charge-x")
    ledger.record_refund(app, booking_id=b["id"], amount=600, payment_key="refund-a")
    with pytest.raises(ValidationError):
        ledger.record_refund(app, booking_id=b["id"], amount=500, payment_key="refund-b")
    assert ledger.balance(app, b["id"]) == 400


def test_refund_without_charge_rejected(app: App, make_booking: MakeBooking) -> None:
    b = make_booking()
    with pytest.raises(ValidationError):
        ledger.record_refund(app, booking_id=b["id"], amount=100, payment_key="refund-x")


def test_refund_is_idempotent_per_key(app: App, make_booking: MakeBooking) -> None:
    b = make_booking()
    ledger.record_charge(app, booking_id=b["id"], amount=1000, payment_key="charge-x")
    first = ledger.record_refund(app, booking_id=b["id"], amount=1000, payment_key="refund-x")
    assert ledger.record_refund(app, booking_id=b["id"], amount=1000, payment_key="refund-x") == first
    assert ledger.balance(app, b["id"]) == 0


def test_same_key_may_be_charge_and_refund(app: App, make_booking: MakeBooking) -> None:
    """The uniqueness is per (kind, key)."""
    b = make_booking()
    ledger.record_charge(app, booking_id=b["id"], amount=100, payment_key="k")
    ledger.record_refund(app, booking_id=b["id"], amount=100, payment_key="k")
    assert [e.kind for e in ledger.entries(app)] == ["charge", "refund"]


def test_rolled_back_write_leaves_no_entry(app: App, make_booking: MakeBooking) -> None:
    b = make_booking()
    with pytest.raises(RuntimeError), app.db.tx():
        ledger.record_charge(app, booking_id=b["id"], amount=100, payment_key="charge-x")
        raise RuntimeError("boom")
    assert ledger.entries(app) == []


def test_balance_and_total_across_bookings(app: App, make_booking: MakeBooking) -> None:
    a, b = make_booking(), make_booking()
    ledger.record_charge(app, booking_id=a["id"], amount=700, payment_key="charge-a")
    ledger.record_charge(app, booking_id=b["id"], amount=300, payment_key="charge-b")
    ledger.record_refund(app, booking_id=a["id"], amount=200, payment_key="refund-a")
    assert (ledger.balance(app, a["id"]), ledger.balance(app, b["id"])) == (500, 300)
    assert ledger.total(app) == 800


def test_empty_ledger(app: App) -> None:
    assert ledger.total(app) == 0 and ledger.entries(app) == [] and ledger.balance(app, "bk_000001") == 0


def test_entries_in_order_and_filtered(app: App, make_booking: MakeBooking) -> None:
    a, b = make_booking(), make_booking()
    e1 = ledger.record_charge(app, booking_id=a["id"], amount=100, payment_key="charge-a")
    app.clock.advance(minutes=1)
    e2 = ledger.record_charge(app, booking_id=b["id"], amount=100, payment_key="charge-b")
    app.clock.advance(minutes=1)
    e3 = ledger.record_refund(app, booking_id=a["id"], amount=100, payment_key="refund-a")
    assert ledger.entries(app) == [e1, e2, e3]
    assert ledger.entries(app, a["id"]) == [e1, e3]


def test_invariant_holds_on_fresh_bookings(app: App, make_booking: MakeBooking) -> None:
    make_booking()
    make_booking(S.CANCELLED)
    assert ledger.check_invariant(app) == []


def test_invariant_paid_booking(app: App, make_booking: MakeBooking) -> None:
    b = make_booking(S.CONFIRMED)
    assert len(ledger.check_invariant(app)) == 1  # price kept, nothing charged
    ledger.record_charge(app, booking_id=b["id"], amount=b["price"], payment_key="charge-x")
    assert ledger.check_invariant(app) == []


def test_invariant_flags_charge_on_unpaid_booking(
    app: App, make_booking: MakeBooking
) -> None:
    b = make_booking()
    ledger.record_charge(app, booking_id=b["id"], amount=100, payment_key="charge-x")
    [msg] = ledger.check_invariant(app)
    assert b["id"] in msg and "want 0" in msg


def test_invariant_open_refund_balances_cancelled_booking(
    app: App, gateway: FakeGateway, make_booking: MakeBooking
) -> None:
    """Real payments wiring: cancelling a confirmed booking opens the refund; while the bank
    declines it, the open intent covers the balance."""
    b = make_booking(S.CONFIRMED)
    ledger.record_charge(app, booking_id=b["id"], amount=b["price"], payment_key="charge-x")
    gateway.fail_next("decline")
    lifecycle.transition(app, b["id"], S.CANCELLED, by=None)
    assert ledger.balance(app, b["id"]) == b["price"]
    assert ledger.check_invariant(app) == []


def test_invariant_after_full_refund(app: App, make_booking: MakeBooking) -> None:
    b = make_booking(S.CONFIRMED)
    ledger.record_charge(app, booking_id=b["id"], amount=b["price"], payment_key="charge-x")
    lifecycle.transition(app, b["id"], S.CANCELLED, by=None)  # cancel handler refunds in full
    assert ledger.balance(app, b["id"]) == 0
    assert ledger.check_invariant(app) == []


def test_invariant_flags_cancelled_booking_with_money_kept(app: App, make_booking: MakeBooking) -> None:
    b = make_booking()  # held: the cancel handler does not refund it
    ledger.record_charge(app, booking_id=b["id"], amount=100, payment_key="charge-x")
    lifecycle.transition(app, b["id"], S.CANCELLED, by=None)
    assert len(ledger.check_invariant(app)) == 1
