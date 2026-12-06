"""bookings.lifecycle + policy: create/transition write status, version, history and events in one tx."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from roombook.bookings import lifecycle
from roombook.core.errors import InvalidTransition, NotFound, PolicyDenied, RoombookError
from roombook.core.events import Event
from roombook.core.models import BookingStatus as S
from roombook.core.models import PriceLine, Role, User
from roombook.core.registry import App
from roombook.users import accounts

pytestmark = pytest.mark.usefixtures("flat_pricing")

NOW = datetime(2026, 3, 2, 7, 0)


def at(h: int, day: int = 2) -> datetime:
    return datetime(2026, 3, day, h)


def mk(app: App, role: Role = Role.STUDENT) -> User:
    n = len(app.db.query("SELECT id FROM users"))
    return accounts.create_user(app, email=f"u{n}@campus.example", name=f"U{n}", role=role,
                                by=accounts.ensure_admin(app))[0]


def history(app: App, booking_id: str) -> list[tuple[Any, ...]]:
    rows = app.db.query("SELECT from_status, to_status, by_user_id FROM booking_history WHERE booking_id = ? ORDER BY id",
                        (booking_id,))
    return [tuple(r) for r in rows]


def events(app: App, name: str) -> list[Event]:
    return [e for e in app.events.log if e.name == name]


def test_create_held_writes_row_lines_history_event(app: App) -> None:
    u = mk(app)
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    assert (b.status, b.version, b.price, b.source) == (S.HELD, 1, 1000, "web")
    assert b.expires_at == NOW + timedelta(minutes=15)
    assert lifecycle.get_booking(app, b.id) == b
    assert lifecycle.get_price_lines(app, b.id) == [PriceLine("base", "Room", 1000)]
    assert history(app, b.id) == [(None, "held", u.id)]
    p = events(app, "booking.created")[-1].payload
    assert p == {"booking_id": b.id, "room_id": "A101", "user_id": u.id, "start": "2026-03-02T09:00:00",
                 "end": "2026-03-02T10:00:00", "status": "held", "from_status": None, "price": 1000,
                 "by_user_id": u.id, "reason": "", "source": "web"}


def test_approval_needed_for_students_in_big_rooms(app: App) -> None:
    student, staff = mk(app), mk(app, Role.STAFF)
    b = lifecycle.create(app, user=student, room_id="B110", start=at(9), end=at(10))
    assert b.status == S.PENDING and b.expires_at == NOW + timedelta(hours=24)
    with pytest.raises(PolicyDenied):
        lifecycle.transition(app, b.id, S.HELD, by=student)
    held = lifecycle.transition(app, b.id, S.HELD, by=staff)
    assert held.status == S.HELD and held.expires_at == NOW + timedelta(minutes=15) and held.version == 2
    assert lifecycle.create(app, user=staff, room_id="C021", start=at(9), end=at(10)).status == S.HELD


def test_hold_minutes_for_plugins(app: App) -> None:
    u = mk(app)
    b = lifecycle.create(app, user=u, room_id="B110", start=at(9), end=at(10), source="waitlist", hold_minutes=10)
    assert (b.status, b.expires_at, b.source) == (S.HELD, NOW + timedelta(minutes=10), "waitlist")
    assert events(app, "booking.created")[-1].payload["by_user_id"] is None


def test_cancel_and_illegal_moves(app: App) -> None:
    u, staff = mk(app), mk(app, Role.STAFF)
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    with pytest.raises(InvalidTransition):
        lifecycle.transition(app, b.id, S.CONFIRMED, by=staff)  # system-only target
    c = lifecycle.transition(app, b.id, S.CANCELLED, by=u, reason="r")
    assert (c.status, c.version, c.expires_at) == (S.CANCELLED, 2, None)
    assert history(app, b.id) == [(None, "held", u.id), ("held", "cancelled", u.id)]
    e = events(app, "booking.cancelled")[-1].payload
    assert (e["from_status"], e["status"], e["reason"]) == ("held", "cancelled", "r")
    with pytest.raises(InvalidTransition):
        lifecycle.transition(app, b.id, S.HELD, by=None)
    with pytest.raises(NotFound):
        lifecycle.transition(app, "bk_999999", S.CANCELLED, by=u)


def test_cancel_rules_for_confirmed(app: App) -> None:
    owner, other, staff = mk(app), mk(app), mk(app, Role.STAFF)
    b = lifecycle.create(app, user=owner, room_id="A101", start=at(8), end=at(9))
    lifecycle.transition(app, b.id, S.CONFIRMED, by=None, reason="paid")  # system may
    with pytest.raises(PolicyDenied):
        lifecycle.transition(app, b.id, S.CANCELLED, by=other)
    app.clock.advance(minutes=30)  # 30 min before start: inside the 60-min cutoff
    with pytest.raises(PolicyDenied, match="too late"):
        lifecycle.transition(app, b.id, S.CANCELLED, by=owner)
    assert lifecycle.transition(app, b.id, S.CANCELLED, by=staff).status == S.CANCELLED


@pytest.mark.parametrize(
    ("start", "end", "why"),
    [(at(6), at(7), "past"), (at(9, day=30), at(10, day=30), "ahead"), (at(9), at(9) + timedelta(minutes=15), "length"),
     (at(9), at(14), "length")],
)
def test_create_policy(app: App, start: datetime, end: datetime, why: str) -> None:
    with pytest.raises(PolicyDenied, match=why):
        lifecycle.create(app, user=mk(app), room_id="A101", start=start, end=end)


def test_policy_hook_can_deny(app: App) -> None:
    app.hooks.add("policy.checks", lambda reasons, ctx: [*reasons, "plugin says no"], order=100)
    with pytest.raises(PolicyDenied, match="plugin says no"):
        lifecycle.create(app, user=mk(app), room_id="A101", start=at(9), end=at(10))
    assert lifecycle.list_bookings(app) == []


def test_raising_handler_undoes_the_change(app: App) -> None:
    u = mk(app)
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))

    def boom(event: Event) -> None:
        raise RuntimeError("handler failed")

    app.events.on("booking.cancelled", boom)
    with pytest.raises(RuntimeError):
        lifecycle.transition(app, b.id, S.CANCELLED, by=u)
    assert lifecycle.get_booking(app, b.id) == b
    assert len(history(app, b.id)) == 1


def test_waitlist_recipe_nested_create_in_cancel_handler(app: App) -> None:
    """extension_points recipe: create on the freed slot inside booking.cancelled; a failing
    nested create rolls back alone (savepoint) and the cancel survives."""
    owner, waiting, blocked = mk(app), mk(app), mk(app)
    made: list[str] = []

    def offer(event: Event) -> None:
        p = event.payload
        for who in (blocked, waiting):
            try:
                nb = lifecycle.create(app, user=who, room_id=p["room_id"], start=datetime.fromisoformat(p["start"]),
                                      end=datetime.fromisoformat(p["end"]), source="waitlist", hold_minutes=10)
                made.append(nb.user_id)
            except RoombookError:
                pass

    def deny_blocked(reasons: list[str], ctx: Any) -> list[str]:
        return [*reasons, "blocked"] if ctx.user.id == blocked.id else reasons

    app.hooks.add("policy.checks", deny_blocked, order=100)
    app.events.on("booking.cancelled", offer)
    b = lifecycle.create(app, user=owner, room_id="A101", start=at(9), end=at(10))
    assert lifecycle.transition(app, b.id, S.CANCELLED, by=owner).status == S.CANCELLED
    assert made == [waiting.id]
    live = lifecycle.list_bookings(app, room_id="A101", status=set(lifecycle.LIVE))
    assert [(x.user_id, x.source, x.status) for x in live] == [(waiting.id, "waitlist", S.HELD)]
