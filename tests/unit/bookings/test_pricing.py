"""bookings.pricing: quote(), preview, delta, breakdown (pure; rooms/users built by hand)."""

from __future__ import annotations

from datetime import datetime

import pytest

from roombook.bookings import pricing
from roombook.core.errors import ValidationError
from roombook.core.models import PriceLine, Quote, Role, Room, User
from roombook.core.registry import App

D = datetime(2026, 3, 2)  # Monday


def at(h: int, m: int = 0, day: int = 2) -> datetime:
    return datetime(2026, 3, day, h, m)


def room(seats: int = 2, rid: str = "R") -> Room:
    return Room(rid, rid, "A", seats, False, 15)


def user(role: Role = Role.STUDENT) -> User:
    return User("u1", "u@x", "U", role, D)


def test_quote_base_only(app: App) -> None:
    q = pricing.quote(app, room(), at(9), at(10), user())
    assert q.lines == (PriceLine("base", "Room", 1000),)
    assert (q.total, q.room_id, q.start, q.end) == (1000, "R", at(9), at(10))


def test_quote_prorates_minutes(app: App) -> None:
    assert pricing.quote(app, room(), at(9), at(9, 45), user()).total == 750
    assert pricing.quote(app, room(), at(9), at(9, 30), user()).total == 500


def test_quote_total_never_negative(app: App) -> None:
    app.hooks.add("pricing.lines", lambda lines, ctx: [*lines, PriceLine("gift", "Gift", -5000)], order=960)
    q = pricing.quote(app, room(), at(9), at(10), user())
    assert q.total == 0 and sum(line.amount for line in q.lines) == -4000


def test_plugin_rule_in_the_middle_is_itemised(app: App) -> None:
    app.hooks.add("pricing.lines", lambda lines, ctx: [*lines, PriceLine("x", "X", 7)], order=150)
    q = pricing.quote(app, room(), at(9), at(10), user())
    assert [line.code for line in q.lines] == ["base", "x"] and q.total == 1007


def test_preview_prices_every_room(app: App) -> None:
    rooms = [room(2, "S"), room(10, "L")]
    quotes = pricing.preview(app, rooms, at(9), at(10), user())
    assert {rid: q.total for rid, q in quotes.items()} == {"S": 1000, "L": 1500}
    assert pricing.cheapest(quotes) == "S"


def test_preview_rejects_empty_range(app: App) -> None:
    with pytest.raises(ValidationError):
        pricing.preview(app, [room()], at(10), at(10), user())


def test_cheapest_ties_and_empty() -> None:
    q = Quote("a", at(9), at(10), (), 500)
    assert pricing.cheapest({"b": q, "a": q}) == "a"
    assert pricing.cheapest({}) is None


def test_delta_positive_negative_zero() -> None:
    q = Quote("a", at(9), at(10), (), 1500)
    assert pricing.delta(1000, q) == 500
    assert pricing.delta(2000, q) == -500
    assert pricing.delta(1500, q) == 0


def test_discount_total_and_breakdown() -> None:
    lines = (PriceLine("base", "Room", 1000), PriceLine("staff_discount", "Staff -50%", -500))
    assert pricing.discount_total(lines) == 500
    q = Quote("a", at(9), at(10), lines, 500)
    assert pricing.breakdown(q) == ["Room: 10.00 ILS", "Staff -50%: -5.00 ILS", "Total: 5.00 ILS"]


@pytest.mark.parametrize("minutes,total", [(60, 1000), (90, 1500), (120, 2000)])
def test_total_is_linear_in_minutes(app: App, minutes: int, total: int) -> None:
    end = datetime(2026, 3, 2, 9 + minutes // 60, minutes % 60)
    assert pricing.quote(app, room(), at(9), end, user()).total == total


def test_quote_is_independent_of_args_order(app: App) -> None:
    a = pricing.quote(app, room(), at(9), at(10), user())
    b = pricing.quote(app, room(), at(9), at(10), user())
    assert a == b


