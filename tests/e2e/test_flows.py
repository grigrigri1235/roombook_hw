"""One test per flow in docs/domain_rules.md, over HTTP only: living documentation.

The day is Monday 02/03/2026, the clock starts at 07:00. A101 is a 2-seat room (1000 agorot
per hour, 15-minute cleaning buffer); B110 (12 seats) and C021 (10 seats) need staff approval
for students. Helpers (at, pay, mails, balance, staff_token) are in tests/e2e/conftest.py.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from roombook.core.registry import App
from roombook.web.testclient import Client

Book = Callable[..., dict[str, Any]]
MakeUser = Callable[..., tuple[dict[str, Any], str]]
DAY = "02/03/2026"


def _err(r: Any) -> tuple[int, str]:
    return r.status, r.json["error"]["code"]


def test_happy_path_book_pay_checkin_complete(client: Client, book: Book, make_user: MakeUser,
                                             at: Any, pay: Any, mails: Any, balance: Any) -> None:
    _, dana = make_user()
    b = book(client, dana, start="09:00", end="10:00")
    assert (b["status"], b["price"], b["expires_at"]) == ("held", 1000, "02/03/2026 07:15")
    assert pay(dana, b)["status"] == "confirmed"
    assert pay(dana, b)["status"] == "confirmed"  # a double click charges once
    assert balance(b["id"]) == 1000

    at("08:44")
    assert _err(client.post(f"/bookings/{b['id']}/checkin", token=dana)) == (400, "invalid")  # window opens 08:45
    at("08:45")
    assert client.post(f"/bookings/{b['id']}/checkin", token=dana).json["checked_in"] is True
    at("10:00")  # the no_show job also completes checked-in bookings whose end passed
    assert client.get(f"/bookings/{b['id']}", token=dana).json["status"] == "completed"
    assert mails(b["id"]) == ["booking_created", "booking_confirmed"]
    assert balance(b["id"]) == 1000


def test_unpaid_booking_expires_and_frees_the_slot(client: Client, book: Book, make_user: MakeUser,
                                                   at: Any, mails: Any) -> None:
    _, dana = make_user()
    _, eli = make_user()
    b = book(client, dana, start="09:00", end="10:00")
    at("07:14")
    assert client.get(f"/bookings/{b['id']}", token=dana).json["status"] == "held"
    at("07:15")  # bookings.pay_within_minutes = 15
    assert client.get(f"/bookings/{b['id']}", token=dana).json["status"] == "expired"
    assert _err(client.post(f"/bookings/{b['id']}/pay", token=dana)) == (409, "invalid_transition")
    assert mails(b["id"]) == ["booking_created", "booking_expired"]
    assert book(client, eli, start="09:00", end="10:00")["status"] == "held"


def test_no_show_after_grace_keeps_the_money(client: Client, book: Book, make_user: MakeUser,
                                             at: Any, pay: Any, mails: Any, balance: Any) -> None:
    _, dana = make_user()
    b = pay(dana, book(client, dana, start="09:00", end="10:00"))
    at("09:10")  # the no_show job runs every 5 minutes (jobs.no_show)
    assert client.get(f"/bookings/{b['id']}", token=dana).json["status"] == "confirmed"
    at("09:15")  # start + bookings.no_show_grace_minutes
    assert client.get(f"/bookings/{b['id']}", token=dana).json["status"] == "no_show"
    assert _err(client.post(f"/bookings/{b['id']}/checkin", token=dana)) == (409, "invalid_transition")
    assert balance(b["id"]) == 1000  # no_show is a paid state: no refund
    assert mails(b["id"])[-1] == "booking_no_show"


def test_big_room_needs_approval_or_is_rejected(client: Client, book: Book, make_user: MakeUser,
                                                staff_token: str, pay: Any, mails: Any) -> None:
    _, dana = make_user()
    b = book(client, dana, room_id="B110", start="09:00", end="10:00")
    assert b["status"] == "pending" and b["price"] == 1500  # large-room extra
    assert _err(client.post(f"/bookings/{b['id']}/approve", token=dana)) == (403, "forbidden")
    assert _err(client.post(f"/bookings/{b['id']}/pay", token=dana)) == (409, "invalid_transition")
    held = client.post(f"/bookings/{b['id']}/approve", token=staff_token).json
    assert held["status"] == "held" and held["expires_at"] == "02/03/2026 07:15"  # pay deadline restarts
    assert pay(dana, held)["status"] == "confirmed"
    assert mails(b["id"]) == ["booking_created", "booking_held", "booking_confirmed"]

    other = book(client, dana, room_id="C021", start="11:00", end="12:00")
    assert _err(client.post(f"/bookings/{other['id']}/reject", {"reason": ""}, token=staff_token)) == (400, "invalid")
    r = client.post(f"/bookings/{other['id']}/reject", {"reason": "exam week"}, token=staff_token)
    assert r.json["status"] == "cancelled"
    assert mails(other["id"]) == ["booking_created", "booking_cancelled"]


def test_edit_moves_confirmed_only_at_same_price(client: Client, book: Book, make_user: MakeUser,
                                                 pay: Any, mails: Any, balance: Any) -> None:
    _, dana = make_user()
    _, eli = make_user()
    b = pay(dana, book(client, dana, start="09:00", end="10:00"))
    moved = client.request("PATCH", f"/bookings/{b['id']}", json_body={"date": DAY, "start": "11:00", "end": "12:00"},
                           token=dana)
    assert moved.status == 200
    assert (moved.json["id"], moved.json["status"], moved.json["start"], moved.json["price"]) == (
        b["id"], "confirmed", "11:00", 1000)
    assert mails(b["id"])[-1] == "booking_edited" and balance(b["id"]) == 1000
    evening = {"date": DAY, "start": "18:00", "end": "19:00"}  # evening extra: another price
    assert _err(client.request("PATCH", f"/bookings/{b['id']}", json_body=evening, token=dana)) == (400, "invalid")

    held = book(client, eli, start="14:00", end="15:00")
    assert _err(client.request("PATCH", f"/bookings/{held['id']}", json_body={"date": DAY, "start": "11:30",
                                                                            "end": "12:30"}, token=eli)) == (409, "slot_taken")
    repriced = client.request("PATCH", f"/bookings/{held['id']}", json_body=evening, token=eli).json
    assert (repriced["status"], repriced["price"]) == ("held", 1500)  # no money moved yet: new price
    assert book(client, eli, start="09:00", end="10:00")["status"] == "held"  # the old slot is free


def test_cancel_cutoff_per_role_with_refund(client: Client, book: Book, make_user: MakeUser, staff_token: str,
                                            at: Any, pay: Any, mails: Any, balance: Any) -> None:
    _, dana = make_user()
    early = pay(dana, book(client, dana, start="09:00", end="10:00"))
    late = pay(dana, book(client, dana, start="10:30", end="11:30"))
    at("08:00")  # exactly policy.cancel_cutoff_minutes (60) before 09:00: still allowed
    r = client.post(f"/bookings/{early['id']}/cancel", token=dana)
    assert r.json["status"] == "cancelled" and balance(early["id"]) == 0  # full refund
    assert mails(early["id"])[-2:] == ["booking_cancelled", "payment_refunded"]
    at("09:31")  # past 10:30's cutoff: the student may not, staff may
    assert _err(client.post(f"/bookings/{late['id']}/cancel", token=dana)) == (403, "policy_denied")
    assert client.post(f"/bookings/{late['id']}/cancel", token=staff_token).json["status"] == "cancelled"
    assert balance(late["id"]) == 0


def test_closure_cancels_paid_booking_and_refunds(client: Client, book: Book, make_user: MakeUser,
                                                  staff_token: str, pay: Any, mails: Any, balance: Any) -> None:
    _, dana = make_user()
    b = pay(dana, book(client, dana, start="09:00", end="10:00"))
    past = {"room_id": "A101", "date": "01/03/2026", "start": "09:00", "end": "10:00", "reason": "leak"}
    assert _err(client.post("/closures", past, token=staff_token)) == (400, "invalid")
    assert _err(client.post("/closures", {**past, "date": DAY}, token=dana)) == (403, "forbidden")
    r = client.post("/closures", {**past, "date": DAY, "end": "12:00"}, token=staff_token)
    assert r.status == 201
    assert client.get(f"/bookings/{b['id']}", token=dana).json["status"] == "cancelled"
    assert balance(b["id"]) == 0
    assert mails(b["id"])[-2:] == ["booking_cancelled", "payment_refunded"]
    assert _err(client.post("/bookings", {"room_id": "A101", "date": DAY, "start": "10:00", "end": "11:00"},
                            token=dana)) == (409, "slot_taken")  # closed rooms cannot be booked


def test_student_quotas_week_minutes_and_live_bookings(client: Client, book: Book, make_user: MakeUser) -> None:
    _, dana = make_user()
    first = book(client, dana, start="08:00", end="12:00")
    book(client, dana, date="03/03/2026", start="08:00", end="12:00")  # 480 of 600 minutes this week
    third = {"room_id": "A101", "date": "04/03/2026", "start": "09:00", "end": "11:30"}
    assert _err(client.post("/bookings", third, token=dana)) == (403, "quota_exceeded")  # 630 > 600
    assert client.post("/bookings", {**third, "end": "11:00"}, token=dana).status == 201  # 600: at the limit
    usage = client.get("/me/quota", token=dana).json
    assert (usage["week_minutes"], usage["week_left"], usage["live_bookings"]) == (600, 0, 3)
    fourth = {"room_id": "A101", "date": "09/03/2026", "start": "09:00", "end": "10:00"}  # next ISO week
    assert _err(client.post("/bookings", fourth, token=dana)) == (403, "quota_exceeded")  # 3 live bookings
    client.post(f"/bookings/{first['id']}/cancel", token=dana)
    assert client.post("/bookings", fourth, token=dana).status == 201


def test_payment_timeout_then_retry_charges_once(app: App, client: Client, book: Book, make_user: MakeUser,
                                                 pay: Any, balance: Any) -> None:
    _, dana = make_user()
    b = book(client, dana, start="09:00", end="10:00")
    app.gateway.fail_next("decline")
    assert _err(client.post(f"/bookings/{b['id']}/pay", token=dana)) == (402, "payment_declined")
    b2 = book(client, dana, start="11:00", end="12:00")
    app.gateway.fail_next("timeout", times=2)  # no answer on every attempt
    assert _err(client.post(f"/bookings/{b2['id']}/pay", token=dana)) == (504, "payment_pending")
    assert pay(dana, b2)["status"] == "confirmed"  # retry: lookup first, then charge
    b3 = book(client, dana, start="13:00", end="14:00")
    app.gateway.fail_next("timeout_after_accept")  # the bank took the money, the answer was lost
    assert pay(dana, b3)["status"] == "confirmed"
    assert [app.gateway.charges_for(f"charge-{x['id']}") for x in (b, b2, b3)] == [0, 1, 1]
    assert (balance(b2["id"]), balance(b3["id"])) == (1000, 1000)


def test_legacy_v1_routes(client: Client, make_user: MakeUser) -> None:
    _, dana = make_user()
    free = client.get("/api/v1/rooms/A101/free", date=DAY)
    assert free.status == 200 and free.headers["Deprecation"] == "true" and 9 in free.json["free_hours"]
    body = {"room": "A101", "date": DAY, "start_hour": 9, "end_hour": 10}
    assert client.post("/api/v1/book", body).status == 401
    bad = client.post("/api/v1/book", {**body, "end_hour": 9}, token=dana)
    assert bad.status == 400 and bad.headers["Deprecation"] == "true"
    r = client.post("/api/v1/book", body, token=dana)
    assert r.status == 201 and r.json["status"] == "held" and r.json["price"] == 1000
    assert client.get(f"/bookings/{r.json['booking_id']}", token=dana).json["source"] == "legacy"
    hours = client.get("/api/v1/rooms/A101/free", date=DAY).json["free_hours"]
    assert 9 not in hours and 10 not in hours  # 10:00 is inside the cleaning buffer


def test_tokens_rotate_and_revoke(client: Client, make_user: MakeUser, admin_token: str) -> None:
    _, old = make_user()
    _, eli = make_user()
    [info] = client.get("/me/tokens", token=old).json
    assert info["live"] and "token" not in info
    new = client.post("/me/tokens/rotate", token=old).json["token"]
    assert _err(client.get("/me", token=old)) == (401, "auth_required")
    assert client.get("/me", token=new).status == 200
    listed = client.get("/me/tokens", token=new).json
    assert sorted(t["live"] for t in listed) == [False, True]
    prefix = next(t["prefix"] for t in listed if t["live"])
    assert _err(client.delete(f"/tokens/{prefix}", token=eli)) == (403, "forbidden")
    assert client.delete(f"/tokens/{prefix}", token=new).json == {"revoked": prefix}
    assert _err(client.get("/me", token=new)) == (401, "auth_required")
    assert client.get("/me", token=eli).status == 200
