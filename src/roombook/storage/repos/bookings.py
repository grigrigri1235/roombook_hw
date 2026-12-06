"""Bookings, booking_history and price_lines tables (reads + insert).
Status changes are NOT here: only bookings/lifecycle.py writes bookings.status.

Owner: bookings-lifecycle. Functions take the Database and return models from core/models.py.
Internal to the bookings-lifecycle domain: other domains must not import this module.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from roombook.core.models import Booking, BookingStatus, PriceLine
from roombook.storage.db import Database


def _dt(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _booking(row: sqlite3.Row) -> Booking:
    return Booking(
        row["id"], row["room_id"], row["user_id"], datetime.fromisoformat(row["start"]),
        datetime.fromisoformat(row["end"]), BookingStatus(row["status"]), row["price"],
        datetime.fromisoformat(row["created_at"]), datetime.fromisoformat(row["updated_at"]),
        _dt(row["expires_at"]), _dt(row["checked_in_at"]), row["version"], row["source"],
    )


def get(db: Database, booking_id: str) -> Booking | None:
    row = db.query_one("SELECT * FROM bookings WHERE id = ?", (booking_id,))
    return _booking(row) if row else None


def find(
    db: Database,
    *,
    user_id: str | None = None,
    room_id: str | None = None,
    statuses: Iterable[str] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[Booking]:
    """Filters are ANDed. start/end keep bookings overlapping [start, end)."""
    where: list[str] = ["1 = 1"]
    args: list[Any] = []
    if user_id is not None:
        where.append("user_id = ?")
        args.append(user_id)
    if room_id is not None:
        where.append("room_id = ?")
        args.append(room_id)
    if statuses is not None:
        wanted = sorted(str(s) for s in statuses)
        where.append(f"status IN ({', '.join('?' for _ in wanted)})" if wanted else "0 = 1")
        args.extend(wanted)
    if start is not None:
        where.append("end > ?")
        args.append(start.isoformat())
    if end is not None:
        where.append("start < ?")
        args.append(end.isoformat())
    rows = db.query(f"SELECT * FROM bookings WHERE {' AND '.join(where)} ORDER BY start, id", args)
    return [_booking(r) for r in rows]


def insert(db: Database, b: Booking) -> Booking:
    db.execute(
        "INSERT INTO bookings (id, room_id, user_id, start, end, status, price, created_at, updated_at, "
        "expires_at, checked_in_at, version, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            b.id, b.room_id, b.user_id, b.start.isoformat(), b.end.isoformat(), str(b.status), b.price,
            b.created_at.isoformat(), b.updated_at.isoformat(), b.expires_at.isoformat() if b.expires_at else None,
            b.checked_in_at.isoformat() if b.checked_in_at else None, b.version, b.source,
        ),
    )
    return b


def insert_price_lines(db: Database, booking_id: str, lines: Iterable[PriceLine]) -> None:
    for pos, line in enumerate(lines):
        db.execute(
            "INSERT INTO price_lines (booking_id, position, code, label, amount) VALUES (?, ?, ?, ?, ?)",
            (booking_id, pos, line.code, line.label, line.amount),
        )


def price_lines(db: Database, booking_id: str) -> list[PriceLine]:
    rows = db.query("SELECT * FROM price_lines WHERE booking_id = ? ORDER BY position", (booking_id,))
    return [PriceLine(r["code"], r["label"], r["amount"]) for r in rows]


def add_history(
    db: Database, booking_id: str, frm: str | None, to: str, by_user_id: str | None, reason: str, at: datetime
) -> None:
    db.execute(
        "INSERT INTO booking_history (booking_id, from_status, to_status, by_user_id, reason, at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (booking_id, frm, to, by_user_id, reason, at.isoformat()),
    )


def history(db: Database, booking_id: str) -> list[dict[str, Any]]:
    rows = db.query("SELECT * FROM booking_history WHERE booking_id = ? ORDER BY id", (booking_id,))
    return [dict(r) for r in rows]


def set_checked_in(db: Database, booking_id: str, at: datetime) -> None:
    db.execute("UPDATE bookings SET checked_in_at = ?, updated_at = ? WHERE id = ?", (at.isoformat(), at.isoformat(), booking_id))


def update_slot(db: Database, b: Booking) -> None:
    """Write the editable fields (room, range, price, updated_at) of `b`. Never the state column."""
    db.execute(
        "UPDATE bookings SET room_id = ?, start = ?, end = ?, price = ?, updated_at = ? WHERE id = ?",
        (b.room_id, b.start.isoformat(), b.end.isoformat(), b.price, b.updated_at.isoformat(), b.id),
    )


def replace_price_lines(db: Database, booking_id: str, lines: Iterable[PriceLine]) -> None:
    db.execute("DELETE FROM price_lines WHERE booking_id = ?", (booking_id,))
    insert_price_lines(db, booking_id, lines)
