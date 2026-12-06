"""Token, quota, user-list and next-free routes; closure ?from&to."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from roombook.web.testclient import Client

Users = Callable[..., tuple[dict[str, Any], str]]
Book = Callable[..., dict[str, Any]]


def test_list_tokens_never_shows_secret(client: Client, make_user: Users) -> None:
    _, token = make_user()
    r = client.get("/me/tokens", token=token)
    assert r.status == 200 and len(r.json) == 1
    assert r.json[0]["prefix"] == token[:6] and r.json[0]["live"] is True and r.json[0]["revoked_at"] is None
    assert token not in r.body.decode()
    assert client.get("/me/tokens").status == 401


def test_rotate_token_replaces_caller_token(client: Client, make_user: Users) -> None:
    user, token = make_user()
    r = client.post("/me/tokens/rotate", token=token)
    assert r.status == 200 and r.json["token"] != token
    assert client.get("/me", token=token).status == 401
    assert client.get("/me", token=r.json["token"]).json == user
    infos = client.get("/me/tokens", token=r.json["token"]).json
    assert sorted(i["live"] for i in infos) == [False, True]
    assert next(i for i in infos if not i["live"])["revoked_at"] is not None
    assert client.post("/me/tokens/rotate").status == 401


def test_revoke_token_owner_and_admin(client: Client, make_user: Users, admin_token: str) -> None:
    _, mine = make_user()
    _, theirs = make_user()
    r = client.delete(f"/tokens/{theirs[:6]}", token=mine)
    assert (r.status, r.json["error"]["code"]) == (403, "forbidden")
    assert client.get("/me", token=theirs).status == 200
    second = client.post("/me/tokens/rotate", token=theirs).json["token"]
    assert client.delete(f"/tokens/{second[:6]}", token=second).json == {"revoked": second[:6]}
    assert client.get("/me", token=second).status == 401
    _, other = make_user()
    assert client.delete(f"/tokens/{other[:6]}", token=admin_token).json == {"revoked": other[:6]}
    assert client.get("/me", token=other).status == 401
    assert client.delete(f"/tokens/{other[:6]}", token=admin_token).status == 200  # repeat
    assert client.delete("/tokens/zzzzzz", token=admin_token).status == 404
    assert client.delete("/tokens/abc", token=admin_token).status == 400
    assert client.delete(f"/tokens/{mine[:6]}").status == 401


def test_quota_usage(client: Client, book: Book, make_user: Users, admin_token: str) -> None:
    _, token = make_user()
    book(client, token)
    q = client.get("/me/quota", token=token).json
    assert (q["week_minutes"], q["week_limit"], q["week_left"]) == (60, 600, 540)
    assert (q["live_bookings"], q["live_limit"], q["date"], q["week_start"]) == (1, 3, "02/03/2026", "02/03/2026")
    nxt = client.get("/me/quota", token=token, date="09/03/2026").json
    assert nxt["week_minutes"] == 0 and nxt["week_start"] == "09/03/2026"
    admin = client.get("/me/quota", token=admin_token).json
    assert admin["week_limit"] is None and admin["week_left"] is None and admin["live_limit"] is None
    assert client.get("/me/quota", token=token, date="nope").status == 400
    assert client.get("/me/quota").status == 401


def test_list_users_and_role_counts(client: Client, make_user: Users) -> None:
    _, student = make_user()
    make_user()
    _, staff = make_user("staff")
    assert client.get("/users", token=student).status == 403
    assert client.get("/users").status == 401
    everyone = client.get("/users", token=staff)
    assert everyone.status == 200 and everyone.headers["X-Total-Count"] == "4"  # admin + 2 students + staff
    assert set(everyone.json[0]) == {"id", "email", "name", "role"}
    only = client.get("/users", token=staff, role="student").json
    assert [u["role"] for u in only] == ["student", "student"]
    page = client.get("/users", token=staff, limit="2", offset="3")
    assert len(page.json) == 1 and page.headers["X-Total-Count"] == "4"
    for bad in ({"role": "boss"}, {"limit": "0"}, {"offset": "-1"}, {"limit": "x"}):
        assert client.get("/users", token=staff, **bad).status == 400, bad
    assert client.get("/users/role-counts", token=staff).json == {"student": 2, "staff": 1, "admin": 1}
    assert client.get("/users/role-counts", token=student).status == 403


def test_next_free(client: Client, book: Book, make_user: Users) -> None:
    _, token = make_user()
    book(client, token)  # A101 09:00-10:00, buffer 15 min
    q = {"date": "02/03/2026", "start": "08:00", "minutes": "30"}
    assert client.get("/rooms/A101/next-free", **q).json == {"room_id": "A101", "start": "08:00"}
    assert client.get("/rooms/A101/next-free", **{**q, "minutes": "60"}).json["start"] == "10:15"
    assert client.get("/rooms/A101/next-free", **{**q, "start": "08:20"}).json["start"] == "10:15"  # 08:30 + 30 min hits the buffer
    assert client.get("/rooms/A101/next-free", **{**q, "start": "08:20", "minutes": "15"}).json["start"] == "08:30"
    assert client.get("/rooms/A101/next-free", **{**q, "start": "21:30", "minutes": "60"}).json["start"] is None
    for bad in ({"minutes": "0"}, {"minutes": "x"}, {"start": "8"}, {"date": "x"}):
        assert client.get("/rooms/A101/next-free", **{**q, **bad}).status == 400, bad
    assert client.get("/rooms/A101/next-free", date="02/03/2026", start="08:00").status == 400
    assert client.get("/rooms/nope/next-free", **q).status == 404


def test_closures_from_to(client: Client, make_user: Users) -> None:
    _, staff = make_user("staff")
    for day in ("03/03/2026", "05/03/2026"):
        body = {"room_id": "A101", "date": day, "start": "09:00", "end": "10:00", "reason": "work"}
        assert client.post("/closures", body, token=staff).status == 201
    dates_of = lambda **q: [c["date"] for c in client.get("/closures", **q).json]  # noqa: E731
    assert dates_of(**{"from": "03/03/2026", "to": "05/03/2026"}) == ["03/03/2026", "05/03/2026"]  # both ends included
    assert dates_of(**{"from": "04/03/2026", "to": "05/03/2026"}) == ["05/03/2026"]
    assert dates_of(**{"from": "06/03/2026", "to": "09/03/2026"}) == []
    assert dates_of(**{"from": "03/03/2026", "to": "03/03/2026", "room_id": "A102"}) == []
    for bad in ({"from": "03/03/2026"}, {"to": "03/03/2026"}, {"from": "05/03/2026", "to": "03/03/2026"},
                {"date": "03/03/2026", "from": "03/03/2026", "to": "04/03/2026"}, {}):
        assert client.get("/closures", **bad).status == 400, bad


def test_users_list_cap_matches_other_lists(client: Client, make_user: Users) -> None:
    """Audit #25: one page cap (500) for every list route."""
    _, staff = make_user("staff")
    assert client.get("/users", token=staff, limit="500").status == 200
    assert client.get("/users", token=staff, limit="501").status == 400
    assert client.get("/bookings", token=staff, limit="501").status == 400
