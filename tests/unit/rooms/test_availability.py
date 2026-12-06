"""rooms.availability: grid, hours, one day, closures (no buffer), live bookings (with buffer)."""

from __future__ import annotations

from datetime import datetime

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import NotFound, SlotTaken, ValidationError
from roombook.core.models import BookingStatus, Closure, Room, User
from roombook.core.registry import App
from roombook.rooms import availability, catalog, closures
from roombook.storage.repos import rooms as rooms_repo
from roombook.users import accounts


def at(h: int, m: int = 0, day: int = 2) -> datetime:
    return datetime(2026, 3, day, h, m)


@pytest.fixture
def user(app: App) -> User:
    return accounts.create_user(app, email="r@campus.example", name="R")[0]


@pytest.mark.parametrize(
    ("start", "end"),
    [(at(9, 5), at(10, 5)), (at(7, 45), at(8, 45)), (at(21, 30), at(22, 15)), (at(23), at(1, day=3)), (at(10), at(9))],
)
def test_shape_errors(app: App, start: datetime, end: datetime) -> None:
    with pytest.raises(ValidationError):
        availability.assert_bookable(app, "A101", start, end)


def test_edges_of_opening_hours_are_fine(app: App) -> None:
    assert availability.is_free(app, "A101", at(8), at(9))
    assert availability.is_free(app, "A101", at(21), at(22))


def test_unknown_and_inactive_rooms(app: App) -> None:
    with pytest.raises(NotFound):
        availability.assert_bookable(app, "Z999", at(9), at(10))
    catalog.add_room(app, Room("Z100", "Old", "Z", 2, False, 15, active=False))
    assert catalog.get_room(app, "Z100").active is False
    with pytest.raises(NotFound):
        availability.assert_bookable(app, "Z100", at(9), at(10))


def test_cleaning_buffer_blocks_after_and_before(app: App, user: User) -> None:
    lifecycle.create(app, user=user, room_id="A101", start=at(9), end=at(10))
    with pytest.raises(SlotTaken):
        availability.assert_bookable(app, "A101", at(10), at(11))  # inside the 15-min buffer
    with pytest.raises(SlotTaken):
        availability.assert_bookable(app, "A101", at(8), at(9))  # its own buffer runs into 09:00
    assert availability.is_free(app, "A101", at(10, 15), at(11))
    assert availability.is_free(app, "A101", at(8), at(8, 45))
    assert availability.is_free(app, "A102", at(9), at(10))  # other room


def test_longer_buffer_room_and_cancel_frees(app: App, user: User) -> None:
    b = lifecycle.create(app, user=user, room_id="B004", start=at(9), end=at(10))
    assert not availability.is_free(app, "B004", at(10), at(11))
    lifecycle.transition(app, b.id, BookingStatus.CANCELLED, by=user)
    assert availability.is_free(app, "B004", at(9), at(10))


def test_closures_block_without_buffer(app: App, user: User) -> None:
    with app.db.tx():
        rooms_repo.insert_closure(app.db, Closure("cl_t1", "A101", at(12), at(13), "fix", user.id, at(7)))
        rooms_repo.insert_closure(app.db, Closure("cl_t2", None, at(16), at(17), "event", user.id, at(7)))
    with pytest.raises(SlotTaken):
        availability.assert_bookable(app, "A101", at(12, 30), at(13, 30))
    with pytest.raises(SlotTaken):
        availability.assert_bookable(app, "C020", at(16), at(17))  # all-rooms closure
    assert availability.is_free(app, "A101", at(11), at(12))  # ends exactly at the closure
    assert availability.is_free(app, "A101", at(13), at(14))
    assert [c.id for c in closures.closures_on(app, at(0).date(), "A101")] == ["cl_t1", "cl_t2"]
    assert [c.id for c in closures.closures_on(app, at(0).date(), "A102")] == ["cl_t2"]


def test_free_ranges_empty_day_and_closed_day(app: App) -> None:
    assert availability.free_ranges(app, "A101", at(0).date()) == [(at(8), at(22))]
    with pytest.raises(NotFound):
        availability.free_ranges(app, "Z999", at(0).date())
    catalog.add_room(app, Room("Z100", "Old", "Z", 2, False, 15, active=False))
    with pytest.raises(NotFound):
        availability.free_ranges(app, "Z100", at(0).date())


def test_free_ranges_cut_by_bookings_and_closures(app: App, user: User) -> None:
    lifecycle.create(app, user=user, room_id="A101", start=at(9), end=at(10))
    with app.db.tx():
        rooms_repo.insert_closure(app.db, Closure("cl_t1", "A101", at(12), at(13), "fix", user.id, at(7)))
        rooms_repo.insert_closure(app.db, Closure("cl_t2", "A102", at(14), at(15), "other", user.id, at(7)))
    assert availability.free_ranges(app, "A101", at(0).date()) == [
        (at(8), at(8, 45)), (at(10, 15), at(12)), (at(13), at(22)),
    ]


def test_free_ranges_with_off_grid_buffer_snap_inward(app: App, user: User) -> None:
    rooms_repo.insert(app.db, Room("Z200", "Odd", "Z", 2, False, 10))  # the catalog now refuses an off-grid buffer; old data may have one
    lifecycle.create(app, user=user, room_id="Z200", start=at(9), end=at(10))
    assert availability.free_ranges(app, "Z200", at(0).date()) == [(at(8), at(8, 45)), (at(10, 15), at(22))]


def test_free_ranges_agree_with_is_free(app: App, user: User) -> None:
    lifecycle.create(app, user=user, room_id="B110", start=at(9, 15), end=at(10, 30))
    lifecycle.create(app, user=user, room_id="B110", start=at(14), end=at(14, 45))
    ranges = availability.free_ranges(app, "B110", at(0).date())
    for sm in range(8 * 60, 22 * 60, 15):
        for em in range(sm + 15, 22 * 60 + 1, 15):
            s, e = at(sm // 60, sm % 60), at(em // 60, em % 60)
            inside = any(rs <= s and e <= re for rs, re in ranges)
            assert availability.is_free(app, "B110", s, e) == inside, (s, e)


def test_next_free_start(app: App, user: User) -> None:
    lifecycle.create(app, user=user, room_id="A101", start=at(9), end=at(10))
    assert availability.next_free_start(app, "A101", at(8), 60) == at(10, 15)
    assert availability.next_free_start(app, "A101", at(8), 30) == at(8)
    assert availability.next_free_start(app, "A101", at(8, 7), 30) == at(8, 15)
    assert availability.next_free_start(app, "A101", at(21, 30), 60) is None
