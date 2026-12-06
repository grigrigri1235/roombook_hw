"""Rooms and closures tables.

Owner: rooms. Functions take the Database and return models from core/models.py.
Internal to the rooms domain: other domains must not import this module.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from roombook.core.models import Closure, Room
from roombook.storage.db import Database


def _room(row: sqlite3.Row) -> Room:
    return Room(
        row["id"], row["name"], row["building"], row["seats"], bool(row["whiteboard"]),
        row["cleaning_minutes"], bool(row["active"]),
    )


def _closure(row: sqlite3.Row) -> Closure:
    return Closure(
        row["id"], row["room_id"], datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]),
        row["reason"], row["created_by"], datetime.fromisoformat(row["created_at"]),
    )


def get(db: Database, room_id: str) -> Room | None:
    row = db.query_one("SELECT * FROM rooms WHERE id = ?", (room_id,))
    return _room(row) if row else None


def list_all(db: Database, *, include_inactive: bool = False) -> list[Room]:
    sql = "SELECT * FROM rooms" + ("" if include_inactive else " WHERE active = 1") + " ORDER BY id"
    return [_room(r) for r in db.query(sql)]


def insert(db: Database, room: Room) -> Room:
    db.execute(
        "INSERT INTO rooms (id, name, building, seats, whiteboard, cleaning_minutes, active) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (room.id, room.name, room.building, room.seats, int(room.whiteboard), room.cleaning_minutes, int(room.active)),
    )
    return room


def update_room(db: Database, room: Room) -> Room:
    """Overwrite every mutable column of an existing room (id is the key)."""
    db.execute(
        "UPDATE rooms SET name = ?, building = ?, seats = ?, whiteboard = ?, cleaning_minutes = ?, active = ? WHERE id = ?",
        (room.name, room.building, room.seats, int(room.whiteboard), room.cleaning_minutes, int(room.active), room.id),
    )
    return room


def search(
    db: Database, *, seats: int = 1, building: str | None = None, whiteboard: bool | None = None
) -> list[Room]:
    """Active rooms with at least `seats` seats, ordered by (seats, id)."""
    sql, args = "SELECT * FROM rooms WHERE active = 1 AND seats >= ?", [seats]
    if building is not None:
        sql += " AND building = ?"
        args.append(building)
    if whiteboard is not None:
        sql += " AND whiteboard = ?"
        args.append(int(whiteboard))
    return [_room(r) for r in db.query(sql + " ORDER BY seats, id", args)]


def buildings(db: Database) -> list[str]:
    """Buildings that have at least one active room, sorted."""
    return [r["building"] for r in db.query("SELECT DISTINCT building FROM rooms WHERE active = 1 ORDER BY building")]


def get_closure(db: Database, closure_id: str) -> Closure | None:
    row = db.query_one("SELECT * FROM closures WHERE id = ?", (closure_id,))
    return _closure(row) if row else None


def insert_closure(db: Database, c: Closure) -> Closure:
    db.execute(
        "INSERT INTO closures (id, room_id, start, end, reason, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (c.id, c.room_id, c.start.isoformat(), c.end.isoformat(), c.reason, c.created_by, c.created_at.isoformat()),
    )
    return c


def closures_overlapping(db: Database, start: datetime, end: datetime, room_id: str | None = None) -> list[Closure]:
    """Closures overlapping [start, end). room_id given: that room's own plus all-rooms ones."""
    sql, args = "SELECT * FROM closures WHERE start < ? AND end > ?", [end.isoformat(), start.isoformat()]
    if room_id is not None:
        sql += " AND (room_id IS NULL OR room_id = ?)"
        args.append(room_id)
    return [_closure(r) for r in db.query(sql + " ORDER BY start, id", args)]
