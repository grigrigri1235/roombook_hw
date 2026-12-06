"""Rooms by id; admins add rooms, staff can switch one off."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import replace

from roombook.core import clock
from roombook.core.errors import Conflict, NotFound, ValidationError
from roombook.core.models import Room
from roombook.core.registry import App
from roombook.storage.repos import rooms as repo

_ID = re.compile(r"[A-Za-z0-9_-]{1,16}")


def get_room(app: App, room_id: str) -> Room:
    """The room (active or not), or NotFound."""
    room = repo.get(app.db, room_id)
    if room is None:
        raise NotFound(f"no room {room_id}")
    return room


def list_rooms(app: App, *, include_inactive: bool = False) -> list[Room]:
    return repo.list_all(app.db, include_inactive=include_inactive)


def buildings(app: App) -> list[str]:
    """Buildings with at least one active room."""
    return repo.buildings(app.db)


def validate(room: Room) -> None:
    """ValidationError unless the room's fields make sense."""
    if not _ID.fullmatch(room.id):
        raise ValidationError("room id must be 1-16 letters, digits, '-' or '_'")
    if not room.name.strip() or not room.building.strip():
        raise ValidationError("room name and building are required")
    if room.seats < 1:
        raise ValidationError("a room needs at least 1 seat")
    if room.cleaning_minutes < 0 or room.cleaning_minutes % 15:
        raise ValidationError("cleaning_minutes must be a non-negative multiple of 15 (the slot grid)")


def add_room(app: App, room: Room) -> Room:
    """Insert a room. Bad fields = ValidationError, duplicate id = Conflict."""
    validate(room)
    with app.db.tx():
        try:
            return repo.insert(app.db, room)
        except sqlite3.IntegrityError:
            raise Conflict(f"room {room.id} exists") from None


def update_room(app: App, room_id: str, **changes: object) -> Room:
    """Change name, building, seats, whiteboard or cleaning_minutes (not the id or `active`).

    Changing the cleaning buffer or seats never touches bookings that already exist."""
    allowed = {"name", "building", "seats", "whiteboard", "cleaning_minutes"}
    if unknown := set(changes) - allowed:
        raise ValidationError(f"cannot change {', '.join(sorted(unknown))}")
    with app.db.tx():
        room = replace(get_room(app, room_id), **changes)  # type: ignore[arg-type]
        validate(room)
        return repo.update_room(app.db, room)


def set_active(app: App, room_id: str, active: bool) -> Room:
    """Switch a room on or off. Switching off is Conflict while a live booking
    that has not ended is still in it: close the room instead (rooms.closures)."""
    from roombook.bookings import lifecycle

    with app.db.tx():
        room = get_room(app, room_id)
        if room.active and not active:
            pending = lifecycle.list_bookings(
                app, room_id=room_id, status=set(lifecycle.LIVE), start=clock.now()
            )
            if pending:
                raise Conflict(f"room {room_id} has {len(pending)} live booking(s); close it instead")
        return repo.update_room(app.db, replace(room, active=active))
