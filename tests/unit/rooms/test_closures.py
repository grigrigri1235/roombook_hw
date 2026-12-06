"""rooms.closures: staff only, cancels live bookings (no buffer), event, ordering."""

from __future__ import annotations

from datetime import datetime

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import Forbidden, NotFound, SlotTaken, ValidationError
from roombook.core.models import BookingStatus, Role, User
from roombook.core.registry import App
from roombook.rooms import availability, closures
from roombook.users import accounts


def at(h: int, m: int = 0, day: int = 2) -> datetime:
    return datetime(2026, 3, day, h, m)


@pytest.fixture
def student(app: App) -> User:
    return accounts.create_user(app, email="s@campus.example", name="S")[0]


@pytest.fixture
def staff(app: App) -> User:
    admin = accounts.ensure_admin(app)
    return accounts.create_user(app, email="st@campus.example", name="St", role=Role.STAFF, by=admin)[0]


def close(app: App, staff: User, room: str | None, start: datetime, end: datetime) -> None:
    closures.add_closure(app, room_id=room, start=start, end=end, reason="repairs", by=staff)


def test_student_cannot_close(app: App, student: User) -> None:
    with pytest.raises(Forbidden):
        closures.add_closure(app, room_id="A101", start=at(9), end=at(10), reason="x", by=student)
    assert closures.closures_on(app, at(9).date()) == []


@pytest.mark.parametrize(("start", "end", "reason"), [(at(10), at(9), "x"), (at(9), at(9), "x"), (at(9), at(10), "  ")])
def test_bad_input(app: App, staff: User, start: datetime, end: datetime, reason: str) -> None:
    with pytest.raises(ValidationError):
        closures.add_closure(app, room_id="A101", start=start, end=end, reason=reason, by=staff)


def test_unknown_room(app: App, staff: User) -> None:
    with pytest.raises(NotFound):
        close(app, staff, "Z999", at(9), at(10))


def test_closure_cancels_only_overlapping_live_bookings(app: App, student: User, staff: User) -> None:
    inside = lifecycle.create(app, user=student, room_id="A101", start=at(12), end=at(13))
    other_room = lifecycle.create(app, user=student, room_id="A102", start=at(12), end=at(13))
    before = lifecycle.create(app, user=staff, room_id="A101", start=at(10), end=at(11))  # ends when closure starts
    done = lifecycle.create(app, user=staff, room_id="A101", start=at(13, 15), end=at(14))
    lifecycle.transition(app, done.id, BookingStatus.CANCELLED, by=staff)
    close(app, staff, "A101", at(11), at(14))
    status = {b.id: b.status for b in lifecycle.list_bookings(app)}
    assert status[inside.id] == BookingStatus.CANCELLED
    assert status[before.id] == BookingStatus.HELD  # closures use no buffer
    assert status[other_room.id] == BookingStatus.HELD
    reasons = [h["reason"] for h in _history(app, inside.id)]
    assert "room closed" in reasons


def _history(app: App, booking_id: str) -> list[dict[str, object]]:
    from roombook.storage.repos import bookings as repo

    return repo.history(app.db, booking_id)


def test_all_rooms_closure_cancels_every_room(app: App, student: User, staff: User) -> None:
    a = lifecycle.create(app, user=student, room_id="A101", start=at(9), end=at(10))
    b = lifecycle.create(app, user=staff, room_id="C020", start=at(9, 30), end=at(10, 30))
    close(app, staff, None, at(10), at(11))
    assert lifecycle.get_booking(app, a.id).status == BookingStatus.HELD  # ends at 10:00 sharp
    assert lifecycle.get_booking(app, b.id).status == BookingStatus.CANCELLED


def test_confirmed_booking_is_cancelled_too(app: App, student: User, staff: User) -> None:
    b = lifecycle.create(app, user=student, room_id="A101", start=at(15), end=at(16))
    lifecycle.transition(app, b.id, BookingStatus.CONFIRMED, by=None)
    close(app, staff, "A101", at(15, 30), at(17))
    assert lifecycle.get_booking(app, b.id).status == BookingStatus.CANCELLED


def test_event_and_row_before_cancel_handlers(app: App, student: User, staff: User) -> None:
    lifecycle.create(app, user=student, room_id="A101", start=at(9), end=at(10))
    seen: list[object] = []
    app.events.on("booking.cancelled", lambda e: seen.append(availability.is_free(app, "A101", at(9), at(10))))
    app.events.on("room.closed", lambda e: seen.append(e.payload))
    close(app, staff, "A101", at(9), at(10))
    assert seen[0] is False  # the slot was already closed when the cancel event ran
    payload = seen[1]
    assert isinstance(payload, dict)
    assert payload["room_id"] == "A101" and payload["start"] == "2026-03-02T09:00:00" and payload["reason"] == "repairs"


def test_failing_handler_undoes_closure_and_cancels(app: App, student: User, staff: User) -> None:
    b = lifecycle.create(app, user=student, room_id="A101", start=at(9), end=at(10))

    def boom(event: object) -> None:
        raise RuntimeError("no")

    app.events.on("booking.cancelled", boom)
    with pytest.raises(RuntimeError):
        close(app, staff, "A101", at(9), at(10))
    assert closures.closures_on(app, at(9).date()) == []
    assert lifecycle.get_booking(app, b.id).status == BookingStatus.HELD


def test_blocks_new_bookings_and_queries(app: App, staff: User, student: User) -> None:
    close(app, staff, "A101", at(9), at(10))
    with pytest.raises(SlotTaken):
        lifecycle.create(app, user=student, room_id="A101", start=at(9, 30), end=at(10, 30))
    assert closures.is_closed(app, "A101", at(9, 30), at(9, 45))
    assert not closures.is_closed(app, "A101", at(10), at(11))
    assert not closures.is_closed(app, "A102", at(9), at(10))
    assert len(closures.closures_between(app, at(9, 59), at(10, 1), "A101")) == 1
    assert closures.closures_on(app, at(9).date(), "A101")[0].created_by == staff.id
    assert closures.closures_on(app, at(9, day=3).date()) == []


def test_past_closure_rejected(app: App, staff: User) -> None:
    app.clock.advance(hours=5)  # 12:00
    with pytest.raises(ValidationError):
        close(app, staff, "A101", at(9), at(12))
    assert closures.closures_on(app, at(9).date()) == []
    close(app, staff, "A101", at(9), at(12, 15))  # still running: fine


def test_ended_bookings_untouched_running_ones_cancelled(app: App, student: User, staff: User) -> None:
    done = lifecycle.create(app, user=staff, room_id="A101", start=at(9), end=at(10))
    running = lifecycle.create(app, user=staff, room_id="A101", start=at(11), end=at(13))
    lifecycle.transition(app, done.id, BookingStatus.CONFIRMED, by=None)
    app.clock.advance(hours=5)  # 12:00
    close(app, staff, "A101", at(8), at(14))
    assert lifecycle.get_booking(app, done.id).status == BookingStatus.CONFIRMED
    assert lifecycle.get_booking(app, running.id).status == BookingStatus.CANCELLED


@pytest.mark.parametrize("app_config", [{"policy": {"staff_cancel_cutoff_minutes": 30}}])
def test_closure_over_staffs_own_late_confirmed_booking(app: App, staff: User) -> None:
    """Audit #8: with a staff cutoff, the closure cancel is not an owner cancel and must not 403."""
    b = lifecycle.create(app, user=staff, room_id="A101", start=at(8), end=at(9))
    lifecycle.transition(app, b.id, BookingStatus.CONFIRMED, by=None)
    app.clock.advance(minutes=40)  # starts in 20 min: inside the 30 min cutoff
    close(app, staff, "A101", at(8), at(9))
    assert lifecycle.get_booking(app, b.id).status == BookingStatus.CANCELLED
