"""e2e helpers. Every test starts Monday 02/03/2026 07:00 (FakeClock); all calls go over HTTP.

  at("08:45")             -> move the clock forward to that time on 02/03/2026 and run due jobs
  pay(token, booking)     -> POST /bookings/{id}/pay, asserts 200, returns the booking
  mails(booking_id)       -> outbox templates for the booking, oldest first (read as staff)
  balance(booking_id)     -> ledger charges - refunds for the booking (read as staff)
  staff_token             -> a fresh staff user's token
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest

from roombook.core.registry import App
from roombook.web.testclient import Client


@pytest.fixture
def at(app: App, client: Client, admin_token: str) -> Callable[[str], None]:
    def _at(hhmm: str) -> None:
        target = datetime(2026, 3, 2, *map(int, hhmm.split(":")))
        app.clock.advance(seconds=int((target - app.clock.now()).total_seconds()))
        assert client.post("/admin/tick", token=admin_token).status == 200

    return _at


@pytest.fixture
def pay(client: Client) -> Callable[[str, dict[str, Any]], dict[str, Any]]:
    def _pay(token: str, booking: dict[str, Any]) -> dict[str, Any]:
        r = client.post(f"/bookings/{booking['id']}/pay", token=token)
        assert r.status == 200, r.body
        return r.json

    return _pay


@pytest.fixture
def mails(client: Client, admin_token: str) -> Callable[[str], list[str]]:
    return lambda bid: [m["template"] for m in client.get("/outbox", booking_id=bid, token=admin_token).json]


@pytest.fixture
def balance(client: Client, admin_token: str) -> Callable[[str], int]:
    return lambda bid: client.get("/ledger", booking_id=bid, token=admin_token).json["total"]


@pytest.fixture
def staff_token(make_user: Callable[..., tuple[dict[str, Any], str]]) -> str:
    return make_user("staff")[1]
