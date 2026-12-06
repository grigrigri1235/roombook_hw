"""The four functions routes.py calls: replace each body (docs/spec_waitlist.md).
An "entry" is a dict: id, user_id, room_id, start, end (datetimes), status, position (int | None),
hold_id (str | None), hold_expires_at (datetime | None). Errors: raise RoombookError subclasses."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from roombook.core.models import Booking, User
from roombook.core.registry import App


def join(app: App, user: User, room_id: str, start: datetime, end: datetime) -> dict[str, Any]:
    """Put `user` in the line of (room, start, end); return the entry (status "waiting").
    Raise NotFound (unknown room), ValidationError (start not in the future),
    Conflict (slot free, already in this line, or line full)."""
    raise NotImplementedError("insert your function here")


def line(app: App, user: User, room_id: str, day: date) -> list[dict[str, Any]]:
    """Entries of that room and day, all statuses, in join order. Students see only their own, staff all."""
    raise NotImplementedError("insert your function here")


def leave(app: App, user: User, entry_id: str) -> dict[str, Any]:
    """Take the entry out of the line (its hold, if any, is cancelled); return it (status "left").
    Raise NotFound (no such entry, or not the user's and no staff), InvalidTransition (not waiting/offered)."""
    raise NotImplementedError("insert your function here")


def confirm(app: App, user: User, hold_id: str) -> Booking:
    """Pay the user's hold; return its booking (status "confirmed"), charged once even if repeated.
    Raise NotFound (not this user's waitlist hold), InvalidTransition (hold expired or cancelled)."""
    raise NotImplementedError("insert your function here")
