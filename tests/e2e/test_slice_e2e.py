"""W2 slice end to end over HTTP: create -> clash -> cancel -> event -> audit line -> rebook."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from roombook.core.registry import App
from roombook.web.testclient import Client


@pytest.fixture
def app_plugins() -> list[str]:
    return ["_example"]


def test_create_cancel_event_audit(
    app: App, client: Client, admin_token: str, book: Callable[..., dict[str, Any]],
    make_user: Callable[..., tuple[dict[str, Any], str]],
) -> None:
    dana, dana_token = make_user(name="Dana")
    _, eli_token = make_user(name="Eli")
    assert client.as_user(dana_token).get("/me").json["name"] == "Dana"

    b = book(client, dana_token, start="09:00", end="10:00")
    assert b["status"] == "held" and b["user_id"] == dana["id"]
    assert client.as_user(dana_token).get(f"/bookings/{b['id']}").json == b

    clash = client.post("/bookings", {"room_id": "A101", "date": "02/03/2026", "start": "10:00", "end": "11:00"},
                        token=eli_token)
    assert clash.status == 409 and clash.json["error"]["code"] == "slot_taken"  # cleaning buffer

    r = client.post(f"/bookings/{b['id']}/cancel", {"reason": "exam moved"}, token=dana_token)
    assert r.status == 200 and r.json["status"] == "cancelled"

    cancelled = [e for e in app.events.log if e.name == "booking.cancelled"]
    assert len(cancelled) == 1
    p = cancelled[0].payload
    assert (p["booking_id"], p["from_status"], p["by_user_id"], p["reason"]) == (b["id"], "held", dana["id"], "exam moved")

    audit = client.as_user(admin_token).get("/example/audit")
    assert audit.status == 200
    assert [row["booking_id"] for row in audit.json] == [b["id"]]
    assert "exam moved" in audit.json[0]["line"]

    again = book(client, eli_token, start="10:00", end="11:00")  # slot and buffer are free now
    assert again["status"] == "held"


def test_closure_cancel_writes_system_audit_line(
    client: Client, book: Callable[..., dict[str, Any]], make_user: Callable[..., tuple[dict[str, Any], str]],
    admin_token: str,
) -> None:
    _, dana_token = make_user()
    b = book(client, dana_token, start="09:00", end="10:00")
    closure = {"room_id": "A101", "date": "02/03/2026", "start": "08:00", "end": "12:00", "reason": "leak"}
    assert client.post("/closures", closure, token=admin_token).status == 201
    [row] = client.get("/example/audit", token=admin_token).json
    assert row["booking_id"] == b["id"] and "cancelled by system" in row["line"]  # a closure is not the owner
