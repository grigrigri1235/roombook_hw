"""pending/held bookings with expires_at <= now -> expired (lifecycle.transition, by=None)."""

from __future__ import annotations

import logging

from roombook.bookings import lifecycle
from roombook.core import clock
from roombook.core.models import Booking, BookingStatus
from roombook.core.registry import App

log = logging.getLogger("roombook.jobs")


def overdue(app: App) -> list[Booking]:
    """Pending/held bookings whose deadline has passed, oldest deadline first (what run() would
    expire now)."""
    now = clock.now()
    waiting = lifecycle.list_bookings(app, status={BookingStatus.PENDING, BookingStatus.HELD})
    late = [b for b in waiting if b.expires_at is not None and b.expires_at <= now]
    return sorted(late, key=lambda b: (b.expires_at or now, b.id))


def run(app: App) -> int:
    """Returns how many bookings expired. Oldest deadline first. Each booking is expired in
    its own transaction: if a booking.expired handler raises, only that booking stays as it
    was (and is retried next run); the others still expire."""
    now = clock.now()
    expired = 0
    for candidate in overdue(app):
        try:
            with app.db.tx():
                # Re-read: payment or approval may have moved it since the listing.
                b = lifecycle.get_booking(app, candidate.id)
                if b.status not in (BookingStatus.PENDING, BookingStatus.HELD) or b.expires_at is None or b.expires_at > now:
                    continue
                why = "approval window passed" if b.status == BookingStatus.PENDING else "payment window passed"
                lifecycle.transition(app, b.id, BookingStatus.EXPIRED, by=None, reason=why)
            expired += 1
        except Exception:  # noqa: BLE001 - one bad booking must not block the others
            log.exception("expire_unpaid: booking %s skipped", candidate.id)
    return expired
