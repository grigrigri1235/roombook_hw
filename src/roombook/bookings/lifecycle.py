"""The booking state machine. The ONLY code that writes bookings.status.

    (new) --create--> pending   if policy.needs_approval(), expires_at = now + approval_within_hours
    (new) --create--> held      otherwise, expires_at = now + pay_within_minutes
    pending   -> held       staff/admin approve (expires_at restarts: now + pay_within_minutes)
    held      -> pending    edit_booking moved it into a room that needs approval (expires_at = now + approval_within_hours)
    pending   -> cancelled  owner or staff
    pending   -> expired    system (jobs/expire_unpaid), now >= expires_at
    held      -> confirmed  system, only from payments.pay (charge captured, or price 0)
    held      -> cancelled  owner or staff (nothing was charged)
    held      -> expired    system (jobs/expire_unpaid), now >= expires_at
    confirmed -> cancelled  owner (policy cancel cutoff) or staff; refund follows (payments)
    confirmed -> no_show    system (jobs/no_show), not checked in by start + grace
    confirmed -> completed  system (jobs/no_show), checked in and now >= end
Every change: status, version+1, updated_at, expires_at (None unless pending/held),
one booking_history row, then emit "booking.<to>" (BookingPayload), all in one tx.

Around the machine (all of them go through transition(), so history, events, mail and
refunds stay consistent):
- approve() / reject(): staff decide on a pending booking (reject = cancel with a reason).
- edit_booking(): move a live booking to another range or room, re-checked and re-priced.
  It is not a status change: no version bump, no booking.<status> event; one history row
  with from_status == to_status, then emit "booking.edited" (BookingEditedPayload; notify
  mails the owner from it).
- check_in(): the owner arrives. The sweeps (expire, no-show, complete) live in jobs/, which
  call transition(by=None); there is no second copy here.
- history(): the audit trail (booking_history rows).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from roombook.bookings import dates
from roombook.core import clock, ids
from roombook.core.errors import (
    Forbidden,
    InvalidTransition,
    NotFound,
    PolicyDenied,
    RoombookError,
    ValidationError,
)
from roombook.core.models import Booking, BookingStatus, PriceLine, User
from roombook.core.registry import App
from roombook.storage.repos import bookings as repo

log = logging.getLogger(__name__)
S = BookingStatus
TRANSITIONS: dict[BookingStatus, frozenset[BookingStatus]] = {
    S.PENDING: frozenset({S.HELD, S.CANCELLED, S.EXPIRED}),
    S.HELD: frozenset({S.CONFIRMED, S.CANCELLED, S.EXPIRED, S.PENDING}),  # held -> pending only via edit_booking
    S.CONFIRMED: frozenset({S.CANCELLED, S.NO_SHOW, S.COMPLETED}),
    S.CANCELLED: frozenset(),
    S.EXPIRED: frozenset(),
    S.NO_SHOW: frozenset(),
    S.COMPLETED: frozenset(),
}
INITIAL: frozenset[BookingStatus] = frozenset({S.PENDING, S.HELD})  # what create() may return
LIVE: frozenset[BookingStatus] = frozenset({S.PENDING, S.HELD, S.CONFIRMED})  # block the slot
PAID: frozenset[BookingStatus] = frozenset({S.CONFIRMED, S.COMPLETED, S.NO_SHOW})  # money kept
SYSTEM_ONLY: frozenset[BookingStatus] = frozenset({S.CONFIRMED, S.EXPIRED, S.NO_SHOW, S.COMPLETED})


def can_transition(frm: BookingStatus, to: BookingStatus) -> bool:
    return to in TRANSITIONS[frm]


def create(
    app: App,
    *,
    user: User,
    room_id: str,
    start: datetime,
    end: datetime,
    source: str = "web",
    hold_minutes: int | None = None,
) -> Booking:
    """Create a booking in one tx, checks in this order (the first failure wins):
    1. rooms.catalog.get_room (NotFound);
    2. policy.check(action="create") (PolicyDenied / QuotaExceeded: roles, limits, quotas,
       the policy.checks hook chain);
    3. rooms.availability.assert_bookable (NotFound if inactive, ValidationError for grid/
       hours/day, SlotTaken);
    4. pricing.quote(); insert row + price_lines + history; emit booking.created.
    Any RoombookError emits booking.create_failed after the rollback, then is re-raised.
    hold_minutes (plugins, e.g. a waitlist offer) skips approval only: the booking starts
    held with expires_at = now + hold_minutes. Roles and quotas still apply."""
    from roombook.bookings import policy, pricing
    from roombook.rooms import availability, catalog

    try:
        with app.db.tx():
            room = catalog.get_room(app, room_id)
            policy.check(app, policy.PolicyContext(app, "create", user, room, start, end))
            availability.assert_bookable(app, room_id, start, end)
            quote = pricing.quote(app, room, start, end, user)
            now = clock.now()
            if hold_minutes is not None:
                status, expires = S.HELD, now + timedelta(minutes=hold_minutes)
            elif policy.needs_approval(app, user, room):
                status, expires = S.PENDING, now + timedelta(hours=int(app.config.get("bookings.approval_within_hours")))
            else:
                status, expires = S.HELD, now + timedelta(minutes=int(app.config.get("bookings.pay_within_minutes")))
            booking = Booking(
                ids.new_id(app.db, "booking"), room_id, user.id, start, end, status, quote.total,
                now, now, expires, None, 1, source,
            )
            repo.insert(app.db, booking)
            repo.insert_price_lines(app.db, booking.id, quote.lines)
            by_id = user.id if source in ("web", "legacy") else None  # plugin-made = system
            repo.add_history(app.db, booking.id, None, str(status), by_id, "", now)
            app.events.emit("booking.created", _payload(booking, None, by_id, ""))
    except RoombookError as exc:  # the tx (or savepoint) is rolled back here
        _emit_create_failed(app, user, room_id, start, end, source, exc)
        raise
    return booking


def transition(
    app: App, booking_id: str, to: BookingStatus, *, by: User | None, reason: str = ""
) -> Booking:
    """Move a booking to `to`. by=None means the system (job, payment, plugin).
    Raises NotFound, InvalidTransition (not in TRANSITIONS, a SYSTEM_ONLY target with
    by set, or HELD after the approval deadline, like pay() after the pay deadline). policy.check runs only when by is set, with the action from the target:
    CANCELLED -> "cancel", HELD -> "approve" (PolicyDenied, 403). by=None skips policy;
    it may move to any target in TRANSITIONS. Returns the updated booking.
    Runs inside one db.tx() (joins the caller's)."""
    from roombook.bookings import policy
    from roombook.rooms import catalog

    to = BookingStatus(to)
    with app.db.tx():
        b = get_booking(app, booking_id)
        if not can_transition(b.status, to) or (by is not None and to in SYSTEM_ONLY):
            raise InvalidTransition(f"booking {b.id} cannot go from {b.status} to {to}")
        if to == S.HELD and b.expires_at is not None and clock.now() >= b.expires_at:
            raise InvalidTransition(f"booking {b.id} passed its approval deadline and is about to expire")
        if by is not None:
            action: policy.Action = "cancel" if to == S.CANCELLED else "approve"
            room = catalog.get_room(app, b.room_id)
            policy.check(app, policy.PolicyContext(app, action, by, room, b.start, b.end, b))
        now = clock.now()
        expires = None
        if to == S.HELD:
            expires = now + timedelta(minutes=int(app.config.get("bookings.pay_within_minutes")))
        elif to == S.PENDING:
            expires = now + timedelta(hours=int(app.config.get("bookings.approval_within_hours")))
        cur = app.db.execute(
            "UPDATE bookings SET status = ?, version = version + 1, updated_at = ?, expires_at = ? WHERE id = ? AND version = ?",
            (str(to), now.isoformat(), expires.isoformat() if expires else None, b.id, b.version),
        )
        if cur.rowcount != 1:  # unreachable while one tx holds the write lock; kept as a guard
            raise InvalidTransition(f"booking {b.id} changed meanwhile")
        by_id = by.id if by else None
        repo.add_history(app.db, b.id, str(b.status), str(to), by_id, reason, now)
        after = get_booking(app, b.id)
        app.events.emit(f"booking.{to}", _payload(after, b.status, by_id, reason))
    return after


def check_in(app: App, booking_id: str, *, by: User) -> Booking:
    """The owner checks in a confirmed booking from start - bookings.checkin_early_minutes
    to end. Emits booking.checked_in (no status change, no history row).
    Errors: NotFound; Forbidden (not the owner, staff included); InvalidTransition (status
    not confirmed); ValidationError (outside the window). A repeat check-in returns the
    booking unchanged and emits nothing."""
    with app.db.tx():
        b = get_booking(app, booking_id)
        if b.user_id != by.id:
            raise Forbidden("only the owner can check in")
        if b.status != S.CONFIRMED:
            raise InvalidTransition(f"booking {b.id} is {b.status} and cannot be checked in")
        if b.checked_in_at is not None:
            return b
        now = clock.now()
        opens = b.start - timedelta(minutes=int(app.config.get("bookings.checkin_early_minutes")))
        if not opens <= now < b.end:
            raise ValidationError(f"check-in is open from {dates.format_api_datetime(opens)} to {dates.format_api_datetime(b.end)}")
        repo.set_checked_in(app.db, b.id, now)
        after = get_booking(app, b.id)
        app.events.emit("booking.checked_in", _payload(after, b.status, by.id, ""))
    return after


def get_booking(app: App, booking_id: str) -> Booking:
    """The booking, or NotFound."""
    b = repo.get(app.db, booking_id)
    if b is None:
        raise NotFound(f"no booking {booking_id}")
    return b


def list_bookings(
    app: App,
    *,
    user_id: str | None = None,
    room_id: str | None = None,
    status: set[BookingStatus] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[Booking]:
    """Matching bookings ordered by start, id. start/end keep bookings that overlap
    [start, end) (booking.end > start and booking.start < end)."""
    return repo.find(app.db, user_id=user_id, room_id=room_id, statuses=status, start=start, end=end)


def get_price_lines(app: App, booking_id: str) -> list[PriceLine]:
    """The lines the booking was priced with, in position order (NotFound if no booking)."""
    get_booking(app, booking_id)
    return repo.price_lines(app.db, booking_id)


def _emit_create_failed(
    app: App, user: User, room_id: str, start: datetime, end: datetime, source: str, exc: RoombookError
) -> None:
    """CreateFailedPayload. A handler error is logged, never sent: the caller gets `exc`."""
    payload = {"user_id": user.id, "room_id": room_id, "start": dates.to_db(start), "end": dates.to_db(end),
               "code": exc.code, "source": source}
    try:
        app.events.emit("booking.create_failed", payload)
    except Exception:
        log.exception("booking.create_failed handler failed")


def _payload(b: Booking, frm: BookingStatus | None, by_user_id: str | None, reason: str) -> dict[str, object]:
    """BookingPayload (core/events.py)."""
    return {
        "booking_id": b.id, "room_id": b.room_id, "user_id": b.user_id,
        "start": b.start.isoformat(timespec="seconds"), "end": b.end.isoformat(timespec="seconds"),
        "status": str(b.status), "from_status": str(frm) if frm else None, "price": b.price,
        "by_user_id": by_user_id, "reason": reason, "source": b.source,
    }


# ---------------------------------------------------------------- staff decisions
def approve(app: App, booking_id: str, *, by: User) -> Booking:
    """Staff/admin approve a pending booking: pending -> held, the pay deadline restarts
    (the owner is mailed by notify on booking.held). PolicyDenied for a student,
    InvalidTransition unless the booking is pending."""
    with app.db.tx():
        b = get_booking(app, booking_id)
        if b.status != S.PENDING:
            raise InvalidTransition(f"booking {b.id} is {b.status}, only pending bookings are approved")
        return transition(app, b.id, S.HELD, by=by, reason="approved")


def reject(app: App, booking_id: str, *, by: User, reason: str) -> Booking:
    """Staff/admin say no to a pending booking: pending -> cancelled, with a mandatory
    reason that is stored as "rejected: <reason>" in the history and shown in the mail.
    ValidationError for an empty reason, PolicyDenied for a student, InvalidTransition
    unless the booking is pending (a held or confirmed one is cancelled, not rejected)."""
    from roombook.bookings import policy
    from roombook.rooms import catalog

    if not reason.strip():
        raise ValidationError("a rejection needs a reason")
    with app.db.tx():
        b = get_booking(app, booking_id)
        if b.status != S.PENDING:
            raise InvalidTransition(f"booking {b.id} is {b.status}, only pending bookings are rejected")
        room = catalog.get_room(app, b.room_id)
        policy.check(app, policy.PolicyContext(app, "reject", by, room, b.start, b.end, b))
        return transition(app, b.id, S.CANCELLED, by=by, reason=f"rejected: {reason.strip()}")


# ---------------------------------------------------------------- edit / move
def edit_booking(
    app: App,
    booking_id: str,
    *,
    by: User,
    start: datetime | None = None,
    end: datetime | None = None,
    room_id: str | None = None,
) -> Booking:
    """Move a live booking to another range and/or room (omitted = unchanged), in one tx.
    Checks, the first failure wins: NotFound; InvalidTransition (not pending/held/
    confirmed, or a pending/held one past expires_at, as pay() refuses); ValidationError (nothing changes); policy "edit" (owner or staff, create
    limits and quotas for the new range, a started booking or a student's confirmed one
    inside the cancel cutoff is refused); PolicyDenied (a confirmed booking moves into a room that
    needs approval); rooms.availability.assert_bookable(exclude_booking_id=this booking)
    for the new range (SlotTaken, ValidationError, NotFound for an inactive room).
    Then it is re-priced with pricing.quote() for the OWNER. Pending and held bookings take
    the new price and lines (no money has moved). A confirmed booking is paid: a changed
    price would break the ledger invariant (charges - refunds == price), so only a move
    at the SAME price is allowed, otherwise ValidationError (cancel and rebook). Delta
    charges and partial refunds were declined (docs/domain_rules.md, section 3).
    The deadline (expires_at) is not extended, except when a room change flips the approval
    need: pending -> held (normal pay deadline) or held -> pending (approval deadline), via
    transition(); a confirmed booking into a room needing approval is PolicyDenied. Returns the updated booking."""
    from roombook.bookings import policy, pricing
    from roombook.rooms import availability, catalog
    from roombook.users import accounts

    with app.db.tx():
        b = get_booking(app, booking_id)
        if b.status not in LIVE:
            raise InvalidTransition(f"booking {b.id} is {b.status} and cannot be edited")
        new_room, new_start, new_end = room_id or b.room_id, start or b.start, end or b.end
        if (new_room, new_start, new_end) == (b.room_id, b.start, b.end):
            raise ValidationError("nothing to change")
        room = catalog.get_room(app, new_room)
        policy.check(app, policy.PolicyContext(app, "edit", by, room, new_start, new_end, b))
        if b.expires_at is not None and clock.now() >= b.expires_at:
            raise InvalidTransition(f"booking {b.id} passed its deadline and is about to expire; it cannot be edited")
        owner = by if by.id == b.user_id else accounts.get_user(app, b.user_id)
        if new_room != b.room_id and b.status == S.CONFIRMED and policy.needs_approval(app, owner, room):
            raise PolicyDenied([f"room {new_room} needs staff approval: cancel and book it again"])
        availability.assert_bookable(app, new_room, new_start, new_end, exclude_booking_id=b.id)
        quote = pricing.quote(app, room, new_start, new_end, owner)
        if b.status == S.CONFIRMED and quote.total != b.price:
            raise ValidationError(
                f"the new range costs {quote.total} but {b.price} was paid; "
                "only moves at the same price are allowed, cancel and book again"
            )
        now = clock.now()
        after = replace(b, room_id=new_room, start=new_start, end=new_end, price=quote.total, updated_at=now)
        repo.update_slot(app.db, after)
        repo.replace_price_lines(app.db, b.id, quote.lines)
        note = f"edited: {_where(b)} -> {_where(after)}"
        repo.add_history(app.db, b.id, str(b.status), str(b.status), by.id, note, now)
        app.events.emit("booking.edited", _edited_payload(b, after, by.id))
        if new_room != b.room_id and b.status in (S.PENDING, S.HELD):
            needs = policy.needs_approval(app, owner, room)
            if b.status == S.PENDING and not needs:
                after = transition(app, b.id, S.HELD, by=None, reason="edited: new room needs no approval")
            elif b.status == S.HELD and needs:
                after = transition(app, b.id, S.PENDING, by=None, reason="edited: new room needs approval")
    return after


def _where(b: Booking) -> str:
    return f"{b.room_id} {dates.format_api_range(b.start, b.end)}"


def _edited_payload(old: Booking, new: Booking, by_user_id: str) -> dict[str, object]:
    """BookingEditedPayload (core/events.py)."""
    return _payload(new, new.status, by_user_id, "") | {
        "old_room_id": old.room_id, "old_start": old.start.isoformat(timespec="seconds"),
        "old_end": old.end.isoformat(timespec="seconds"), "old_price": old.price,
    }


# ---------------------------------------------------------------- history
@dataclass(frozen=True)
class HistoryEntry:
    """One audit row. from_status is None for creation; from == to means an edit."""

    booking_id: str
    from_status: BookingStatus | None
    to_status: BookingStatus
    by_user_id: str | None  # None = system
    reason: str
    at: datetime


def _entry(row: dict[str, object]) -> HistoryEntry:
    frm = row["from_status"]
    return HistoryEntry(
        str(row["booking_id"]), BookingStatus(str(frm)) if frm else None, BookingStatus(str(row["to_status"])),
        str(row["by_user_id"]) if row["by_user_id"] else None, str(row["reason"]), datetime.fromisoformat(str(row["at"])),
    )


def history(app: App, booking_id: str) -> list[HistoryEntry]:
    """The booking's audit trail, oldest first (NotFound if no booking)."""
    get_booking(app, booking_id)
    return [_entry(r) for r in repo.history(app.db, booking_id)]
