"""Router hardening (auth scheme, body size, headers) and the python -m roombook.web helpers."""

from __future__ import annotations

import threading
from typing import Any

from roombook.core.registry import App
from roombook.web import __main__ as server
from roombook.web import router
from roombook.web.testclient import Client


def test_bearer_scheme_is_case_insensitive(client: Client, make_user: Any) -> None:
    _, token = make_user()
    r = client.request("GET", "/me", headers={"Authorization": f"bearer {token}"})
    assert r.status == 200
    assert client.request("GET", "/me", headers={"Authorization": f"Basic {token}"}).status == 401
    assert client.request("GET", "/me", headers={"Authorization": token}).status == 401


def test_oversized_body_is_rejected_unread(client: Client) -> None:
    r = client.request("POST", "/users", headers={"Content-Length": str(router.MAX_BODY + 1)})
    assert (r.status, r.json["error"]["code"]) == (400, "invalid")


def test_responses_carry_nosniff(client: Client) -> None:
    assert client.get("/health").headers["X-Content-Type-Options"] == "nosniff"
    assert client.get("/nope").headers["X-Content-Type-Options"] == "nosniff"


def test_none_route_still_resolves_user(client: Client, admin_token: str) -> None:
    r = client.post("/users", {"email": "s@campus.example", "name": "S", "role": "staff"}, token=admin_token)
    assert r.status == 201 and r.json["user"]["role"] == "staff"


def test_ticker_survives_a_failing_tick(app: App) -> None:
    stop, calls = threading.Event(), []

    def boom() -> list[str]:
        calls.append(1)
        if len(calls) == 2:
            stop.set()
        raise RuntimeError("job exploded")

    app.tick = boom  # type: ignore[method-assign]
    server.ticker(app, stop, 0.001)
    assert len(calls) == 2


def test_ticker_stops_when_asked(app: App) -> None:
    stop = threading.Event()
    stop.set()
    server.ticker(app, stop, 5)  # returns at once, never ticks
