"""Public waitlist tests. They run once `waitlist` is a line in config/plugins.txt.

How to read them (copy a case, change it, and you have your own test):
- `client` calls the app over HTTP: client.post(path, body, token=...), client.get(path, token=..., room=...).
  The answer has .status and .json. Tests call routes, not your functions: the names are yours, the routes are fixed.
- `make_user()` returns (user_json, token); make_user("staff") makes a staff user.
- `book(client, token)` books room A101, 02/03/2026, 09:00-10:00 (the slot the waiters fight for).
- `clock.advance(minutes=N)` moves the fake time; `app.tick()` then runs the jobs (hold expiry).
- `outbox(to=..., template=...)` lists the mails sent; `gateway.accepted` lists the payments charged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from roombook.payments import ledger

_PLUGINS = Path(__file__).resolve().parents[3] / "config" / "plugins.txt"
if "waitlist" not in [ln.strip() for ln in _PLUGINS.read_text().splitlines()]:
    pytest.skip("add waitlist to config/plugins.txt to run these", allow_module_level=True)

DAY = {"room": "A101", "date": "02/03/2026"}
SLOT = {"room_id": "A101", "date": "02/03/2026", "start": "09:00", "end": "10:00"}


@pytest.fixture
def app_plugins():
    return ["waitlist"]


@pytest.fixture
def line(client, make_user, book):
    """A booked slot with three waiters: (owner token, [(user, token)] x3)."""
    _, owner = make_user()
    book(client, owner)
    waiters = [make_user() for _ in range(3)]
    for _, tok in waiters:
        assert client.post("/waitlist", SLOT, token=tok).status == 201
    return owner, waiters


def test_join_gives_position_and_mail(client, make_user, book, outbox):
    _, owner = make_user()
    book(client, owner)
    (a, ta), (b, tb) = make_user(), make_user()
    r1, r2 = client.post("/waitlist", SLOT, token=ta), client.post("/waitlist", SLOT, token=tb)
    assert (r1.status, r1.json["status"], r1.json["position"], r2.json["position"]) == (201, "waiting", 1, 2)
    assert len(outbox(to=a["email"], template="waitlist.joined")) == 1
    mine = client.get("/waitlist", token=tb, **DAY).json
    assert [(e["id"], e["position"]) for e in mine] == [(r2.json["id"], 2)]


def test_join_free_slot_or_twice_is_409(client, make_user, book):
    _, tok = make_user()
    assert client.post("/waitlist", SLOT, token=tok).status == 409
    book(client, make_user()[1])
    assert client.post("/waitlist", SLOT, token=tok).status == 201
    assert client.post("/waitlist", SLOT, token=tok).status == 409


def test_cancel_offers_first_in_line_only(client, line, outbox):
    owner, [(a, ta), (b, tb), _] = line
    bid = client.get("/bookings", token=owner).json[0]["id"]
    assert client.post(f"/bookings/{bid}/cancel", {}, token=owner).status == 200
    mine = client.get("/waitlist", token=ta, **DAY).json[0]
    assert mine["status"] == "offered" and mine["hold_id"]
    hold = client.get(f"/bookings/{mine['hold_id']}", token=ta).json
    assert (hold["status"], hold["source"], hold["user_id"]) == ("held", "waitlist", a["id"])
    assert len(outbox(template="waitlist.offer")) == 1 and outbox(template="waitlist.offer")[0].to == a["email"]
    assert client.get("/waitlist", token=tb, **DAY).json[0]["status"] == "waiting"


def test_confirm_pays_once(app, client, gateway, line, outbox):
    owner, [(a, ta), *_] = line
    client.post(f"/bookings/{client.get('/bookings', token=owner).json[0]['id']}/cancel", {}, token=owner)
    hold = client.get("/waitlist", token=ta, **DAY).json[0]["hold_id"]
    for _ in range(2):
        r = client.post(f"/holds/{hold}/confirm", token=ta)
        assert (r.status, r.json["status"]) == (200, "confirmed")
    assert len(gateway.accepted) == 1 and ledger.check_invariant(app) == []
    assert len(outbox(template="waitlist.confirmed")) >= 1


def test_only_the_holder_confirms(client, line):
    owner, [(a, ta), (b, tb), _] = line
    client.post(f"/bookings/{client.get('/bookings', token=owner).json[0]['id']}/cancel", {}, token=owner)
    hold = client.get("/waitlist", token=ta, **DAY).json[0]["hold_id"]
    assert client.post(f"/holds/{hold}/confirm", token=tb).status == 404
    assert client.post("/holds/bk_999999/confirm", token=ta).status == 404


def test_leave_line_passes_place_on(client, line):
    owner, [(a, ta), (b, tb), _] = line
    mine = client.get("/waitlist", token=ta, **DAY).json[0]
    r = client.delete(f"/waitlist/{mine['id']}", token=ta)
    assert (r.status, r.json["status"]) == (200, "left")
    assert client.delete(f"/waitlist/{mine['id']}", token=ta).status == 409
    assert client.get("/waitlist", token=tb, **DAY).json[0]["position"] == 1


def test_hold_expires_at_n_and_next_gets_it(app, client, clock, line):
    owner, [(a, ta), (b, tb), _] = line
    client.post(f"/bookings/{client.get('/bookings', token=owner).json[0]['id']}/cancel", {}, token=owner)
    first = client.get("/waitlist", token=ta, **DAY).json[0]["hold_id"]
    clock.advance(minutes=9)
    app.tick()
    assert client.get("/waitlist", token=tb, **DAY).json[0]["status"] == "waiting"
    clock.advance(minutes=1)
    app.tick()
    assert client.post(f"/holds/{first}/confirm", token=ta).status == 409
    assert client.get("/waitlist", token=ta, **DAY).json[0]["status"] == "expired"
    assert client.get("/waitlist", token=tb, **DAY).json[0]["status"] == "offered"


def cancel_slot(client, owner):
    bid = client.get("/bookings", token=owner).json[0]["id"]
    assert client.post(f"/bookings/{bid}/cancel", {}, token=owner).status == 200


def test_join_rejects_bad_input(client, make_user, book):
    book(client, make_user()[1])
    _, tok = make_user()
    assert client.post("/waitlist", {**SLOT, "room_id": "NOPE"}, token=tok).status == 404
    assert client.post("/waitlist", {**SLOT, "start": "10:00", "end": "09:00"}, token=tok).status == 400
    assert client.post("/waitlist", {**SLOT, "date": "01/03/2026"}, token=tok).status == 400  # not in the future
    assert client.post("/waitlist", {"room_id": "A101"}, token=tok).status == 400
    assert client.post("/waitlist", SLOT).status == 401
    assert client.get("/waitlist", token=tok, room="A101").status == 400


def test_a_student_sees_only_own_entries_staff_sees_all(client, make_user, line):
    _, waiters = line
    _, staff = make_user("staff")
    assert [e["user_id"] for e in client.get("/waitlist", token=waiters[1][1], **DAY).json] == [waiters[1][0]["id"]]
    assert [e["user_id"] for e in client.get("/waitlist", token=staff, **DAY).json] == [u["id"] for u, _ in waiters]


def test_leaving_with_a_hold_cancels_it_and_passes_it_on(client, line):
    owner, [(_, ta), (_, tb), _] = line
    cancel_slot(client, owner)
    mine = client.get("/waitlist", token=ta, **DAY).json[0]
    r = client.delete(f"/waitlist/{mine['id']}", token=ta)
    assert (r.status, r.json["status"]) == (200, "left")
    assert client.get(f"/bookings/{mine['hold_id']}", token=ta).json["status"] == "cancelled"
    assert client.get("/waitlist", token=tb, **DAY).json[0]["status"] == "offered"


def test_confirm_after_expiry_fails_and_charges_nothing(app, client, clock, gateway, line):
    owner, [(_, ta), (_, tb), _] = line
    cancel_slot(client, owner)
    hold = client.get("/waitlist", token=ta, **DAY).json[0]["hold_id"]
    clock.advance(minutes=10)
    app.tick()
    r = client.post(f"/holds/{hold}/confirm", token=ta)
    assert (r.status, r.json["error"]["code"]) == (409, "invalid_transition")
    assert gateway.accepted == [] and ledger.check_invariant(app) == []
    assert client.get("/waitlist", token=tb, **DAY).json[0]["status"] == "offered"
