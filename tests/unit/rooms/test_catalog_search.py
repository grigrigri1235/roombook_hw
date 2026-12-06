"""rooms.catalog and rooms.search."""

from __future__ import annotations

from datetime import datetime

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import Conflict, NotFound, ValidationError
from roombook.core.models import BookingStatus, Room
from roombook.core.registry import App
from roombook.rooms import catalog
from roombook.rooms.search import SearchQuery, search
from roombook.users import accounts


def at(h: int, m: int = 0) -> datetime:
    return datetime(2026, 3, 2, h, m)


def ids_of(rooms: list[Room]) -> list[str]:
    return [r.id for r in rooms]


def test_seed_catalog(app: App) -> None:
    assert ids_of(catalog.list_rooms(app)) == ["A101", "A102", "A210", "B004", "B110", "C020", "C021"]
    assert catalog.buildings(app) == ["A", "B", "C"]
    with pytest.raises(NotFound):
        catalog.get_room(app, "nope")


def test_add_room_rules(app: App) -> None:
    catalog.add_room(app, Room("D1", "Lab", "D", 4, True, 30))
    assert catalog.get_room(app, "D1").cleaning_minutes == 30
    with pytest.raises(Conflict):
        catalog.add_room(app, Room("D1", "Lab", "D", 4, True, 30))
    for bad in (Room("bad id", "n", "b", 2, False, 0), Room("D2", "n", "b", 0, False, 0), Room("D2", "n", "b", 2, False, -1), Room("D2", "n", "b", 2, False, 10),
                Room("D2", " ", "b", 2, False, 0)):
        with pytest.raises(ValidationError):
            catalog.add_room(app, bad)


def test_update_room(app: App) -> None:
    room = catalog.update_room(app, "A101", seats=3, whiteboard=True)
    assert (room.seats, room.whiteboard, room.name) == (3, True, "Quiet room")
    with pytest.raises(ValidationError):
        catalog.update_room(app, "A101", active=False)
    with pytest.raises(ValidationError):
        catalog.update_room(app, "A101", seats=0)
    assert catalog.get_room(app, "A101").seats == 3  # failed update changed nothing
    with pytest.raises(NotFound):
        catalog.update_room(app, "nope", seats=2)


def test_set_active_refuses_live_bookings(app: App) -> None:
    user = accounts.create_user(app, email="u@campus.example", name="U")[0]
    b = lifecycle.create(app, user=user, room_id="A101", start=at(9), end=at(10))
    with pytest.raises(Conflict):
        catalog.set_active(app, "A101", False)
    lifecycle.transition(app, b.id, BookingStatus.CANCELLED, by=user)
    assert catalog.set_active(app, "A101", False).active is False
    assert "A101" not in ids_of(catalog.list_rooms(app))
    assert "A101" in ids_of(catalog.list_rooms(app, include_inactive=True))
    assert catalog.set_active(app, "A101", True).active is True


def test_filters_and_order(app: App) -> None:
    assert ids_of(search(app, SearchQuery())) == ["A101", "A102", "C020", "A210", "B004", "C021", "B110"]
    assert ids_of(search(app, SearchQuery(seats=6))) == ["A210", "B004", "C021", "B110"]
    assert ids_of(search(app, SearchQuery(seats=6, building="B"))) == ["B004", "B110"]
    assert ids_of(search(app, SearchQuery(whiteboard=False))) == ["A101", "C020", "C021"]
    assert ids_of(search(app, SearchQuery(whiteboard=True, building="A"))) == ["A102", "A210"]


def test_inactive_rooms_are_hidden(app: App) -> None:
    catalog.set_active(app, "A101", False)
    assert "A101" not in ids_of(search(app, SearchQuery()))


def test_free_range_filter(app: App) -> None:
    user = accounts.create_user(app, email="u@campus.example", name="U")[0]
    lifecycle.create(app, user=user, room_id="A101", start=at(9), end=at(10))
    q = SearchQuery(seats=1, start=at(10), end=at(11))
    assert "A101" not in ids_of(search(app, q))  # cleaning buffer
    assert "A102" in ids_of(search(app, q))
    assert "A101" in ids_of(search(app, SearchQuery(start=at(10, 15), end=at(11))))


@pytest.mark.parametrize(
    "query",
    [SearchQuery(seats=0), SearchQuery(start=at(9)), SearchQuery(end=at(9)), SearchQuery(start=at(9, 5), end=at(10)),
     SearchQuery(start=at(6), end=at(7))],
)
def test_bad_queries(app: App, query: SearchQuery) -> None:
    with pytest.raises(ValidationError):
        search(app, query)


def test_search_results_hook_runs_last(app: App) -> None:
    seen: list[SearchQuery] = []

    def only_big(rooms: list[Room], q: SearchQuery) -> list[Room]:
        seen.append(q)
        return [r for r in rooms if r.seats >= 8][::-1]

    app.hooks.add("search.results", only_big, order=10)
    q = SearchQuery(building="B")
    assert ids_of(search(app, q)) == ["B110", "B004"]
    assert seen == [q]
