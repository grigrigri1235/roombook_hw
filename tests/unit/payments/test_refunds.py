"""Refunds: open_refund, on_cancelled, settle, settle_open. The sibling modules
payments.idempotency and payments.retry are replaced by in-memory fakes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import GatewayDeclined, GatewayTimeout, PaymentDeclined, PaymentPending
from roombook.core.models import BookingStatus as S
from roombook.core.models import Payment
from roombook.core.registry import App
from roombook.payments import idempotency, ledger, refunds, retry
from roombook.payments.gateway import FakeGateway, GatewayResult
from roombook.web.testclient import Client

OPEN = ("started", "unknown")


class FakeIntents:
    """Dict-backed stand-in for idempotency, enough for refunds.py."""

    def __init__(self, app: App) -> None:
        self.app, self.rows = app, {}

    def begin(self, app: App, *, key: str, booking_id: str, kind: str, amount: int) -> Payment:
        assert app.db.in_tx, "begin runs inside the caller's tx"
        now = app.clock.now()
        return self.rows.setdefault(
            key, Payment(f"pay_{len(self.rows) + 1}", booking_id, kind, key, amount, "started", None, 0, now, now)
        )

    def get(self, app: App, key: str) -> Payment | None:
        return self.rows.get(key)

    def list_open(self, app: App, kind: str) -> list[Payment]:
        return [p for p in self.rows.values() if p.kind == kind and p.status in OPEN]

    def finish(self, app: App, key: str, *, status: str, gateway_ref: str | None = None) -> Payment:
        old = self.rows[key]
        self.rows[key] = replace(old, status=status, gateway_ref=gateway_ref or old.gateway_ref, attempts=old.attempts + 1)
        return self.rows[key]


@pytest.fixture
def intents(app: App, monkeypatch: pytest.MonkeyPatch) -> FakeIntents:
    fake = FakeIntents(app)
    for name in ("begin", "get", "list_open", "finish"):
        monkeypatch.setattr(idempotency, name, getattr(fake, name))
    return fake


@pytest.fixture
def refund_once_calls(app: App, gateway: FakeGateway, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, int]]:
    """Fake retry.refund_once: straight to the gateway; records (key, charge_ref, amount)."""
    calls: list[tuple[str, str, int]] = []

    def fake(app_: App, key: str, charge_ref: str, amount: int) -> GatewayResult:
        assert not app_.db.in_tx, "the gateway is never called inside a transaction"
        calls.append((key, charge_ref, amount))
        try:
            return gateway.refund(key, charge_ref, amount)
        except GatewayDeclined as exc:
            raise PaymentDeclined(str(exc)) from exc
        except GatewayTimeout as exc:
            raise PaymentPending(str(exc)) from exc

    monkeypatch.setattr(retry, "refund_once", fake)
    return calls


@pytest.fixture
def paid(
    app: App, client: Client, make_user: Callable[..., Any], book: Callable[..., Any], intents: FakeIntents
) -> dict[str, Any]:
    """A confirmed booking with its charge in the ledger and a captured charge intent."""
    _, token = make_user()
    b = book(client, token)
    lifecycle.transition(app, b["id"], S.CONFIRMED, by=None)
    with app.db.tx():
        ledger.record_charge(app, booking_id=b["id"], amount=b["price"], payment_key=idempotency.charge_key(b["id"]))
        intents.begin(app, key=idempotency.charge_key(b["id"]), booking_id=b["id"], kind="charge", amount=b["price"])
        intents.finish(app, idempotency.charge_key(b["id"]), status="captured", gateway_ref="ch_0001")
    return b


def _open(app: App, booking_id: str) -> str | None:
    with app.db.tx():
        return refunds.open_refund(app, booking_id)


def test_open_refund_amount_is_the_balance(
    app: App, paid: dict[str, Any], intents: FakeIntents, refund_once_calls: list[tuple[str, str, int]]
) -> None:
    key = _open(app, paid["id"])
    assert key == f"refund-{paid['id']}"
    intent = intents.rows[key]
    assert (intent.kind, intent.amount, intent.booking_id) == ("refund", paid["price"], paid["id"])


def test_open_refund_none_when_nothing_to_refund(app: App, paid: dict[str, Any], intents: FakeIntents) -> None:
    ledger.record_refund(app, booking_id=paid["id"], amount=paid["price"], payment_key="refund-old")
    assert _open(app, paid["id"]) is None
    assert intents.rows.get(f"refund-{paid['id']}") is None


def test_open_refund_sends_only_after_commit(
    app: App, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    refund_once_calls: list[tuple[str, str, int]],
) -> None:
    with app.db.tx():
        key = refunds.open_refund(app, paid["id"])
        assert refund_once_calls == [] and gateway.refunded_total() == 0
    assert key is not None
    assert refund_once_calls == [(key, "ch_0001", paid["price"])]
    assert gateway.refunded_total() == paid["price"]
    assert intents.rows[key].status == "captured"


def test_rolled_back_cancel_sends_nothing(
    app: App, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    refund_once_calls: list[tuple[str, str, int]],
) -> None:
    with pytest.raises(RuntimeError), app.db.tx():
        refunds.open_refund(app, paid["id"])
        raise RuntimeError("boom")
    assert gateway.log == [] and refund_once_calls == []


def test_open_refund_twice_returns_same_key_and_one_refund(
    app: App, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    refund_once_calls: list[tuple[str, str, int]],
) -> None:
    with app.db.tx():
        k1 = refunds.open_refund(app, paid["id"])
        k2 = refunds.open_refund(app, paid["id"])
    assert k1 == k2 and len(refund_once_calls) == 1
    assert gateway.refunded_total() == paid["price"]
    assert refunds.open_refund(app, paid["id"]) is None  # fully refunded now


def test_settle_records_refund_event_and_ledger(
    app: App, paid: dict[str, Any], intents: FakeIntents, refund_once_calls: list[tuple[str, str, int]]
) -> None:
    key = _open(app, paid["id"])
    assert key is not None
    assert ledger.balance(app, paid["id"]) == 0
    [entry] = [e for e in ledger.entries(app, paid["id"]) if e.kind == "refund"]
    assert entry.payment_key == key and entry.amount == paid["price"]
    [ev] = [e for e in app.events.log if e.name == "payment.refunded"]
    assert ev.payload["booking_id"] == paid["id"] and ev.payload["amount"] == paid["price"]
    assert intents.rows[key].gateway_ref == "rf_0001"


@pytest.mark.parametrize("outcome", ["decline", "timeout"])
def test_failed_refund_stays_open(
    app: App, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    refund_once_calls: list[tuple[str, str, int]], outcome: Any,
) -> None:
    gateway.fail_next(outcome)
    key = _open(app, paid["id"])  # must not raise
    assert key is not None
    assert intents.rows[key].status == "unknown"
    assert ledger.balance(app, paid["id"]) == paid["price"]
    assert [e for e in app.events.log if e.name == "payment.refunded"] == []
    assert ledger.check_invariant(app) == []  # open refund covers the balance


def test_settle_open_retries_until_captured(
    app: App, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    refund_once_calls: list[tuple[str, str, int]],
) -> None:
    gateway.fail_next("decline", times=3)
    key = _open(app, paid["id"])
    assert key is not None
    assert refunds.settle_open(app) == 0 and refunds.settle_open(app) == 0
    assert intents.rows[key].status == "unknown"
    assert refunds.settle_open(app) == 1
    assert intents.rows[key].status == "captured"
    assert refunds.settle_open(app) == 0  # nothing left open
    assert ledger.balance(app, paid["id"]) == 0 and gateway.refunded_total() == paid["price"]


def test_settle_open_with_nothing_open(app: App, intents: FakeIntents) -> None:
    assert refunds.settle_open(app) == 0


def test_settle_captured_is_a_noop(
    app: App, paid: dict[str, Any], intents: FakeIntents, refund_once_calls: list[tuple[str, str, int]]
) -> None:
    key = _open(app, paid["id"])
    assert key is not None and len(refund_once_calls) == 1
    assert refunds.settle(app, key) is True
    assert len(refund_once_calls) == 1


def test_settle_unknown_key(app: App, intents: FakeIntents) -> None:
    assert refunds.settle(app, "refund-nope") is False


def test_settle_ledger_failure_keeps_refund_open(
    app: App, paid: dict[str, Any], intents: FakeIntents, refund_once_calls: list[tuple[str, str, int]]
) -> None:
    """Bank refunded but the ledger refuses (refund > charges): stays open, never raises."""
    with app.db.tx():
        ledger.record_refund(app, booking_id=paid["id"], amount=paid["price"], payment_key="refund-other")
        intents.begin(app, key="refund-x", booking_id=paid["id"], kind="refund", amount=paid["price"])
    assert refunds.settle(app, "refund-x") is False
    assert intents.rows["refund-x"].status == "unknown"


def test_on_cancelled_refunds_a_confirmed_booking(
    app: App, client: Client, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    refund_once_calls: list[tuple[str, str, int]],
) -> None:
    app.events.on("booking.cancelled", lambda e: refunds.on_cancelled(app, e), order=10)
    lifecycle.transition(app, paid["id"], S.CANCELLED, by=None)
    assert gateway.refunded_total() == paid["price"]
    assert ledger.balance(app, paid["id"]) == 0
    assert ledger.check_invariant(app) == []


def test_on_cancelled_ignores_unpaid_bookings(
    app: App, client: Client, make_user: Callable[..., Any], book: Callable[..., Any],
    intents: FakeIntents, gateway: FakeGateway, refund_once_calls: list[tuple[str, str, int]],
) -> None:
    app.events.on("booking.cancelled", lambda e: refunds.on_cancelled(app, e), order=10)
    _, token = make_user()
    b = book(client, token)
    lifecycle.transition(app, b["id"], S.CANCELLED, by=None)
    assert intents.rows == {} and gateway.log == []


def test_cancel_with_failing_refund_still_commits(
    app: App, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    refund_once_calls: list[tuple[str, str, int]],
) -> None:
    app.events.on("booking.cancelled", lambda e: refunds.on_cancelled(app, e), order=10)
    gateway.fail_next("timeout")
    lifecycle.transition(app, paid["id"], S.CANCELLED, by=None)
    assert lifecycle.get_booking(app, paid["id"]).status == S.CANCELLED
    assert ledger.check_invariant(app) == []
    assert refunds.settle_open(app) == 1
    assert ledger.balance(app, paid["id"]) == 0


def test_unexpected_gateway_error_keeps_refund_open(
    app: App, paid: dict[str, Any], intents: FakeIntents, gateway: FakeGateway,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(app_: App, key: str, charge_ref: str, amount: int) -> GatewayResult:
        raise ConnectionError("network down")

    monkeypatch.setattr(retry, "refund_once", boom)
    key = _open(app, paid["id"])  # after_commit must not raise
    assert key is not None and intents.rows[key].status == "unknown"
    assert refunds.settle_open(app) == 0
    assert ledger.check_invariant(app) == []
