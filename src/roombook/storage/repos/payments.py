"""Payments table (intents keyed by idempotency key).

Owner: payments-core. Functions take the Database and return models from core/models.py.
Internal to the payments-core domain: other domains must not import this module.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from roombook.core.models import Payment
from roombook.storage.db import Database

OPEN_STATUSES = ("started", "unknown")


def _payment(row: sqlite3.Row) -> Payment:
    return Payment(
        row["id"], row["booking_id"], row["kind"], row["key"], row["amount"], row["status"],
        row["gateway_ref"], row["attempts"], datetime.fromisoformat(row["created_at"]),
        datetime.fromisoformat(row["updated_at"]),
    )


def get(db: Database, key: str) -> Payment | None:
    row = db.query_one("SELECT * FROM payments WHERE key = ?", (key,))
    return _payment(row) if row else None


def insert(db: Database, p: Payment) -> Payment:
    db.execute(
        "INSERT INTO payments (id, booking_id, kind, key, amount, status, gateway_ref, attempts, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (p.id, p.booking_id, p.kind, p.key, p.amount, p.status, p.gateway_ref, p.attempts,
         p.created_at.isoformat(), p.updated_at.isoformat()),
    )
    return p


def find_open(db: Database, kind: str) -> list[Payment]:
    """Intents of `kind` that are still "started" or "unknown", oldest first."""
    marks = ", ".join("?" for _ in OPEN_STATUSES)
    rows = db.query(
        f"SELECT * FROM payments WHERE kind = ? AND status IN ({marks}) ORDER BY created_at, id",
        (kind, *OPEN_STATUSES),
    )
    return [_payment(r) for r in rows]


def set_status(
    db: Database, key: str, status: str, gateway_ref: str | None, bump_attempts: bool, at: datetime
) -> None:
    """Write the new status; a None gateway_ref keeps the stored one."""
    db.execute(
        "UPDATE payments SET status = ?, gateway_ref = COALESCE(?, gateway_ref), "
        "attempts = attempts + ?, updated_at = ? WHERE key = ?",
        (status, gateway_ref, 1 if bump_attempts else 0, at.isoformat(), key),
    )
