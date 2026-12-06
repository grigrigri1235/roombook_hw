"""Room, availability, closure and quote routes over HTTP."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from roombook.web.testclient import Client

Users = Callable[..., tuple[dict[str, Any], str]]
DAY = {"date": "02/03/2026", "start": "09:00", "end": "10:00"}


def test_list_rooms_filters(client: Client) -> None:
    allr = client.get("/rooms")
    assert allr.status == 200 and allr.headers["X-Total-Count"] == str(len(allr.json))
    assert [r["seats"] for r in allr.json] == sorted(r["seats"] for r in allr.json)
    big = client.get("/rooms", seats="8").json
    assert big and all(r["seats"] >= 8 for r in big)
    assert {r["building"] for r in client.get("/rooms", building="A").json} == {"A"}
    assert all(r["whiteboard"] for r in client.get("/rooms", whiteboard="true").json)
    assert not any(r["whiteboard"] for r in client.get("/rooms", whiteboard="false").json)


def test_list_rooms_bad_query_is_400(client: Client) -> None:
    for query in ({"seats": "many"}, {"seats": "0"}, {"whiteboard": "yes"}, {"date": "02/03/2026"}, {"limit": "0"}):
        r = client.get("/rooms", **query)
        assert (r.status, r.json["error"]["code"]) == (400, "invalid"), query
    assert client.get("/rooms", date="02/03/2026", start="09:05", end="10:00").status == 400  # off grid


def test_list_rooms_free_only_and_paging(client: Client, book: Callable[..., dict[str, Any]], make_user: Users) -> None:
    _, token = make_user()
    book(client, token)
    free = {r["id"] for r in client.get("/rooms", **DAY).json}
    assert "A101" not in free and "A102" in free
    page = client.get("/rooms", limit="2", offset="1")
    assert len(page.json) == 2 and int(page.headers["X-Total-Count"]) > 2


def test_get_room_and_availability(client: Client, book: Callable[..., dict[str, Any]], make_user: Users) -> None:
    assert client.get("/rooms/A101").json["id"] == "A101"
    assert client.get("/rooms/nope").status == 404
    _, token = make_user()
    book(client, token)
    r = client.get("/rooms/A101/availability", date="02/03/2026")
    assert r.json["room_id"] == "A101" and r.json["date"] == "02/03/2026"
    assert r.json["free"] == [{"start": "08:00", "end": "08:45"}, {"start": "10:15", "end": "22:00"}]  # 15 min buffer
    assert client.get("/rooms/A101/availability").status == 400
    assert client.get("/rooms/A101/availability", date="2026-03-02").status == 400
    assert client.get("/rooms/nope/availability", date="02/03/2026").status == 404


def test_add_room(client: Client, admin_token: str, make_user: Users) -> None:
    body = {"id": "Z1", "name": "Zed", "building": "Z", "seats": 5, "whiteboard": True}
    _, student = make_user()
    assert client.post("/rooms", body, token=student).status == 403
    assert client.post("/rooms", body).status == 401
    r = client.post("/rooms", body, token=admin_token)
    assert r.status == 201
    assert r.json == {"id": "Z1", "name": "Zed", "building": "Z", "seats": 5, "whiteboard": True, "cleaning_minutes": 15}
    assert client.post("/rooms", body, token=admin_token).status == 409
    assert client.get("/rooms/Z1").json["seats"] == 5


def test_add_room_validation(client: Client, admin_token: str) -> None:
    ok = {"id": "Z2", "name": "Zed", "building": "Z", "seats": 5}
    for patch in ({"seats": "5"}, {"seats": True}, {"seats": None}, {"whiteboard": "true"}, {"cleaning_minutes": 1.5},
                  {"id": ""}, {"name": 3}, {"seats": 0}, {"cleaning_minutes": -5}, {"cleaning_minutes": 10}):
        r = client.post("/rooms", {**ok, **patch}, token=admin_token)
        assert (r.status, r.json["error"]["code"]) == (400, "invalid"), patch
    r = client.post("/rooms", {**ok, "cleaning_minutes": 30}, token=admin_token)
    assert r.json["cleaning_minutes"] == 30 and r.json["whiteboard"] is False


def test_closures_cancel_bookings(client: Client, book: Callable[..., dict[str, Any]], make_user: Users) -> None:
    _, student = make_user()
    _, staff = make_user("staff")
    b = book(client, student)
    body = {"room_id": "A101", "reason": "repairs", **DAY}
    assert client.post("/closures", body, token=student).status == 403
    r = client.post("/closures", body, token=staff)
    assert r.status == 201 and r.json["reason"] == "repairs" and r.json["room_id"] == "A101"
    assert client.get(f"/bookings/{b['id']}", token=student).json["status"] == "cancelled"
    listed = client.get("/closures", date="02/03/2026")
    assert [c["id"] for c in listed.json] == [r.json["id"]]
    assert client.get("/closures", date="03/03/2026").json == []
    assert client.get("/closures").status == 400


def test_closure_every_room_and_errors(client: Client, make_user: Users) -> None:
    _, staff = make_user("staff")
    r = client.post("/closures", {"date": "03/03/2026", "start": "08:00", "end": "22:00", "reason": "holiday"}, token=staff)
    assert r.status == 201 and r.json["room_id"] is None
    assert client.get("/rooms/A101/availability", date="03/03/2026").json["free"] == []
    bad = {"date": "03/03/2026", "start": "08:00", "end": "09:00", "reason": "x"}
    assert client.post("/closures", {**bad, "room_id": "nope"}, token=staff).status == 404
    assert client.post("/closures", {**bad, "room_id": 7}, token=staff).status == 400
    assert client.post("/closures", {**bad, "reason": ""}, token=staff).status == 400
    assert client.post("/closures", {**bad, "end": "07:00"}, token=staff).status == 400


def test_quote(client: Client, make_user: Users) -> None:
    _, student = make_user()
    _, staff = make_user("staff")
    body = {"room_id": "A101", **DAY}
    r = client.post("/quotes", body, token=student)
    assert r.status == 200 and r.json["total"] == 1000 and r.json["total_text"] == "10.00 ILS"
    assert r.json["lines"][0]["code"] == "base" and r.json["date"] == "02/03/2026"
    assert client.post("/quotes", body).status == 401
    assert client.post("/quotes", {**body, "room_id": "nope"}, token=staff).status == 404
    assert client.post("/quotes", {**body, "start": "9am"}, token=staff).status == 400
    # no availability or policy check: a past quote is still priced
    past = client.post("/quotes", {**body, "date": "01/01/2020"}, token=student)
    assert past.status == 200


def test_list_rooms_price_preview(client: Client, make_user: Users) -> None:
    _, staff = make_user("staff")
    r = client.get("/rooms", preview="true", **DAY)
    a101 = next(x for x in r.json if x["id"] == "A101")
    assert a101["price"] == 1000 and a101["price_text"] == "10.00 ILS"
    mine = client.get("/rooms", preview="true", token=staff, **DAY).json
    assert next(x for x in mine if x["id"] == "A101")["price"] == 500  # staff discount 50%
    assert "price" not in client.get("/rooms", **DAY).json[0]
    assert client.get("/rooms", preview="true").status == 400
