"""payments.idempotency: intents keyed by derived idempotency keys."""

from __future__ import annotations

from datetime import timedelta

import pytest

from roombook.core.errors import NotFound, ValidationError
from roombook.core.models import Booking, User
from roombook.core.registry import App
from roombook.payments import idempotency as idem


def begin(app: App, b: Booking, **kw: object) -> object:
    args = {"key": idem.charge_key(b.id), "booking_id": b.id, "kind": "charge", "amount": b.price} | kw
    return idem.begin(app, **args)  # type: ignore[arg-type]


def test_keys_are_derived_from_the_booking() -> None:
    assert idem.charge_key("bk_000007") == "charge-bk_000007"
    assert idem.refund_key("bk_000007") == "refund-bk_000007"


def test_begin_inserts_started_intent(app: App, held: tuple[Booking, User]) -> None:
    b, _ = held
    p = begin(app, b)
    assert (p.status, p.attempts, p.amount, p.kind, p.gateway_ref) == ("started", 0, 1000, "charge", None)  # type: ignore[attr-defined]
    assert idem.get(app, idem.charge_key(b.id)) == p


def test_begin_twice_returns_the_same_intent(app: App, held: tuple[Booking, User]) -> None:
    b, _ = held
    assert begin(app, b) == begin(app, b)
    assert len(app.db.query("SELECT id FROM payments")) == 1


def test_begin_keeps_captured_and_unknown(app: App, held: tuple[Booking, User]) -> None:
    b, _ = held
    begin(app, b)
    idem.finish(app, idem.charge_key(b.id), status="unknown")
    assert begin(app, b).status == "unknown"  # type: ignore[attr-defined]
    idem.finish(app, idem.charge_key(b.id), status="captured", gateway_ref="ch_0001")
    again = begin(app, b)
    assert (again.status, again.gateway_ref) == ("captured", "ch_0001")  # type: ignore[attr-defined]


def test_begin_resets_declined_and_keeps_attempts(app: App, held: tuple[Booking, User]) -> None:
    b, _ = held
    begin(app, b)
    idem.finish(app, idem.charge_key(b.id), status="declined")
    again = begin(app, b)
    assert (again.status, again.attempts) == ("started", 1)  # type: ignore[attr-defined]


def test_begin_rejects_bad_input(app: App, held: tuple[Booking, User]) -> None:
    b, _ = held
    with pytest.raises(ValidationError):
        begin(app, b, amount=0)
    with pytest.raises(ValidationError):
        begin(app, b, kind="tip")


def test_finish_sets_status_ref_attempts_and_time(app: App, held: tuple[Booking, User]) -> None:
    b, _ = held
    key = idem.charge_key(b.id)
    started = begin(app, b)
    app.clock.advance(minutes=3)  # type: ignore[attr-defined]
    done = idem.finish(app, key, status="captured", gateway_ref="ch_0009")
    assert (done.status, done.gateway_ref, done.attempts) == ("captured", "ch_0009", 1)
    assert done.updated_at == started.updated_at + timedelta(minutes=3)  # type: ignore[attr-defined]
    assert idem.finish(app, key, status="unknown").gateway_ref == "ch_0009"  # None keeps the ref


def test_finish_errors(app: App) -> None:
    with pytest.raises(NotFound):
        idem.finish(app, "charge-nope", status="captured")
    with pytest.raises(ValidationError):
        idem.finish(app, "charge-nope", status="started")


def test_get_missing_is_none(app: App) -> None:
    assert idem.get(app, "charge-nope") is None


def test_list_open_filters_kind_and_status_in_creation_order(app: App, held: tuple[Booking, User]) -> None:
    b, _ = held
    begin(app, b)
    idem.begin(app, key="refund-x", booking_id=b.id, kind="refund", amount=500)
    app.clock.advance(minutes=1)  # type: ignore[attr-defined]
    idem.begin(app, key="charge-y", booking_id=b.id, kind="charge", amount=700)
    idem.begin(app, key="charge-z", booking_id=b.id, kind="charge", amount=700)
    idem.finish(app, "charge-y", status="unknown")
    idem.finish(app, "charge-z", status="captured")
    assert [p.key for p in idem.list_open(app, "charge")] == [idem.charge_key(b.id), "charge-y"]
    assert [p.key for p in idem.list_open(app, "refund")] == ["refund-x"]
    with pytest.raises(ValidationError):
        idem.list_open(app, "tip")
