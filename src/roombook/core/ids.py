"""Readable, deterministic ids ("bk_000001") from the id_counters table.

Ids are given out inside the caller's transaction, so a rolled-back create does not
use up a number. Tokens are random (secrets), never ids.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from roombook.storage.db import Database

PREFIX = {
    "user": "u",
    "booking": "bk",
    "payment": "pay",
    "ledger": "le",
    "mail": "m",
    "closure": "cl",
}


def new_id(db: Database, kind: str) -> str:
    """Next id for `kind` (a key of PREFIX, or any plugin-chosen prefix)."""
    prefix = PREFIX.get(kind, kind)
    with db.tx():
        db.execute(
            "INSERT INTO id_counters(prefix, next) VALUES (?, 1) "
            "ON CONFLICT(prefix) DO UPDATE SET next = next + 1",
            (prefix,),
        )
        row = db.query_one("SELECT next FROM id_counters WHERE prefix = ?", (prefix,))
    assert row is not None
    return f"{prefix}_{row['next']:06d}"


def new_token() -> str:
    """A random API token."""
    return secrets.token_urlsafe(24)
