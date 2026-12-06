"""Fixtures shared by the bookings unit tests (test files cannot import each other)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest

from roombook.bookings import lifecycle
from roombook.core.models import Booking, BookingStatus, Role, User
from roombook.core.registry import App
from roombook.users import accounts


@pytest.fixture
def mk(app: App) -> Callable[..., User]:
    """mk(role=Role.STUDENT) -> a new user."""

    def _mk(role: Role = Role.STUDENT) -> User:
        n = len(app.db.query("SELECT id FROM users"))
        return accounts.create_user(
            app, email=f"u{n}@campus.example", name=f"U{n}", role=role, by=accounts.ensure_admin(app)
        )[0]

    return _mk


@pytest.fixture
def at() -> Callable[..., datetime]:
    """at(hour, minute=0, day=2) -> datetime in March 2026 (day 2 is the Monday the clock starts on)."""
    return lambda hour, minute=0, day=2: datetime(2026, 3, day, hour, minute)


@pytest.fixture
def confirmed(app: App) -> Callable[..., Booking]:
    """confirmed(user, room_id, start, end) -> a CONFIRMED booking (the system confirms it, no payment)."""

    def _confirmed(user: User, room_id: str, start: datetime, end: datetime) -> Booking:
        b = lifecycle.create(app, user=user, room_id=room_id, start=start, end=end)
        return lifecycle.transition(app, b.id, BookingStatus.CONFIRMED, by=None, reason="paid")

    return _confirmed


@pytest.fixture
def flat_pricing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fake pricing.quote (built by a sibling agent): 1000 agorot per started hour, one "base" line,
    so lifecycle tests do not depend on the price rule chain."""
    from roombook.bookings import pricing
    from roombook.core import money
    from roombook.core.models import PriceLine, Quote

    def quote(app: App, room: Any, start: datetime, end: datetime, user: User) -> Quote:
        amount = money.prorate(1000, int((end - start).total_seconds() // 60))
        return Quote(room.id, start, end, (PriceLine("base", "Room", amount),), amount)

    monkeypatch.setattr(pricing, "quote", quote)
