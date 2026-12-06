"""Refunds. A cancelled booking that was confirmed is refunded in full.

open_refund() runs inside the caller's tx: amount = ledger.balance(booking); if 0, nothing
(no intent: the payments table needs amount > 0). Else idempotency.begin(refund key,
kind="refund") and app.db.after_commit(lambda: settle(app, key)). Three callers:
- on_cancelled (booking.cancelled, order=10): if from_status was "confirmed";
- pay.pay step 3, in the SAME tx as ledger.record_charge, when the booking is no longer
  held (late capture), so the ledger invariant holds at every commit;
- pay.reconcile_unknown, for a lost charge found after the booking stopped being held.
settle() is outside any tx: charge_ref = gateway_ref of the booking's charge intent
(idempotency.get(charge_key)); retry.refund_once(); then in one tx: ledger.record_refund(),
finish("captured"), emit payment.refunded.
A refund intent is never "declined": a decline or timeout sets "unknown" and stays open;
the retry_refunds job (settle_open) retries it every jobs.retry_refunds minutes, no cap.
"""

from __future__ import annotations

import logging

from roombook.core.errors import GatewayDeclined, GatewayTimeout, PaymentDeclined, PaymentPending, RoombookError
from roombook.core.events import Event
from roombook.core.registry import App
from roombook.payments import idempotency, ledger, retry

log = logging.getLogger(__name__)


def open_refund(app: App, booking_id: str) -> str | None:
    """Open the full refund for a booking (see above). Returns the refund key, or None
    when the balance is 0. Idempotent: a second call returns the same key."""
    with app.db.tx():
        amount = ledger.balance(app, booking_id)
        if amount <= 0:
            return None
        key = idempotency.refund_key(booking_id)
        if idempotency.get(app, key) is not None:
            return key  # already open: its own after_commit (or the job) settles it
        idempotency.begin(app, key=key, booking_id=booking_id, kind="refund", amount=amount)
        app.db.after_commit(lambda: settle(app, key))
    return key


def on_cancelled(app: App, event: Event) -> None:
    """booking.cancelled handler: open_refund() if from_status was "confirmed"."""
    if event.payload["from_status"] == "confirmed":
        open_refund(app, event.payload["booking_id"])


def settle(app: App, key: str) -> bool:
    """True when the refund is captured (now or before). Never raises for a gateway
    decline/timeout (it runs from after_commit): it sets "unknown" and returns False."""
    intent = idempotency.get(app, key)
    if intent is None or intent.kind != "refund":
        return False
    if intent.status == "captured":
        return True
    charge = idempotency.get(app, idempotency.charge_key(intent.booking_id))
    charge_ref = charge.gateway_ref if charge and charge.gateway_ref else ""
    try:
        result = retry.refund_once(app, key, charge_ref, intent.amount)
    except (PaymentDeclined, PaymentPending, GatewayDeclined, GatewayTimeout):
        _keep_open(app, key)
        return False
    except Exception:  # runs after commit: nothing may escape; the job retries
        log.exception("refund %s failed unexpectedly; kept open", key)
        _keep_open(app, key)
        return False
    try:
        with app.db.tx():
            ledger.record_refund(app, booking_id=intent.booking_id, amount=intent.amount, payment_key=key)
            idempotency.finish(app, key, status="captured", gateway_ref=result.ref)
            app.events.emit("payment.refunded", {
                "booking_id": intent.booking_id, "payment_id": intent.id, "kind": "refund",
                "amount": intent.amount, "key": key, "reason": "",
            })
    except RoombookError:
        # The bank already refunded; the next retry finds the key through lookup().
        _keep_open(app, key)
        return False
    return True


def _keep_open(app: App, key: str) -> None:
    with app.db.tx():
        idempotency.finish(app, key, status="unknown")


def settle_open(app: App) -> int:
    """settle() every idempotency.list_open(app, "refund"); returns how many got captured."""
    return sum(1 for intent in idempotency.list_open(app, "refund") if settle(app, intent.key))
