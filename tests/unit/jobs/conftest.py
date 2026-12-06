"""Fixtures for the jobs tests. Lifecycle check-in (bookings-lifecycle, built in parallel) is
faked by writing checked_in_at directly; statuses still move only through lifecycle.transition."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import pytest

from roombook.bookings import lifecycle
from roombook.core.models import Booking, BookingStatus, Role, User
from roombook.core.registry import App
from roombook.users import accounts

D = "2026-03-02"  # the FakeClock starts on this Monday at 07:00


def at(hhmm: str, day: str = D) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmm}:00")


@pytest.fixture
def student(app: App) -> User:
    return accounts.create_user(app, email="stu@campus.example", name="Stu", role=Role.STUDENT)[0]


@pytest.fixture
def make_booking(app: App, student: User) -> Callable[..., Booking]:
    """make_booking("09:00", "10:00", status=CONFIRMED, room="A101") -> a booking in that state."""

    def _make(start: str, end: str, *, status: BookingStatus = BookingStatus.HELD, room: str = "A101", day: str = D) -> Booking:
        b = lifecycle.create(app, user=student, room_id=room, start=at(start, day), end=at(end, day))
        if status == BookingStatus.CONFIRMED:
            b = lifecycle.transition(app, b.id, BookingStatus.CONFIRMED, by=None)
        elif status != BookingStatus.HELD:
            raise ValueError(status)
        return b

    return _make


@pytest.fixture
def check_in(app: App) -> Callable[[str], None]:
    def _check_in(booking_id: str) -> None:
        app.db.execute("UPDATE bookings SET checked_in_at = ? WHERE id = ?", (app.clock.now().isoformat(), booking_id))

    return _check_in


@pytest.fixture
def status_of(app: App) -> Callable[[str], BookingStatus]:
    return lambda booking_id: lifecycle.get_booking(app, booking_id).status


@pytest.fixture
def dt() -> Callable[..., datetime]:
    return at
