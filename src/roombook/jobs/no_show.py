"""confirmed, not checked in, now >= start + bookings.no_show_grace_minutes -> no_show.
confirmed, checked in, now >= end -> completed."""

from __future__ import annotations

import logging
from datetime import timedelta

from roombook.bookings import lifecycle
from roombook.core import clock
from roombook.core.models import Booking, BookingStatus
from roombook.core.registry import App

log = logging.getLogger("roombook.jobs")


def _target(b: Booking, grace: timedelta) -> BookingStatus | None:
    """The status a confirmed booking should have now, or None to leave it."""
    now = clock.now()
    if b.checked_in_at is not None:
        return BookingStatus.COMPLETED if now >= b.end else None
    return BookingStatus.NO_SHOW if now >= b.start + grace else None


def due_changes(app: App) -> list[tuple[Booking, BookingStatus]]:
    """(booking, new status) for every confirmed booking run() would move now, in start order."""
    grace = timedelta(minutes=int(app.config.get("bookings.no_show_grace_minutes")))
    # Bookings starting later than now can neither be no_show nor completed.
    started = lifecycle.list_bookings(app, status={BookingStatus.CONFIRMED}, end=clock.now() + timedelta(seconds=1))
    pairs = ((b, _target(b, grace)) for b in started)
    return [(b, to) for b, to in pairs if to is not None]


def run(app: App) -> int:
    """Returns how many bookings changed. Only confirmed bookings are looked at, in start
    order. Each change is its own transaction (one failing handler skips that booking only).
    Check-in is allowed until the end, so an owner who checks in after the grace but before
    this job ran is not marked no_show; once marked, the status is final."""
    grace = timedelta(minutes=int(app.config.get("bookings.no_show_grace_minutes")))
    changed = 0
    for candidate, _ in due_changes(app):
        try:
            with app.db.tx():
                b = lifecycle.get_booking(app, candidate.id)
                target = _target(b, grace) if b.status == BookingStatus.CONFIRMED else None
                if target is None:
                    continue
                reason = "not checked in" if target == BookingStatus.NO_SHOW else "ended"
                lifecycle.transition(app, b.id, target, by=None, reason=reason)
            changed += 1
        except Exception:  # noqa: BLE001 - one bad booking must not block the others
            log.exception("no_show: booking %s skipped", candidate.id)
    return changed
