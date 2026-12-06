"""quote(): what a booking costs. Price rules are hooks on the "pricing.lines" chain
(core rules and their order: price_rules.py). The price is fixed at creation; it is never
recomputed. Besides quote() this module offers read-only helpers on top of it: a price
preview for a list of rooms (search results), a delta between two quotes (for a booking
edit) and a printable breakdown."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from roombook.core import money
from roombook.core.errors import ValidationError
from roombook.core.models import PriceLine, Quote, Room, User
from roombook.core.registry import App


@dataclass(frozen=True)
class PriceContext:
    app: App
    room: Room
    user: User
    start: datetime
    end: datetime
    minutes: int


def quote(app: App, room: Room, start: datetime, end: datetime, user: User) -> Quote:
    """Run app.hooks.run("pricing.lines", [], PriceContext(...)) (a list[PriceLine]);
    Quote.lines = tuple(that list); total = max(0, sum(amounts))."""
    minutes = int((end - start).total_seconds() // 60)
    lines = app.hooks.run("pricing.lines", [], PriceContext(app, room, user, start, end, minutes))
    return Quote(room.id, start, end, tuple(lines), max(0, sum(line.amount for line in lines)))


def preview(app: App, rooms: list[Room], start: datetime, end: datetime, user: User) -> dict[str, Quote]:
    """Quote every room for one range, keyed by room id (price column of a search result).
    Pure: it checks nothing about availability. ValidationError if end <= start."""
    if end <= start:
        raise ValidationError("end must be after start")
    return {room.id: quote(app, room, start, end, user) for room in rooms}


def cheapest(quotes: dict[str, Quote]) -> str | None:
    """Room id with the lowest total (ties: lowest id); None for no quotes."""
    return min(quotes, key=lambda rid: (quotes[rid].total, rid), default=None)


def delta(old_total: int, new: Quote) -> int:
    """What a re-priced booking costs more (positive: charge the difference) or less
    (negative: refund it) than the `old_total` already paid."""
    return new.total - old_total


def discount_total(lines: tuple[PriceLine, ...] | list[PriceLine]) -> int:
    """Sum of the negative lines, as a positive number of agorot saved."""
    return -sum(line.amount for line in lines if line.amount < 0)


def breakdown(q: Quote, currency: str = "ILS") -> list[str]:
    """One text line per price line plus a total line: '<label>: <amount>'."""
    out = [f"{line.label}: {money.fmt(line.amount, currency)}" for line in q.lines]
    out.append(f"Total: {money.fmt(q.total, currency)}")
    return out
