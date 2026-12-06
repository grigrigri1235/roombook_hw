"""The ledger: money that really moved. Append-only. FROZEN API.

Invariant (check_invariant): for every booking,
    charges - refunds == (price if status in lifecycle.PAID else 0)
except while a refund intent for it is open (status "started"/"unknown"), when
    charges - refunds - open_refund == 0.
Writes are idempotent: the same (kind, payment_key) is recorded once; a repeat returns
the existing entry. Call inside the caller's db.tx().
Open refund intents are read with payments.idempotency.list_open(app, "refund"), never
from the payments repo.
"""

from __future__ import annotations

from roombook.bookings import lifecycle
from roombook.core import clock, ids
from roombook.core.errors import ValidationError
from roombook.core.models import LedgerEntry
from roombook.core.registry import App
from roombook.payments import idempotency
from roombook.storage.repos import ledger as repo


def _record(app: App, kind: str, booking_id: str, amount: int, payment_key: str) -> LedgerEntry:
    if amount <= 0:
        raise ValidationError(f"ledger {kind} must be positive, got {amount}")
    with app.db.tx():
        existing = repo.find_by_key(app.db, kind, payment_key)
        if existing is not None:
            return existing
        lifecycle.get_booking(app, booking_id)  # NotFound for an unknown booking
        if kind == "refund":
            charged = repo.sum_kind(app.db, booking_id, "charge")
            refunded = repo.sum_kind(app.db, booking_id, "refund")
            if refunded + amount > charged:
                raise ValidationError(
                    f"refund {amount} for {booking_id} exceeds charges {charged} (already refunded {refunded})"
                )
        entry = LedgerEntry(ids.new_id(app.db, "ledger"), booking_id, kind, amount, payment_key, clock.now())
        return repo.insert(app.db, entry)


def record_charge(app: App, *, booking_id: str, amount: int, payment_key: str) -> LedgerEntry:
    return _record(app, "charge", booking_id, amount, payment_key)


def record_refund(app: App, *, booking_id: str, amount: int, payment_key: str) -> LedgerEntry:
    """Refunds never exceed charges for the booking (ValidationError otherwise)."""
    return _record(app, "refund", booking_id, amount, payment_key)


def balance(app: App, booking_id: str) -> int:
    """charges - refunds for one booking."""
    return repo.sum_kind(app.db, booking_id, "charge") - repo.sum_kind(app.db, booking_id, "refund")


def total(app: App) -> int:
    """charges - refunds over all bookings."""
    return sum(charges - refunds for charges, refunds in repo.sums_by_booking(app.db).values())


def entries(app: App, booking_id: str | None = None) -> list[LedgerEntry]:
    """In order of (at, id)."""
    return repo.list_entries(app.db, booking_id)


def check_invariant(app: App) -> list[str]:
    """One message per booking that breaks the invariant; [] when balanced."""
    sums = repo.sums_by_booking(app.db)
    open_refund: dict[str, int] = {}
    for intent in idempotency.list_open(app, "refund"):
        open_refund[intent.booking_id] = open_refund.get(intent.booking_id, 0) + intent.amount
    out: list[str] = []
    for b in lifecycle.list_bookings(app):
        charges, refunds = sums.get(b.id, (0, 0))
        net, pending = charges - refunds, open_refund.get(b.id, 0)
        if refunds > charges:
            out.append(f"{b.id}: refunds {refunds} exceed charges {charges}")
        elif pending:
            if net != pending:
                out.append(f"{b.id}: net {net} != open refund {pending}")
        else:
            want = b.price if b.status in lifecycle.PAID else 0
            if net != want:
                out.append(f"{b.id} ({b.status}): charges - refunds = {net}, want {want}")
    return out
