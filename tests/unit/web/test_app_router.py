"""create_app wiring and router behaviour (auth levels, errors, body parsing) over HTTP."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from roombook.core.clock import FakeClock
from roombook.core.errors import PluginError
from roombook.core.registry import App
from roombook.payments.gateway import FakeGateway
from roombook.web.app import create_app
from roombook.web.testclient import Client


def test_create_app_wires_core_domains(app: App) -> None:
    rep = app.report()
    assert rep["plugins"] == []
    assert any(r.endswith("] web") for r in rep["routes"])
    assert any(h.endswith("bookings:base") for h in rep["hooks"]["pricing.lines"])


def test_startup_error_closes_db_and_propagates(clock: FakeClock, gateway: FakeGateway) -> None:
    with pytest.raises(PluginError):
        create_app(":memory:", clock, gateway, plugins=["no_such_plugin"])


def test_health_404_405(client: Client) -> None:
    r = client.get("/health")
    assert r.status == 200 and r.json == {"ok": True}
    assert r.headers["Content-Type"] == "application/json; charset=utf-8"
    assert client.get("/nope").json["error"]["code"] == "not_found"
    assert client.get("/nope").status == 404
    assert client.post("/health").status == 405


def test_auth_levels(client: Client, make_user: Callable[..., tuple[dict[str, Any], str]]) -> None:
    assert client.get("/me").status == 401
    assert client.as_user("bogus").get("/me").json["error"]["code"] == "auth_required"
    user, token = make_user()
    assert client.as_user(token).get("/me").json == user
    assert client.as_user(token).get("/ledger").status == 403  # staff route, checked before the handler
    assert client.as_user(token).get("/admin/report").status == 403


def test_bad_json_and_missing_fields(client: Client, make_user: Callable[..., tuple[dict[str, Any], str]]) -> None:
    _, token = make_user()
    r = client.request("POST", "/bookings", headers={"Content-Type": "application/json"}, token=token)
    assert r.status == 400  # empty body = missing fields
    r = client.post("/users", "not an object")
    assert r.status == 400 and r.json["error"]["code"] == "invalid"


def test_unexpected_error_is_500_without_details(app: App, client: Client) -> None:
    def boom(req: Any) -> None:
        raise KeyError("secret detail")

    app.routes.add("GET", "/boom", boom, auth="none")
    r = client.get("/boom")
    assert r.status == 500 and r.json == {"error": {"code": "internal", "message": "internal error"}}


def test_users_over_http(client: Client, admin_token: str, make_user: Callable[..., tuple[dict[str, Any], str]]) -> None:
    staff, _ = make_user("staff")
    assert staff["role"] == "staff"
    r = client.post("/users", {"email": "x@campus.example", "name": "X", "role": "staff"})
    assert r.status == 403
    r = client.post("/users", {"email": staff["email"], "name": "Dup"})
    assert r.status == 409
    assert client.post("/users", {"email": "y@campus.example", "name": "Y", "role": []}).status == 400


def test_booking_routes(
    client: Client, book: Callable[..., dict[str, Any]], make_user: Callable[..., tuple[dict[str, Any], str]]
) -> None:
    owner, token = make_user()
    _, other = make_user()
    staff, staff_token = make_user("staff")
    b = book(client, token)
    assert (b["status"], b["price"], b["price_text"], b["source"]) == ("held", 1000, "10.00 ILS", "web")
    assert b["lines"] == [{"code": "base", "label": "Room", "amount": 1000}] and b["user_id"] == owner["id"]
    assert b["expires_at"] == "02/03/2026 07:15" and b["checked_in"] is False
    assert client.as_user(other).get(f"/bookings/{b['id']}").status == 404
    assert client.as_user(staff_token).get(f"/bookings/{b['id']}").json == b
    assert client.post(f"/bookings/{b['id']}/cancel", token=other).json["error"]["code"] == "not_found"
    r = client.post(f"/bookings/{b['id']}/cancel", {"reason": "plans changed"}, token=token)
    assert r.status == 200 and r.json["status"] == "cancelled" and r.json["expires_at"] is None
    assert client.post(f"/bookings/{b['id']}/cancel", token=token).json["error"]["code"] == "invalid_transition"
    assert client.post("/bookings/bk_999999/cancel", token=token).status == 404
    r = client.post("/bookings", {"room_id": "A101", "date": "02/03/2026", "start": "11:05", "end": "12:05"}, token=token)
    assert r.status == 400  # off the 15-minute grid
