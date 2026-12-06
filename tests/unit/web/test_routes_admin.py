"""Ledger, outbox, tick, report, nav, static files and the user routes of staff/admin."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from roombook.core.errors import StartupError
from roombook.core.registry import App
from roombook.web import handlers
from roombook.web.testclient import Client

Users = Callable[..., tuple[dict[str, Any], str]]
Book = Callable[..., dict[str, Any]]


def test_ledger_total_and_filter(client: Client, book: Book, make_user: Users) -> None:
    _, t1 = make_user()
    _, staff = make_user("staff")
    b1, b2 = book(client, t1), book(client, t1, start="11:00", end="12:00")
    client.post(f"/bookings/{b1['id']}/pay", token=t1)
    client.post(f"/bookings/{b2['id']}/pay", token=t1)
    everything = client.get("/ledger", token=staff).json
    assert everything["total"] == 2000 and everything["total_text"] == "20.00 ILS" and len(everything["entries"]) == 2
    one = client.get("/ledger", token=staff, booking_id=b1["id"]).json
    assert one["total"] == 1000 and [e["booking_id"] for e in one["entries"]] == [b1["id"]]
    assert set(one["entries"][0]) == {"id", "booking_id", "kind", "amount", "payment_key", "at"}
    assert client.get("/ledger", token=staff, booking_id="bk_999999").status == 404
    assert client.get("/ledger", token=t1).status == 403
    paged = client.get("/ledger", token=staff, limit="1")
    assert len(paged.json["entries"]) == 1 and paged.json["total"] == 2000 and paged.headers["X-Total-Count"] == "2"


def test_ledger_refund_reduces_total(client: Client, book: Book, make_user: Users) -> None:
    _, token = make_user()
    _, staff = make_user("staff")
    b = book(client, token)
    client.post(f"/bookings/{b['id']}/pay", token=token)
    client.post(f"/bookings/{b['id']}/cancel", token=token)
    led = client.get("/ledger", token=staff, booking_id=b["id"]).json
    assert [e["kind"] for e in led["entries"]] == ["charge", "refund"] and led["total"] == 0


def test_outbox_filters(client: Client, book: Book, make_user: Users) -> None:
    u, token = make_user()
    _, staff = make_user("staff")
    b = book(client, token)
    mails = client.get("/outbox", token=staff).json
    assert mails and set(mails[0]) == {"id", "to", "subject", "body", "template", "booking_id", "created_at"}
    mine = client.get("/outbox", token=staff, to=u["email"], booking_id=b["id"]).json
    assert mine and all(m["to"] == u["email"] for m in mine)
    assert client.get("/outbox", token=staff, template="no_such_template").json == []
    assert client.get("/outbox", token=token).status == 403
    assert client.get("/outbox").status == 401


def test_tick_runs_jobs_admin_only(client: Client, admin_token: str, make_user: Users, app: App) -> None:
    _, staff = make_user("staff")
    assert client.post("/admin/tick", token=staff).status == 403
    r = client.post("/admin/tick", token=admin_token)
    assert r.status == 200 and set(r.json) == {"ran"}
    assert "retry_refunds" in r.json["ran"]  # every job is due at the first tick
    assert client.post("/admin/tick", token=admin_token).json["ran"] == []  # none due again yet


def test_report_and_nav(client: Client, admin_token: str, app: App) -> None:
    rep = client.get("/admin/report", token=admin_token).json
    assert set(rep) >= {"plugins", "events", "hooks", "routes", "jobs", "nav"}
    app.nav.add("Rooms", "/static/index.html#rooms", order=5)
    app.nav.add("Mine", "/static/index.html#mine", order=1)
    nav = client.get("/nav").json
    assert nav[:2] == [{"label": "Mine", "href": "/static/index.html#mine"}, {"label": "Rooms", "href": "/static/index.html#rooms"}]


def test_static_serving(client: Client) -> None:
    r = client.get("/")
    assert r.status == 200 and r.headers["Content-Type"] == "text/html; charset=utf-8" and b"<html" in r.body
    js = client.get("/static/app.js")
    assert js.status == 200 and js.headers["Content-Type"].startswith("text/javascript")
    for name in ("missing.js", ".hidden", "index.exe", "..%2Fapp.py"):
        assert client.get(f"/static/{name}").status == 404, name


def test_static_rejects_path_parts() -> None:
    from roombook.core.errors import NotFound

    for name in ("../handlers.py", "a/b.js", "a\\b.js"):
        with pytest.raises(NotFound):
            handlers._static(name)


def test_user_routes_over_http(client: Client, make_user: Users) -> None:
    u, token = make_user()
    assert client.get("/me", token=token).json == u
    r = client.post("/users", {"email": " New@Campus.Example ", "name": "  New   Name "})
    assert r.status == 201 and r.json["user"]["email"] == "new@campus.example" and r.json["user"]["name"] == "New Name"
    assert client.get("/me", token=r.json["token"]).json["id"] == r.json["user"]["id"]
    for body in ({"email": "bad", "name": "X"}, {"name": "X"}, {"email": "a@b.c"}, {"email": "a@b.c", "name": "X", "role": "boss"}):
        assert client.post("/users", body).status == 400, body


def test_nav_role_hides_links(client: Client, admin_token: str, app: App, make_user: Users) -> None:
    for role in (None, "user", "staff", "admin"):
        app.nav.add(str(role), "/x", role=role)
    _, student = make_user()
    _, staff = make_user("staff")
    seen = {t: [i["label"] for i in client.get("/nav", token=t).json] for t in (None, student, staff, admin_token)}
    assert list(seen.values()) == [["None"], ["None", "user"], ["None", "user", "staff"], ["None", "user", "staff", "admin"]]
    with pytest.raises(StartupError):
        app.nav.add("bad", "/x", role="student")


def test_plugin_static_files(client: Client, app: App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "demo" / "static").mkdir(parents=True)
    (tmp_path / "demo" / "static" / "map.js").write_text("x = 1;")
    (tmp_path / "demo" / "secret.txt").write_text("no")
    monkeypatch.setattr(handlers, "PLUGINS_DIR", tmp_path)
    app.plugins.append("demo")
    r = client.get("/plugins/demo/static/map.js")
    assert r.status == 200 and r.headers["Content-Type"].startswith("text/javascript") and r.body == b"x = 1;"
    for path in ("/plugins/demo/static/nope.js", "/plugins/demo/static/..", "/plugins/demo/static/..%2Fsecret.txt",
                 "/plugins/../static/app.js", "/plugins/other/static/map.js"):
        assert client.get(path).status == 404, path
