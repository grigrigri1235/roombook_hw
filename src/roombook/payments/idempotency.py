"""Payment intents keyed by idempotency key (payments table).

Keys are derived, never random: charge key = "charge-<booking_id>",
refund key = "refund-<booking_id>". One charge and at most one refund per booking.
"""

from __future__ import annotations

from roombook.core import clock, ids
from roombook.core.errors import NotFound, ValidationError
from roombook.core.models import Payment
from roombook.core.registry import App
from roombook.storage.repos import payments as repo

KINDS = ("charge", "refund")
STATUSES = ("captured", "declined", "unknown")


def charge_key(booking_id: str) -> str:
    return f"charge-{booking_id}"


def refund_key(booking_id: str) -> str:
    return f"refund-{booking_id}"


def begin(app: App, *, key: str, booking_id: str, kind: str, amount: int) -> Payment:
    """Insert the intent (status "started") or return the existing one for `key`.
    An existing "declined" intent is reset to "started" (attempts kept) so a user can pay
    again after a decline. amount > 0 (table CHECK)."""
    if kind not in KINDS:
        raise ValidationError(f"unknown payment kind {kind!r}")
    if amount <= 0:
        raise ValidationError("payment amount must be positive")
    with app.db.tx():
        existing = repo.get(app.db, key)
        if existing is not None:
            if existing.status != "declined":
                return existing
            repo.set_status(app.db, key, "started", None, False, clock.now())
            return _must_get(app, key)
        now = clock.now()
        intent = Payment(ids.new_id(app.db, "payment"), booking_id, kind, key, amount, "started", None, 0, now, now)
        return repo.insert(app.db, intent)


def get(app: App, key: str) -> Payment | None:
    return repo.get(app.db, key)


def list_open(app: App, kind: str) -> list[Payment]:
    """Intents of `kind` ("charge" | "refund") with status "started" or "unknown",
    ordered by created_at, id. The ledger (refunds.settle_open, check_invariant) and
    pay.reconcile_unknown read open intents through this."""
    if kind not in KINDS:
        raise ValidationError(f"unknown payment kind {kind!r}")
    return repo.find_open(app.db, kind)


def finish(app: App, key: str, *, status: str, gateway_ref: str | None = None) -> Payment:
    """Set status ("captured" | "declined" | "unknown"), bump attempts, updated_at."""
    if status not in STATUSES:
        raise ValidationError(f"cannot finish an intent as {status!r}")
    with app.db.tx():
        _must_get(app, key)
        repo.set_status(app.db, key, status, gateway_ref, True, clock.now())
        return _must_get(app, key)


def _must_get(app: App, key: str) -> Payment:
    intent = repo.get(app.db, key)
    if intent is None:
        raise NotFound(f"no payment intent {key}")
    return intent
