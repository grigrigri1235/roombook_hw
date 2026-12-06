"""The v1 shim: pure helpers, then both routes over HTTP (real domains underneath)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import pytest

from roombook.core.clock import FakeClock
from roombook.core.errors import ValidationError
from roombook.core.registry import App
from roombook.legacy import hours
from roombook.web.testclient import Client

DAY = date(2026, 3, 2)
D = "02/03/2026"
MakeUser = Callable[..., tuple[dict[str, Any], str]]


def dt(h: int, m: int = 0) -> datetime:
    return datetime(2026, 3, 2, h, m)


def test_hour_to_datetime_midnight_rollover() -> None:
    assert hours.hour_to_datetime(DAY, 9) == dt(9)
    assert hours.hour_to_datetime(DAY, 24) == datetime(2026, 3, 3)


@pytest.mark.parametrize("value", [True, 1.0, "9", None, -1, 25])
def test_parse_hour_rejects(value: Any) -> None:
    with pytest.raises(ValidationError):
        hours.parse_hour(value, "h")


@pytest.mark.parametrize(("a", "b"), [(10, 10), (11, 9), (24, 24), (9, "10"), (None, 10), (9, 25)])
def test_hour_range_rejects(a: Any, b: Any) -> None:
    with pytest.raises(ValidationError):
        hours.hour_range(DAY, a, b)


def test_hour_range_ok() -> None:
    assert hours.hour_range(DAY, 9, 11) == (dt(9), dt(11))
    assert hours.hour_range(DAY, 23, 24) == (dt(23), datetime(2026, 3, 3))


def test_free_hours_needs_whole_hour_inside_one_range() -> None:
    ranges = [(dt(8), dt(10)), (dt(11, 30), dt(13)), (dt(14, 15), dt(15, 45))]
    # 11:30-13:00 holds only 12; 14:15-15:45 holds no whole hour
    assert hours.free_hours(ranges, DAY) == [8, 9, 12]
    assert hours.free_hours([], DAY) == []


def test_free_hours_adjacent_ranges_do_not_merge() -> None:
    assert hours.free_hours([(dt(8), dt(9)), (dt(9), dt(10))], DAY) == [8, 9]


def test_free_route_open_day_and_headers(client: Client) -> None:
    r = client.get("/api/v1/rooms/A101/free", date=D)
    assert r.status == 200
    assert r.json == {"room": "A101", "free_hours": list(range(8, 22))}
    assert r.headers["Deprecation"] == "true"


def test_free_route_shrinks_after_booking(client: Client, make_user: MakeUser, book: Callable[..., Any]) -> None:
    _, token = make_user()
    book(client, token, start="10:00", end="11:00")
    hours = client.get("/api/v1/rooms/A101/free", date=D).json["free_hours"]
    # 15 min cleaning buffer on both sides: 9:00-9:45 and 11:15 on
    assert 10 not in hours and 9 not in hours and 11 not in hours
    assert 8 in hours and 12 in hours


@pytest.mark.parametrize(("query", "status", "code"), [({}, 400, "invalid"), ({"date": "2026-03-02"}, 400, "invalid"), ({"date": "31/02/2026"}, 400, "invalid")])
def test_free_route_bad_date(client: Client, query: dict[str, str], status: int, code: str) -> None:
    r = client.get("/api/v1/rooms/A101/free", **query)
    assert (r.status, r.json["error"]["code"]) == (status, code)


def test_free_route_unknown_room(client: Client) -> None:
    assert client.get("/api/v1/rooms/NOPE/free", date=D).status == 404


def test_book_creates_legacy_booking(client: Client, app: App, make_user: MakeUser) -> None:
    user, token = make_user()
    r = client.post("/api/v1/book", {"room": "A101", "date": D, "start_hour": 9, "end_hour": 10}, token=token)
    assert r.status == 201 and set(r.json) == {"booking_id", "status", "price"}
    assert (r.json["status"], r.json["price"]) == ("held", 1000)
    got = client.as_user(token).get(f"/bookings/{r.json['booking_id']}").json
    assert got["source"] == "legacy" and got["user_id"] == user["id"]
    assert (got["date"], got["start"], got["end"]) == (D, "09:00", "10:00")


def test_book_requires_login(client: Client) -> None:
    assert client.post("/api/v1/book", {"room": "A101", "date": D, "start_hour": 9, "end_hour": 10}).status == 401


@pytest.mark.parametrize("body", [
    {"date": D, "start_hour": 9, "end_hour": 10},
    {"room": "A101", "start_hour": 9, "end_hour": 10},
    {"room": "A101", "date": D, "start_hour": 10, "end_hour": 10},
    {"room": "A101", "date": D, "start_hour": "9", "end_hour": 10},
    {"room": "A101", "date": D, "start_hour": 9, "end_hour": 25},
    {"room": "A101", "date": "2026-03-02", "start_hour": 9, "end_hour": 10},
])
def test_book_bad_input(client: Client, make_user: MakeUser, body: dict[str, Any]) -> None:
    _, token = make_user()
    r = client.post("/api/v1/book", body, token=token)
    assert (r.status, r.json["error"]["code"]) == (400, "invalid")


def test_book_clash_and_unknown_room(client: Client, make_user: MakeUser) -> None:
    _, a = make_user()
    _, b = make_user()
    body = {"room": "A101", "date": D, "start_hour": 9, "end_hour": 10}
    assert client.post("/api/v1/book", body, token=a).status == 201
    r = client.post("/api/v1/book", body, token=b)
    assert (r.status, r.json["error"]["code"]) == (409, "slot_taken")
    assert client.post("/api/v1/book", {**body, "room": "NOPE"}, token=b).status == 404


def test_book_outside_hours_is_invalid(client: Client, make_user: MakeUser) -> None:
    _, token = make_user()
    r = client.post("/api/v1/book", {"room": "A101", "date": D, "start_hour": 22, "end_hour": 24}, token=token)
    assert r.status == 400


def test_book_needing_approval_is_pending(app: App, client: Client, make_user: MakeUser) -> None:
    from roombook.core.models import Room
    from roombook.rooms import catalog

    catalog.add_room(app, Room("BIG1", "Hall", "A", 30, True, 15, True))
    _, token = make_user()
    r = client.post("/api/v1/book", {"room": "BIG1", "date": D, "start_hour": 9, "end_hour": 10}, token=token)
    assert (r.status, r.json["status"]) == (201, "pending")


def test_legacy_routes_listed_under_legacy_owner(app: App, clock: FakeClock) -> None:
    routes = app.report()["routes"]
    assert sum(r.endswith("] legacy") for r in routes) == 2


def test_legacy_keeps_no_hidden_state_on_app(app: App, client: Client) -> None:
    """Audit #17: the unexposed usage counters were dropped, nothing hangs on App behind its dataclass."""
    client.get("/api/v1/rooms/A101/free", date=D)
    assert "legacy_usage" not in app.__dict__


def test_v1_errors_carry_deprecation_headers(client: Client, make_user: MakeUser) -> None:
    """Audit #22: the hint headers are on handler errors too, with the normal error body."""
    _, token = make_user()
    r = client.post("/api/v1/book", {"room": "NOPE", "date": D, "start_hour": 9, "end_hour": 10}, token=token)
    assert r.status == 404 and r.json["error"]["code"] == "not_found"
    assert r.headers["Deprecation"] == "true"
    bad = client.get("/api/v1/rooms/A101/free")
    assert bad.status == 400 and bad.headers["Deprecation"] == "true"
