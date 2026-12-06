"""Ledger table (append-only).

Owner: payments-ledger. Functions take the Database and return models from core/models.py.
Internal to the payments-ledger domain: other domains must not import this module.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from roombook.core.models import LedgerEntry
from roombook.storage.db import Database


def _entry(row: sqlite3.Row) -> LedgerEntry:
    return LedgerEntry(
        row["id"], row["booking_id"], row["kind"], row["amount"], row["payment_key"],
        datetime.fromisoformat(row["at"]),
    )


def insert(db: Database, e: LedgerEntry) -> LedgerEntry:
    db.execute(
        "INSERT INTO ledger (id, booking_id, kind, amount, payment_key, at) VALUES (?, ?, ?, ?, ?, ?)",
        (e.id, e.booking_id, e.kind, e.amount, e.payment_key, e.at.isoformat()),
    )
    return e


def find_by_key(db: Database, kind: str, payment_key: str) -> LedgerEntry | None:
    row = db.query_one("SELECT * FROM ledger WHERE kind = ? AND payment_key = ?", (kind, payment_key))
    return _entry(row) if row else None


def list_entries(db: Database, booking_id: str | None = None) -> list[LedgerEntry]:
    """Ordered by (at, id); one booking, or all."""
    if booking_id is None:
        rows = db.query("SELECT * FROM ledger ORDER BY at, id")
    else:
        rows = db.query("SELECT * FROM ledger WHERE booking_id = ? ORDER BY at, id", (booking_id,))
    return [_entry(r) for r in rows]


def sum_kind(db: Database, booking_id: str, kind: str) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM ledger WHERE booking_id = ? AND kind = ?", (booking_id, kind)
    )
    assert row is not None
    return int(row["s"])


def sums_by_booking(db: Database) -> dict[str, tuple[int, int]]:
    """booking_id -> (charges, refunds), only bookings that have entries."""
    rows = db.query(
        "SELECT booking_id, "
        "SUM(CASE WHEN kind = 'charge' THEN amount ELSE 0 END) AS charges, "
        "SUM(CASE WHEN kind = 'refund' THEN amount ELSE 0 END) AS refunds "
        "FROM ledger GROUP BY booking_id"
    )
    return {r["booking_id"]: (int(r["charges"]), int(r["refunds"])) for r in rows}
