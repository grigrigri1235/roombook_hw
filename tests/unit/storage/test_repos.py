"""Repos on a bare migrated database (no app): row <-> model round trips."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pytest

from roombook.core import clock
from roombook.core.clock import FakeClock
from roombook.core.models import Booking, BookingStatus, Closure, PriceLine, Role, User
from roombook.storage.db import Database
from roombook.storage.migrate import CORE_DIR, migrate
from roombook.storage.repos import bookings, rooms, users

T0 = datetime(2026, 3, 2, 7, 0)


@pytest.fixture
def db() -> Iterator[Database]:
    clock.install(FakeClock(T0))  # migrate reads the clock; don't depend on test order
    database = Database(":memory:")
    migrate(database, "core", CORE_DIR)
    yield database
    database.close()


def _user(db: Database) -> User:
    return users.insert(db, User("u_000001", "s@campus.example", "S", Role.STUDENT, T0))


def test_users_round_trip_and_tokens(db: Database) -> None:
    u = _user(db)
    assert users.get(db, u.id) == u
    assert users.get_by_email(db, "s@campus.example") == u
    assert users.get(db, "nope") is None
    users.insert_token(db, "tok", u.id, T0)
    assert users.token_exists(db, "tok")
    assert users.user_for_token(db, "tok") == u
    users.revoke_token(db, "tok", T0)
    assert users.user_for_token(db, "tok") is None


def test_rooms_seeded_and_closures_filter(db: Database) -> None:
    a101 = rooms.get(db, "A101")
    assert a101 is not None and a101.seats == 2 and a101.cleaning_minutes == 15 and a101.active
    assert len(rooms.list_all(db)) == 7
    u = _user(db)
    rooms.insert_closure(db, Closure("cl_1", "A101", T0.replace(hour=9), T0.replace(hour=10), "x", u.id, T0))
    rooms.insert_closure(db, Closure("cl_2", None, T0.replace(hour=12), T0.replace(hour=13), "y", u.id, T0))
    day = (T0.replace(hour=0), T0.replace(hour=23))
    assert [c.id for c in rooms.closures_overlapping(db, *day, "A101")] == ["cl_1", "cl_2"]
    assert [c.id for c in rooms.closures_overlapping(db, *day, "B004")] == ["cl_2"]
    # touching ranges do not overlap
    assert rooms.closures_overlapping(db, T0.replace(hour=10), T0.replace(hour=11), "A101") == []


def test_bookings_insert_find_lines_history(db: Database) -> None:
    u = _user(db)
    b = Booking("bk_1", "A101", u.id, T0.replace(hour=9), T0.replace(hour=10), BookingStatus.HELD, 1000,
                T0, T0, T0.replace(hour=7, minute=15), None, 1, "web")
    bookings.insert(db, b)
    bookings.insert_price_lines(db, b.id, [PriceLine("base", "Base", 1000)])
    bookings.add_history(db, b.id, None, "held", u.id, "", T0)
    assert bookings.get(db, "bk_1") == b
    assert bookings.price_lines(db, "bk_1") == [PriceLine("base", "Base", 1000)]
    assert [h["to_status"] for h in bookings.history(db, "bk_1")] == ["held"]
    assert bookings.find(db, room_id="A101", statuses={"held"}) == [b]
    assert bookings.find(db, statuses=set()) == []
    assert bookings.find(db, start=T0.replace(hour=10), end=T0.replace(hour=11)) == []
    assert bookings.find(db, start=T0.replace(hour=9, minute=59), end=T0.replace(hour=11)) == [b]
