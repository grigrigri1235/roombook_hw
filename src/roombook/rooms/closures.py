"""Closures: a room (or every room) is shut for a time range.

add_closure, in ONE transaction and in this order: insert the closure row (so a handler
reacting to the cancels, e.g. a waitlist, already sees the slot closed); cancel every
LIVE booking that overlaps [start, end) (no cleaning buffer) through
bookings.lifecycle.transition(..., CANCELLED, by=None (the system), reason="room closed");
then emit room.closed.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from roombook.core import clock, ids
from roombook.core.errors import Forbidden, ValidationError
from roombook.core.models import Booking, BookingStatus, Closure, User
from roombook.core.registry import App
from roombook.rooms import catalog
from roombook.storage.repos import rooms as repo
from roombook.users import roles

CANCEL_REASON = "room closed"


def add_closure(app: App, *, room_id: str | None, start: datetime, end: datetime, reason: str, by: User) -> Closure:
    """Staff/admin only (Forbidden otherwise). ValidationError for an empty range or reason,
    NotFound for an unknown room. Every live booking it overlaps that has not ended is cancelled (refunds follow
    from booking.cancelled); expired, completed and earlier-cancelled ones stay as they are."""
    from roombook.bookings import lifecycle

    if not roles.is_staff(by):
        raise Forbidden("only staff may close rooms")
    if end <= start:
        raise ValidationError("a closure must end after it starts")
    if end <= clock.now():
        raise ValidationError("a closure cannot end in the past")
    if not reason.strip():
        raise ValidationError("a closure needs a reason")
    with app.db.tx():
        if room_id is not None:
            catalog.get_room(app, room_id)
        closure = Closure(ids.new_id(app.db, "closure"), room_id, start, end, reason.strip(), by.id, clock.now())
        repo.insert_closure(app.db, closure)
        for b in affected_bookings(app, room_id, start, end):
            lifecycle.transition(app, b.id, BookingStatus.CANCELLED, by=None, reason=CANCEL_REASON)  # the system closes, not an owner-style cancel (audit #8)
        app.events.emit(
            "room.closed",
            {
                "closure_id": closure.id, "room_id": room_id, "reason": closure.reason,
                "start": start.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"),
            },
        )
    return closure


def affected_bookings(app: App, room_id: str | None, start: datetime, end: datetime) -> list[Booking]:
    """Live bookings that overlap [start, end) in the room (every room when room_id is None).
    No cleaning buffer: a booking ending exactly at `start` is not affected. Bookings that
    already ended (end <= now) are never affected."""
    from roombook.bookings import lifecycle

    live = lifecycle.list_bookings(app, room_id=room_id, status=set(lifecycle.LIVE), start=start, end=end)
    now = clock.now()
    return [b for b in live if b.end > now]


def closures_on(app: App, day: date, room_id: str | None = None) -> list[Closure]:
    """Closures overlapping `day`; with room_id, that room's own plus all-rooms ones."""
    start = datetime(day.year, day.month, day.day)
    return repo.closures_overlapping(app.db, start, start + timedelta(days=1), room_id)


def closures_between(app: App, start: datetime, end: datetime, room_id: str | None = None) -> list[Closure]:
    """Closures overlapping [start, end), same room rule as closures_on."""
    return repo.closures_overlapping(app.db, start, end, room_id)


def is_closed(app: App, room_id: str, start: datetime, end: datetime) -> bool:
    """True when a closure of the room (or of every room) overlaps [start, end)."""
    return bool(repo.closures_overlapping(app.db, start, end, room_id))
