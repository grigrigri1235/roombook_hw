"""Outbox table.

Owner: notify. Functions take the Database and return models from core/models.py.
Internal to the notify domain: other domains must not import this module.
Mapping: Mail.to <-> column to_addr; every other Mail field has the same column name.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from roombook.core.models import Mail
from roombook.storage.db import Database


def _mail(row: sqlite3.Row) -> Mail:
    return Mail(
        row["id"], row["to_addr"], row["subject"], row["body"], row["template"], row["booking_id"],
        datetime.fromisoformat(row["created_at"]),
        datetime.fromisoformat(row["sent_at"]) if row["sent_at"] else None,
    )


def insert(db: Database, mail: Mail) -> Mail:
    db.execute(
        "INSERT INTO outbox (id, to_addr, subject, body, template, booking_id, created_at, sent_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            mail.id, mail.to, mail.subject, mail.body, mail.template, mail.booking_id,
            mail.created_at.isoformat(), mail.sent_at.isoformat() if mail.sent_at else None,
        ),
    )
    return mail


def get(db: Database, mail_id: str) -> Mail | None:
    row = db.query_one("SELECT * FROM outbox WHERE id = ?", (mail_id,))
    return _mail(row) if row else None


def find(
    db: Database,
    *,
    to: str | None = None,
    template: str | None = None,
    booking_id: str | None = None,
    subject: str | None = None,
) -> list[Mail]:
    """Filters are ANDed; creation order (created_at, id)."""
    where: list[str] = ["1 = 1"]
    args: list[str] = []
    for column, value in (("to_addr", to), ("template", template), ("booking_id", booking_id), ("subject", subject)):
        if value is not None:
            where.append(f"{column} = ?")
            args.append(value)
    rows = db.query(f"SELECT * FROM outbox WHERE {' AND '.join(where)} ORDER BY created_at, id", args)
    return [_mail(r) for r in rows]


def mark_sent(db: Database, mail_id: str, at: datetime) -> None:
    """Set sent_at once; a mail already sent keeps its first time."""
    db.execute("UPDATE outbox SET sent_at = ? WHERE id = ? AND sent_at IS NULL", (at.isoformat(), mail_id))
