"""bookings.quotas: weekly/daily minutes, live-booking limit, usage report, and how policy reports them."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import pytest

from roombook.bookings import lifecycle, quotas
from roombook.core.errors import PolicyDenied, QuotaExceeded
from roombook.core.models import BookingStatus as S
from roombook.core.models import Role, User
from roombook.core.registry import App

pytestmark = pytest.mark.usefixtures("flat_pricing")

Mk = Callable[..., User]
At = Callable[..., datetime]


@pytest.fixture
def app_config() -> dict[str, Any]:
    return {"quotas": {"student_minutes_per_week": 240, "student_live_bookings": 3, "staff_minutes_per_week": 300}}


def test_minutes_used_counts_live_and_paid_but_not_cancelled(app: App, mk: Mk, at: At) -> None:
    u = mk()
    a = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    b = lifecycle.create(app, user=u, room_id="A101", start=at(11), end=at(12, 30))
    c = lifecycle.create(app, user=u, room_id="A101", start=at(14), end=at(15))
    lifecycle.transition(app, a.id, S.CONFIRMED, by=None)
    lifecycle.transition(app, c.id, S.CANCELLED, by=u)
    assert quotas.minutes_used(app, u.id, date(2026, 3, 4)) == 60 + 90  # any day of the week
    lifecycle.transition(app, a.id, S.NO_SHOW, by=None)
    assert quotas.minutes_used(app, u.id, date(2026, 3, 2)) == 150  # a no-show keeps its minutes
    lifecycle.transition(app, b.id, S.EXPIRED, by=None)
    assert quotas.minutes_used(app, u.id, date(2026, 3, 2)) == 60  # expired frees them


def test_weeks_are_iso_weeks_by_start(app: App, mk: Mk, at: At) -> None:
    u = mk()
    lifecycle.create(app, user=u, room_id="A101", start=at(9, day=8), end=at(10, day=8))  # Sunday
    lifecycle.create(app, user=u, room_id="A101", start=at(9, day=9), end=at(10, day=9))  # next Monday
    assert quotas.minutes_used(app, u.id, date(2026, 3, 2)) == 60
    assert quotas.minutes_used(app, u.id, date(2026, 3, 9)) == 60


def test_exclude_skips_one_booking(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    assert quotas.minutes_used(app, u.id, date(2026, 3, 2), exclude=b.id) == 0
    assert quotas.live_count(app, u.id, exclude=b.id) == 0


def test_weekly_quota_blocks_the_booking_that_goes_over(app: App, mk: Mk, at: At) -> None:
    u = mk()
    lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(11))
    lifecycle.create(app, user=u, room_id="A101", start=at(12), end=at(14))  # 240 used: at the limit
    with pytest.raises(QuotaExceeded, match="minutes this week"):
        lifecycle.create(app, user=u, room_id="A101", start=at(15), end=at(15, 30))
    assert quotas.minutes_used(app, u.id, date(2026, 3, 2)) == 240


def test_quota_exceeded_is_a_policy_denied_with_all_reasons(app: App, mk: Mk, at: At) -> None:
    u = mk()
    with pytest.raises(PolicyDenied) as err:
        lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(14))  # 300 min: length AND quota
    assert isinstance(err.value, QuotaExceeded)
    assert len(err.value.reasons) == 2


def test_live_booking_limit_ignores_ended_bookings(app: App, mk: Mk, at: At) -> None:
    u = mk()
    for h in (8, 10, 12):
        lifecycle.create(app, user=u, room_id="A101", start=at(h), end=at(h + 1))
    with pytest.raises(QuotaExceeded, match="3 live bookings"):
        lifecycle.create(app, user=u, room_id="A101", start=at(14), end=at(15))
    app.clock.advance(hours=4)  # 11:00: the 8:00 and 10:00 bookings have ended
    assert quotas.live_count(app, u.id) == 1
    assert lifecycle.create(app, user=u, room_id="A101", start=at(14), end=at(15)).status == S.HELD


def test_staff_have_a_weekly_limit_and_no_live_limit(app: App, mk: Mk, at: At) -> None:
    staff = mk(Role.STAFF)
    for h in (8, 10, 12, 14):
        lifecycle.create(app, user=staff, room_id="A101", start=at(h), end=at(h + 1))
    assert quotas.live_count(app, staff.id) == 4
    with pytest.raises(QuotaExceeded):
        lifecycle.create(app, user=staff, room_id="A101", start=at(16), end=at(17, 30))  # 240 + 90 > 300


def test_admins_have_no_quota(app: App, mk: Mk, at: At) -> None:
    admin = mk(Role.ADMIN)
    assert quotas.limits_for(app, Role.ADMIN) == quotas.Limits(None, None, None)
    for h in range(8, 20, 2):
        lifecycle.create(app, user=admin, room_id="A101", start=at(h), end=at(h + 1))
    assert quotas.quota_reasons(app, admin, at(20), at(22)) == []


@pytest.mark.parametrize("app_config", [{"quotas": {"student_minutes_per_day": 90}}])
def test_daily_window_is_optional_and_per_start_day(app: App, mk: Mk, at: At) -> None:
    u = mk()
    lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10, 30))
    with pytest.raises(QuotaExceeded, match="that day"):
        lifecycle.create(app, user=u, room_id="A101", start=at(12), end=at(12, 30))
    lifecycle.create(app, user=u, room_id="A101", start=at(12, day=3), end=at(13, day=3))  # next day is fine
    assert quotas.minutes_used_on(app, u.id, date(2026, 3, 2)) == 90


def test_no_daily_limit_by_default(app: App) -> None:
    assert quotas.limits_for(app, Role.STUDENT).day_minutes is None


def test_usage_report(app: App, mk: Mk, at: At) -> None:
    u = mk()
    lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    lifecycle.create(app, user=u, room_id="A101", start=at(11), end=at(11, 30), source="web")
    rep = quotas.usage_report(app, u)  # default: the clock's today
    assert (rep.week_start, rep.week_minutes, rep.week_limit, rep.week_left) == (date(2026, 3, 2), 90, 240, 150)
    assert (rep.day_minutes, rep.day_limit, rep.live_bookings, rep.live_limit) == (90, None, 2, 3)
    other = quotas.usage_report(app, u, date(2026, 3, 10))
    assert (other.week_minutes, other.week_start) == (0, date(2026, 3, 9))
    assert quotas.usage_report(app, mk(Role.ADMIN)).week_left is None


def test_limits_for_uses_role_ranks(app: App) -> None:
    assert quotas.limits_for(app, Role.ADMIN) == quotas.Limits(None, None, None)
    assert quotas.limits_for(app, Role.STAFF).live_bookings is None
    assert quotas.limits_for(app, Role.STUDENT).live_bookings is not None
