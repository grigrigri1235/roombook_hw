"""booking.create_failed: emitted after create's rollback; never changes the caller's error."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import SlotTaken
from roombook.core.events import Event
from roombook.core.models import BookingStatus
from roombook.core.registry import App
from roombook.users import accounts
from roombook.web.testclient import Client


def _seen(app: App) -> list[tuple[dict[str, Any], bool, int]]:
    """(payload, db.in_tx, booking rows) per create_failed event."""
    out: list[tuple[dict[str, Any], bool, int]] = []

    def on_failed(e: Event) -> None:
        out.append((e.payload, app.db.in_tx, len(app.db.query("SELECT id FROM bookings"))))
        raise RuntimeError("a broken handler must not change the answer")

    app.events.on("booking.create_failed", on_failed)
    return out


def test_http_conflict_emits_after_rollback(
    app: App, client: Client, book: Callable[..., dict[str, Any]], make_user: Callable[..., Any]
) -> None:
    seen = _seen(app)
    _, t1 = make_user()
    _, t2 = make_user()
    book(client, t1)
    r = client.post("/bookings", {"room_id": "A101", "date": "02/03/2026", "start": "09:00", "end": "10:00"}, token=t2)
    assert r.status == 409 and r.json["error"]["code"] == "slot_taken"
    [(payload, in_tx, rows)] = seen
    assert (in_tx, rows) == (False, 1)
    assert payload["code"] == "slot_taken" and payload["room_id"] == "A101" and payload["start"] == "2026-03-02T09:00:00"
    assert payload["source"] == "web"


def test_nested_create_fails_alone(app: App) -> None:
    """A create in a cancel handler fails: event fires, the savepoint rolls back, the cancel stays."""
    admin = accounts.ensure_admin(app)
    owner, _ = accounts.create_user(app, email="o@campus.example", name="O", by=admin)
    other, _ = accounts.create_user(app, email="p@campus.example", name="P", by=admin)
    start, end = datetime(2026, 3, 2, 9), datetime(2026, 3, 2, 10)
    b = lifecycle.create(app, user=owner, room_id="A101", start=start, end=end)
    lifecycle.create(app, user=other, room_id="A102", start=start, end=end)
    codes: list[str] = []
    app.events.on("booking.create_failed", lambda e: codes.append(e.payload["code"]))

    def on_cancelled(e: Event) -> None:
        with pytest.raises(SlotTaken):  # `other` already holds A102 at 9
            lifecycle.create(app, user=owner, room_id="A102", start=start, end=end, source="waitlist")

    app.events.on("booking.cancelled", on_cancelled)
    lifecycle.transition(app, b.id, BookingStatus.CANCELLED, by=owner)
    assert codes == ["slot_taken"] and lifecycle.get_booking(app, b.id).status == BookingStatus.CANCELLED
