"""Room search. Core filters, then the "search.results" hook chain."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from roombook.core.errors import ValidationError
from roombook.core.models import Room, User
from roombook.core.registry import App
from roombook.rooms import availability
from roombook.storage.repos import rooms as repo


@dataclass(frozen=True)
class SearchQuery:
    seats: int = 1
    building: str | None = None
    whiteboard: bool | None = None
    start: datetime | None = None  # with end: only rooms free for that range
    end: datetime | None = None
    user: User | None = None


def search(app: App, query: SearchQuery) -> list[Room]:
    """Active rooms matching the query, sorted by (seats, id), then passed through
    app.hooks.run("search.results", rooms, query).

    ValidationError: seats < 1, only one of start/end, or a range that is off the grid,
    outside opening hours or not on one day (the same rules as a booking)."""
    if query.seats < 1:
        raise ValidationError("seats must be at least 1")
    if (query.start is None) != (query.end is None):
        raise ValidationError("start and end go together")
    rooms = repo.search(app.db, seats=query.seats, building=query.building, whiteboard=query.whiteboard)
    if query.start is not None and query.end is not None:
        availability.check_range(app, query.start, query.end)
        rooms = [r for r in rooms if availability.is_free(app, r.id, query.start, query.end)]
    return list(app.hooks.run("search.results", rooms, query))
