"""Booking routes: list, approve, reject, edit, pay, cancel, check-in."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from roombook.core.clock import FakeClock
from roombook.payments.gateway import FakeGateway
from roombook.web.testclient import Client

Users = Callable[..., tuple[dict[str, Any], str]]
Book = Callable[..., dict[str, Any]]


def test_list_bookings_scoping(client: Client, book: Book, make_user: Users) -> None:
    u1, t1 = make_user()
    u2, t2 = make_user()
    _, staff = make_user("staff")
    b1, b2 = book(client, t1), book(client, t2, room_id="A102")
    assert [b["id"] for b in client.get("/bookings", token=t1).json] == [b1["id"]]
    # a student cannot widen the view with user_id
    assert [b["id"] for b in client.get("/bookings", token=t1, user_id=u2["id"]).json] == [b1["id"]]
    assert {b["id"] for b in client.get("/bookings", token=staff).json} == {b1["id"], b2["id"]}
    assert [b["id"] for b in client.get("/bookings", token=staff, user_id=u2["id"]).json] == [b2["id"]]
    assert [b["id"] for b in client.get("/bookings", token=staff, room_id="A101").json] == [b1["id"]]
    assert client.get("/bookings").status == 401


def test_list_bookings_status_filter_and_paging(client: Client, book: Book, make_user: Users) -> None:
    _, token = make_user()
    first = book(client, token)
    book(client, token, start="11:00", end="12:00")
    client.post(f"/bookings/{first['id']}/cancel", token=token)
    assert [b["status"] for b in client.get("/bookings", token=token, status="cancelled").json] == ["cancelled"]
    assert [b["status"] for b in client.get("/bookings", token=token, status="held").json] == ["held"]
    assert client.get("/bookings", token=token, status="bogus").json["error"]["code"] == "invalid"
    page = client.get("/bookings", token=token, limit="1", offset="1")
    assert len(page.json) == 1 and page.headers["X-Total-Count"] == "2"
    assert client.get("/bookings", token=token, offset="9").json == []
    for bad in ({"limit": "501"}, {"limit": "x"}, {"offset": "-1"}):
        assert client.get("/bookings", token=token, **bad).status == 400


def test_approve_flow(client: Client, book: Book, make_user: Users) -> None:
    _, student = make_user()
    _, staff = make_user("staff")
    b = book(client, student, room_id="B110")  # 12 seats: a student needs approval
    assert b["status"] == "pending" and b["expires_at"] == "03/03/2026 07:00"
    assert client.post(f"/bookings/{b['id']}/approve", token=student).status == 403
    assert client.post(f"/bookings/{b['id']}/approve").status == 401
    r = client.post(f"/bookings/{b['id']}/approve", token=staff)
    assert r.status == 200 and r.json["status"] == "held" and r.json["expires_at"] == "02/03/2026 07:15"
    again = client.post(f"/bookings/{b['id']}/approve", token=staff)
    assert (again.status, again.json["error"]["code"]) == (409, "invalid_transition")
    assert client.post("/bookings/bk_999999/approve", token=staff).status == 404


def test_pay_is_owner_only_and_repeatable(client: Client, book: Book, make_user: Users, gateway: FakeGateway) -> None:
    _, owner = make_user()
    _, other = make_user()
    _, staff = make_user("staff")
    b = book(client, owner)
    assert client.post(f"/bookings/{b['id']}/pay", token=other).status == 404
    assert client.post(f"/bookings/{b['id']}/pay", token=staff).status == 403
    assert client.post(f"/bookings/{b['id']}/pay", token=owner).json["status"] == "confirmed"
    assert client.post(f"/bookings/{b['id']}/pay", token=owner).json["status"] == "confirmed"
    assert gateway.charged_total() == 1000
    assert client.post("/bookings/bk_999999/pay", token=owner).status == 404


def test_pay_error_mapping(client: Client, book: Book, make_user: Users, gateway: FakeGateway) -> None:
    _, token = make_user()
    declined, slow = book(client, token), book(client, token, start="11:00", end="12:00")
    gateway.fail_next("decline")
    assert client.post(f"/bookings/{declined['id']}/pay", token=token).json["error"]["code"] == "payment_declined"
    gateway.fail_next("timeout", times=5)
    r = client.post(f"/bookings/{slow['id']}/pay", token=token)
    assert (r.status, r.json["error"]["code"]) == (504, "payment_pending")
    client.post(f"/bookings/{declined['id']}/cancel", token=token)
    assert client.post(f"/bookings/{declined['id']}/pay", token=token).json["error"]["code"] == "invalid_transition"


def test_cancel_reason_validation(client: Client, book: Book, make_user: Users) -> None:
    _, token = make_user()
    b = book(client, token)
    r = client.post(f"/bookings/{b['id']}/cancel", {"reason": 5}, token=token)
    assert (r.status, r.json["error"]["code"]) == (400, "invalid")
    assert client.post(f"/bookings/{b['id']}/cancel", {"reason": "x"}, token=token).json["status"] == "cancelled"


def test_checkin_route(client: Client, book: Book, make_user: Users, clock: FakeClock) -> None:
    _, token = make_user()
    _, other = make_user()
    b = book(client, token)
    assert client.post(f"/bookings/{b['id']}/checkin", token=token).json["error"]["code"] == "invalid_transition"  # held
    client.post(f"/bookings/{b['id']}/pay", token=token)
    early = client.post(f"/bookings/{b['id']}/checkin", token=token)
    assert (early.status, early.json["error"]["code"]) == (400, "invalid")  # window opens 08:45
    clock.advance(hours=1, minutes=50)  # 08:50
    assert client.post(f"/bookings/{b['id']}/checkin", token=other).status == 404
    assert client.post(f"/bookings/{b['id']}/checkin").status == 401
    done = client.post(f"/bookings/{b['id']}/checkin", token=token)
    assert done.status == 200 and done.json["checked_in"] is True
    assert client.post(f"/bookings/{b['id']}/checkin", token=token).json["checked_in"] is True  # repeat is fine


def test_reject_route(client: Client, book: Book, make_user: Users, outbox: Callable[..., list[Any]]) -> None:
    owner, student = make_user()
    _, staff = make_user("staff")
    b = book(client, student, room_id="B110")
    url = f"/bookings/{b['id']}/reject"
    assert client.post(url, {"reason": "no"}, token=student).status == 403
    assert client.post(url, {"reason": ""}, token=staff).status == 400
    assert client.post(url, token=staff).status == 400
    r = client.post(url, {"reason": "room reserved for exams"}, token=staff)
    assert r.status == 200 and r.json["status"] == "cancelled"
    assert client.post(url, {"reason": "again"}, token=staff).json["error"]["code"] == "invalid_transition"
    assert any("room reserved for exams" in m.body for m in outbox(to=owner["email"]))
    held = book(client, student, start="11:00", end="12:00")
    assert client.post(f"/bookings/{held['id']}/reject", {"reason": "x"}, token=staff).status == 409


def test_edit_booking_moves_and_reprices(client: Client, book: Book, make_user: Users) -> None:
    _, token = make_user()
    _, other = make_user()
    _, staff = make_user("staff")
    b = book(client, token)
    url = f"/bookings/{b['id']}"
    moved = client.request("PATCH", url, json_body={"date": "02/03/2026", "start": "11:00", "end": "12:30"}, token=token)
    assert moved.status == 200 and (moved.json["start"], moved.json["end"], moved.json["price"]) == ("11:00", "12:30", 1500)
    assert client.get(url, token=token).json == moved.json
    room = client.request("PATCH", url, json_body={"room_id": "A102"}, token=staff)
    assert room.status == 200 and room.json["room_id"] == "A102"
    assert client.request("PATCH", url, json_body={"start": "11:00"}, token=token).status == 400  # date+start+end go together
    assert client.request("PATCH", url, json_body={}, token=token).status == 400
    assert client.request("PATCH", url, json_body={"room_id": 5}, token=token).status == 400
    same = client.request("PATCH", url, json_body={"room_id": "A102"}, token=token)
    assert same.status == 400  # nothing to change
    assert client.request("PATCH", url, json_body={"room_id": "A101"}, token=other).json["error"]["code"] == "not_found"
    assert client.request("PATCH", "/bookings/bk_999999", json_body={"room_id": "A101"}, token=token).status == 404
    assert client.request("PATCH", url, json_body={"room_id": "A101"}).status == 401


def test_edit_booking_conflicts_and_confirmed_price(client: Client, book: Book, make_user: Users) -> None:
    _, token = make_user()
    a, b = book(client, token), book(client, token, start="11:00", end="12:00")
    clash = client.request("PATCH", f"/bookings/{b['id']}", json_body={"date": "02/03/2026", "start": "09:00", "end": "10:00"}, token=token)
    assert (clash.status, clash.json["error"]["code"]) == (409, "slot_taken")
    client.post(f"/bookings/{a['id']}/pay", token=token)
    longer = {"date": "02/03/2026", "start": "09:00", "end": "10:15"}
    r = client.request("PATCH", f"/bookings/{a['id']}", json_body=longer, token=token)
    assert (r.status, r.json["error"]["code"]) == (400, "invalid")  # paid: only same-price moves
    same_price = {"date": "02/03/2026", "start": "13:00", "end": "14:00"}
    assert client.request("PATCH", f"/bookings/{a['id']}", json_body=same_price, token=token).json["status"] == "confirmed"
    client.post(f"/bookings/{b['id']}/cancel", token=token)
    gone = client.request("PATCH", f"/bookings/{b['id']}", json_body={"room_id": "A102"}, token=token)
    assert gone.json["error"]["code"] == "invalid_transition"


def test_create_booking_errors(client: Client, book: Book, make_user: Users) -> None:
    _, token = make_user()
    body = {"room_id": "A101", "date": "02/03/2026", "start": "09:00", "end": "10:00"}
    book(client, token)
    _, other = make_user()
    r = client.post("/bookings", body, token=other)
    assert (r.status, r.json["error"]["code"]) == (409, "slot_taken")
    assert client.post("/bookings", {**body, "room_id": "nope"}, token=other).status == 404
    assert client.post("/bookings", {**body, "date": "2026-03-02"}, token=other).status == 400
    assert client.post("/bookings", {**body, "end": "08:00"}, token=other).status == 400
    assert client.post("/bookings", {**body, "start": 9}, token=other).status == 400
    past = client.post("/bookings", {**body, "date": "01/03/2026"}, token=other)
    assert (past.status, past.json["error"]["code"]) == (403, "policy_denied")


def test_approve_route_goes_through_lifecycle_approve(client: Client, book: Book, make_user: Users, app: Any) -> None:
    """Audit #10: the HTTP path records the "approved" reason that lifecycle.approve writes."""
    from roombook.bookings import lifecycle

    _, student = make_user()
    _, staff = make_user("staff")
    b = book(client, student, room_id="B110")
    assert client.post(f"/bookings/{b['id']}/approve", token=staff).status == 200
    assert lifecycle.history(app, b["id"])[-1].reason == "approved"


def test_other_users_booking_is_404_like_unknown(client: Client, book: Book, make_user: Users) -> None:
    _, owner = make_user()
    _, other = make_user()
    b = book(client, owner)
    for method, suffix in (("get", ""), ("post", "/pay"), ("post", "/cancel"), ("post", "/checkin"), ("patch", "")):
        real = client.request(method.upper(), f"/bookings/{b['id']}{suffix}", json_body={"room_id": "A102"}, token=other)
        fake = client.request(method.upper(), f"/bookings/bk_999999{suffix}", json_body={"room_id": "A102"}, token=other)
        assert (real.status, real.json["error"]["code"]) == (fake.status, fake.json["error"]["code"]) == (404, "not_found"), suffix
