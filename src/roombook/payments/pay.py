"""Pay for a held booking. The only path to `confirmed`.

1. tx: checks, in order: NotFound; Forbidden (by is not the owner); a confirmed booking
   is returned unchanged (no gateway call); status not held, or now >= expires_at ->
   InvalidTransition (409). Price 0: transition(-> CONFIRMED) here, with no intent, no
   gateway call, no ledger row, no payment event. Else idempotency.begin(charge key).
2. no tx: retry.charge_once(app, key, booking.price).
3. tx: ledger.record_charge(); idempotency.finish("captured"); emit payment.captured;
   lifecycle.transition(-> CONFIRMED, by=None, reason="paid").
   If the booking is no longer held at step 3 (expired or cancelled meanwhile), record
   the charge, finish("captured"), then refunds.open_refund() in the same tx, so the
   ledger stays balanced.
Declined: idempotency.finish("declined"), emit payment.failed, raise PaymentDeclined (402).
Unknown (PaymentPending): idempotency.finish("unknown"), no event, raise PaymentPending
(504). Paying again while still held is safe: begin() returns the intent and charge_once
looks up the key first. If the booking stops being held, reconcile_unknown() settles it.
"""

from __future__ import annotations

import logging

from roombook.core import clock
from roombook.core.errors import (
    Forbidden,
    InvalidTransition,
    PaymentDeclined,
    PaymentPending,
)
from roombook.core.models import Booking, BookingStatus, Payment, User
from roombook.core.registry import App
from roombook.payments import idempotency, ledger, refunds, retry
from roombook.payments.gateway import GatewayResult


log = logging.getLogger(__name__)


def pay(app: App, booking_id: str, *, by: User) -> Booking:
    if app.db.in_tx:
        raise RuntimeError("pay() calls the payment gateway and must not run inside a transaction")
    from roombook.bookings import lifecycle

    with app.db.tx():  # step 1: checks and the intent
        booking = lifecycle.get_booking(app, booking_id)
        if booking.user_id != by.id:
            raise Forbidden("only the owner can pay for a booking")
        if booking.status == BookingStatus.CONFIRMED:
            return booking
        if booking.status != BookingStatus.HELD or (booking.expires_at and clock.now() >= booking.expires_at):
            raise InvalidTransition(f"booking {booking.id} is {booking.status} and cannot be paid")
        if booking.price == 0:
            return lifecycle.transition(app, booking.id, BookingStatus.CONFIRMED, by=None, reason="free")
        key = idempotency.charge_key(booking.id)
        intent = idempotency.begin(app, key=key, booking_id=booking.id, kind="charge", amount=booking.price)

    try:  # step 2: the gateway, outside any transaction
        result = retry.charge_once(app, key, booking.price)
    except PaymentDeclined as exc:
        with app.db.tx():
            failed = idempotency.finish(app, key, status="declined")
            _emit(app, "payment.failed", failed, str(exc))
        raise
    except PaymentPending:
        idempotency.finish(app, key, status="unknown")
        raise
    return _capture(app, intent, result)


def _capture(app: App, intent: Payment, result: GatewayResult) -> Booking:
    """Step 3: book the money; confirm the booking, or refund when it is no longer held."""
    from roombook.bookings import lifecycle

    with app.db.tx():
        first = idempotency.get(app, intent.key)
        ledger.record_charge(app, booking_id=intent.booking_id, amount=result.amount, payment_key=intent.key)
        done = idempotency.finish(app, intent.key, status="captured", gateway_ref=result.ref)
        if first is None or first.status != "captured":
            _emit(app, "payment.captured", done, "")
        booking = lifecycle.get_booking(app, intent.booking_id)
        if booking.status == BookingStatus.HELD:
            return lifecycle.transition(app, booking.id, BookingStatus.CONFIRMED, by=None, reason="paid")
        if booking.status not in (BookingStatus.CANCELLED, BookingStatus.EXPIRED):
            return booking
        refunds.open_refund(app, booking.id)  # late capture: same tx keeps the ledger balanced
    # Committed: the charge and its refund are booked. The caller still gets a 409.
    raise InvalidTransition(f"booking {booking.id} was {booking.status} before the payment arrived; it is being refunded")


def _emit(app: App, name: str, intent: Payment, reason: str) -> None:
    app.events.emit(name, {
        "booking_id": intent.booking_id, "payment_id": intent.id, "kind": intent.kind,
        "amount": intent.amount, "key": intent.key, "reason": reason,
    })


def reconcile_unknown(app: App) -> int:
    """For each idempotency.list_open(app, "charge") whose booking is no longer held:
    gateway.lookup(key) only (never charge). Found -> one tx: ledger.record_charge,
    finish("captured"), refunds.open_refund. Missing -> finish("declined").
    gateway.lookup runs outside any tx; afterwards record_charge + finish + open_refund run
    in ONE tx. Intents whose booking is still held are skipped (pay() settles those).
    Run by the retry_refunds job. Returns how many intents it closed."""
    from roombook.bookings import lifecycle

    if app.db.in_tx:
        raise RuntimeError("the payment gateway must not be called inside a transaction")
    closed = 0
    for intent in idempotency.list_open(app, "charge"):
        if lifecycle.get_booking(app, intent.booking_id).status == BookingStatus.HELD:
            continue
        try:
            found = app.gateway.lookup(intent.key)
        except Exception:  # noqa: BLE001 - one bad intent must not block the others or later jobs
            log.warning("reconcile: lookup of %s failed, left open", intent.key, exc_info=True)
            continue
        with app.db.tx():
            if found is None:
                idempotency.finish(app, intent.key, status="declined")
            else:
                ledger.record_charge(app, booking_id=intent.booking_id, amount=found.amount, payment_key=intent.key)
                idempotency.finish(app, intent.key, status="captured", gateway_ref=found.ref)
                refunds.open_refund(app, intent.booking_id)
        closed += 1
    return closed
