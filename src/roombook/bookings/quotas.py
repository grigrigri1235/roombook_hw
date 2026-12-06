"""Quotas (students and staff; admins have none). Counted over LIVE + PAID bookings
(cancelled and expired bookings free their quota).

- minutes per ISO week (Mon-Sun) of the booking's start: quotas.student_minutes_per_week,
  quotas.staff_minutes_per_week;
- optional minutes per day of the booking's start: quotas.student_minutes_per_day,
  quotas.staff_minutes_per_day (null in config/default.json; null or absent = no daily limit);
- students: at most quotas.student_live_bookings LIVE bookings that have not ended
  (end > now).
policy.check raises QuotaExceeded (403 quota_exceeded) when any reason came from here
(every quota reason starts with QUOTA_PREFIX), else PolicyDenied (403 policy_denied).
Editing a booking passes its own id as `exclude`, so the old range does not count twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from roombook.bookings import dates
from roombook.core import clock
from roombook.core.models import Booking, BookingStatus, Role, User
from roombook.core.registry import App
from roombook.storage.repos import bookings as repo
from roombook.users import roles

QUOTA_PREFIX = "quota: "
COUNTED = frozenset({
    BookingStatus.PENDING, BookingStatus.HELD, BookingStatus.CONFIRMED,
    BookingStatus.COMPLETED, BookingStatus.NO_SHOW,
})  # LIVE + PAID: a no-show keeps using the quota
LIVE = frozenset({BookingStatus.PENDING, BookingStatus.HELD, BookingStatus.CONFIRMED})


@dataclass(frozen=True)
class Limits:
    """The limits of one role. None = unlimited."""

    week_minutes: int | None
    day_minutes: int | None
    live_bookings: int | None


@dataclass(frozen=True)
class QuotaUsage:
    """What a user has used in the week and day of `on`, next to the limits (the usage report)."""

    user_id: str
    on: date
    week_start: date
    week_minutes: int
    week_limit: int | None
    day_minutes: int
    day_limit: int | None
    live_bookings: int
    live_limit: int | None

    @property
    def week_left(self) -> int | None:
        return None if self.week_limit is None else max(0, self.week_limit - self.week_minutes)


def is_quota_reason(reason: str) -> bool:
    return reason.startswith(QUOTA_PREFIX)


def limits_for(app: App, role: Role) -> Limits:
    """Limits of a role from config. Admins have none."""
    if roles.rank(role) >= roles.rank(Role.ADMIN):
        return Limits(None, None, None)
    cfg = app.config
    student = roles.rank(role) < roles.rank(Role.STAFF)
    who = "student" if student else "staff"
    day = cfg.get(f"quotas.{who}_minutes_per_day", None)
    live = int(cfg.get("quotas.student_live_bookings")) if student else None
    return Limits(int(cfg.get(f"quotas.{who}_minutes_per_week")), None if day is None else int(day), live)


def _counted(app: App, user_id: str, first: datetime, last: datetime, exclude: str | None) -> list[Booking]:
    """Counted bookings of the user whose START is in [first, last)."""
    found = repo.find(app.db, user_id=user_id, statuses=COUNTED, start=first, end=last)
    return [b for b in found if first <= b.start < last and b.id != exclude]


def _minutes(bookings: list[Booking]) -> int:
    return sum(dates.minutes_between(b.start, b.end) for b in bookings)


def minutes_used(app: App, user_id: str, week_of: date, *, exclude: str | None = None) -> int:
    """Minutes of the user's counted bookings that start in the ISO week of `week_of`."""
    first, last = dates.week_bounds(week_of)
    return _minutes(_counted(app, user_id, first, last, exclude))


def minutes_used_on(app: App, user_id: str, day: date, *, exclude: str | None = None) -> int:
    """Minutes of the user's counted bookings that start on `day`."""
    first, last = dates.day_bounds(day)
    return _minutes(_counted(app, user_id, first, last, exclude))


def live_count(app: App, user_id: str, *, exclude: str | None = None) -> int:
    """LIVE bookings of the user that have not ended yet."""
    now = clock.now()
    live = repo.find(app.db, user_id=user_id, statuses=LIVE, start=now)
    return sum(1 for b in live if b.id != exclude)


def quota_reasons(app: App, user: User, start: datetime, end: datetime, *, exclude: str | None = None) -> list[str]:
    """Reasons this new booking would break a quota; [] if fine. `exclude` = a booking id
    that is being edited (it is not counted)."""
    limits = limits_for(app, user.role)
    minutes = dates.minutes_between(start, end)
    reasons: list[str] = []
    if limits.week_minutes is not None:
        used = minutes_used(app, user.id, start.date(), exclude=exclude)
        if used + minutes > limits.week_minutes:
            reasons.append(f"{QUOTA_PREFIX}{used + minutes} of {limits.week_minutes} minutes this week")
    if limits.day_minutes is not None:
        used = minutes_used_on(app, user.id, start.date(), exclude=exclude)
        if used + minutes > limits.day_minutes:
            reasons.append(f"{QUOTA_PREFIX}{used + minutes} of {limits.day_minutes} minutes that day")
    if limits.live_bookings is not None and live_count(app, user.id, exclude=exclude) >= limits.live_bookings:
        reasons.append(f"{QUOTA_PREFIX}already {limits.live_bookings} live bookings")
    return reasons


def usage_report(app: App, user: User, on: date | None = None) -> QuotaUsage:
    """Usage next to the limits for the week and day of `on` (default: today)."""
    day = on or clock.now().date()
    limits = limits_for(app, user.role)
    return QuotaUsage(
        user.id, day, dates.week_start(day), minutes_used(app, user.id, day), limits.week_minutes,
        minutes_used_on(app, user.id, day), limits.day_minutes, live_count(app, user.id), limits.live_bookings,
    )
