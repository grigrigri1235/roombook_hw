"""payments.retry: lookup-before-charge, bounded retries, no gateway inside a transaction."""

from __future__ import annotations

import pytest

from roombook.core.errors import PaymentDeclined, PaymentPending
from roombook.core.registry import App
from roombook.payments import retry
from roombook.payments.gateway import FakeGateway


def test_charge_once_charges_after_an_empty_lookup(app: App, gateway: FakeGateway) -> None:
    r = retry.charge_once(app, "charge-a", 500)
    assert (r.key, r.amount, r.kind) == ("charge-a", 500, "charge")
    assert [c.op for c in gateway.log] == ["lookup", "charge"]


def test_second_call_finds_the_first_charge(app: App, gateway: FakeGateway) -> None:
    first = retry.charge_once(app, "charge-a", 500)
    assert retry.charge_once(app, "charge-a", 500) == first
    assert gateway.charges_for("charge-a") == 1


def test_timeout_after_accept_is_found_by_lookup(app: App, gateway: FakeGateway) -> None:
    gateway.fail_next("timeout_after_accept")
    r = retry.charge_once(app, "charge-a", 500)
    assert r.key == "charge-a" and gateway.charges_for("charge-a") == 1
    assert [c.op for c in gateway.log] == ["lookup", "charge", "lookup"]


def test_plain_timeout_is_retried_once_nothing_was_taken(app: App, gateway: FakeGateway) -> None:
    gateway.fail_next("timeout")
    retry.charge_once(app, "charge-a", 500)
    assert gateway.charges_for("charge-a") == 1
    assert [c.op for c in gateway.log].count("charge") == 2


def test_pending_after_max_attempts_never_double_charges(app: App, gateway: FakeGateway) -> None:
    gateway.fail_next("timeout", times=5)
    with pytest.raises(PaymentPending):
        retry.charge_once(app, "charge-a", 500)
    assert [c.op for c in gateway.log].count("charge") == 2  # payments.max_attempts
    assert gateway.charges_for("charge-a") == 0


def test_decline_is_final_and_not_retried(app: App, gateway: FakeGateway) -> None:
    gateway.fail_next("decline")
    with pytest.raises(PaymentDeclined):
        retry.charge_once(app, "charge-a", 500)
    assert [c.op for c in gateway.log].count("charge") == 1


def test_decline_after_a_timeout_is_final(app: App, gateway: FakeGateway) -> None:
    gateway.fail_next("timeout")
    gateway.fail_next("decline")
    with pytest.raises(PaymentDeclined):
        retry.charge_once(app, "charge-a", 500)


def test_max_attempts_comes_from_config(clock: object, gateway: FakeGateway) -> None:
    from roombook.web.app import create_app

    app = create_app(":memory:", clock, gateway, plugins=[], config={"payments": {"max_attempts": 3}})  # type: ignore[arg-type]
    gateway.fail_next("timeout", times=5)
    with pytest.raises(PaymentPending):
        retry.charge_once(app, "charge-a", 500)
    assert [c.op for c in gateway.log].count("charge") == 3
    app.close()


def test_refund_once_has_the_same_contract(app: App, gateway: FakeGateway) -> None:
    gateway.fail_next("timeout_after_accept")
    r = retry.refund_once(app, "refund-a", "ch_0001", 300)
    assert (r.kind, r.amount) == ("refund", 300)
    assert retry.refund_once(app, "refund-a", "ch_0001", 300) == r
    assert gateway.refunded_total() == 300
    gateway.fail_next("decline")
    with pytest.raises(PaymentDeclined):
        retry.refund_once(app, "refund-b", "ch_0001", 300)


def test_gateway_is_never_called_inside_a_transaction(app: App, gateway: FakeGateway) -> None:
    with app.db.tx(), pytest.raises(RuntimeError):
        retry.charge_once(app, "charge-a", 500)
    with app.db.tx(), pytest.raises(RuntimeError):
        retry.refund_once(app, "refund-a", "ch_0001", 500)
    assert gateway.log == []
