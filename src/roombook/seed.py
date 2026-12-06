"""Seed data: extra rooms, users per role and ~3 weeks of bookings in mixed states.

load(app) replays seed/seed.json in time order on a private clock, through the public domain
functions (create, pay, check_in, transition, app.tick), so every row, mail and ledger line is
real. Day offsets are relative to today (app clock); afterwards the app clock is restored.
Use it on a fresh app only (it creates users and bookings)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from roombook.core import clock as clock_mod
from roombook.core.clock import FakeClock
from roombook.core.models import BookingStatus, Role, Room, User
from roombook.core.registry import App

SEED_FILE = Path(__file__).resolve().parents[2] / "seed" / "seed.json"
PAID_STATES = {"confirmed", "completed", "no_show", "cancelled_paid"}


def load(app: App, path: Path | None = None) -> dict[str, Any]:
    """Load the seed. Returns {"users": {key: (User, token)}, "bookings": {state: count}}."""
    from roombook.bookings import lifecycle
    from roombook.payments import pay
    from roombook.rooms import catalog
    from roombook.users import accounts

    data = json.loads((path or SEED_FILE).read_text(encoding="utf-8"))
    now = clock_mod.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_clock = FakeClock(today - timedelta(days=16))
    clock_mod.install(start_clock)  # create_user stamps rows with the clock
    try:
        for r in data["rooms"]:
            catalog.add_room(app, Room(**r))
        admin = accounts.ensure_admin(app)
        users: dict[str, tuple[User, str]] = {
            u["key"]: accounts.create_user(app, email=u["email"], name=u["name"], role=Role(u["role"]), by=admin)
            for u in data["users"]
        }
        actions: list[tuple[datetime, int, Any]] = []
        booked: dict[str, str] = {}  # seed index -> booking id

        def add(when: datetime, seq: int, fn: Any) -> None:
            actions.append((min(when, now), seq, fn))

        for i, b in enumerate(data["bookings"]):
            day = today + timedelta(days=b["day"])
            start = _at(day, b["start"])
            end = _at(day, b["end"])
            user, state = users[b["user"]][0], b["state"]
            if state in ("held", "pending"):
                created = now - timedelta(minutes=5)
            else:
                created = min(start - timedelta(days=1), now - timedelta(hours=1))
            key = str(i)

            def create(user: User = user, room: str = b["room"], start: datetime = start, end: datetime = end, key: str = key) -> None:
                booked[key] = lifecycle.create(app, user=user, room_id=room, start=start, end=end).id

            add(created, 0, create)
            if state in PAID_STATES:
                add(created + timedelta(minutes=10), 1, lambda u=user, k=key: pay.pay(app, booked[k], by=u))
            if state == "completed":
                add(start, 2, lambda u=user, k=key: lifecycle.check_in(app, booked[k], by=u))
            if state in ("cancelled", "cancelled_paid"):
                add(start - timedelta(hours=3) if state == "cancelled_paid" else created + timedelta(minutes=5), 3, lambda u=user, k=key: lifecycle.transition(
                    app, booked[k], BookingStatus.CANCELLED, by=u, reason="plans changed"))
        actions.append((now, 9, lambda: None))
        for when, _, fn in sorted(actions, key=lambda a: (a[0], a[1])):
            start_clock.set(max(when, start_clock.now()))
            fn()
            app.tick()  # jobs expire, no-show and complete as time passes
        counts: dict[str, int] = {}
        for bk in lifecycle.list_bookings(app):
            counts[str(bk.status)] = counts.get(str(bk.status), 0) + 1
    finally:
        clock_mod.install(app.clock)
    return {"users": users, "bookings": counts}


def _at(day: datetime, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return day.replace(hour=int(h), minute=int(m))
