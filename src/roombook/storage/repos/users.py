"""Users and tokens tables.

Owner: users. Functions take the Database and return models from core/models.py.
Internal to the users domain: other domains must not import this module.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from roombook.core.models import Role, User
from roombook.storage.db import Database


def _user(row: sqlite3.Row) -> User:
    return User(row["id"], row["email"], row["name"], Role(row["role"]), datetime.fromisoformat(row["created_at"]))


def get(db: Database, user_id: str) -> User | None:
    row = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    return _user(row) if row else None


def get_by_email(db: Database, email: str) -> User | None:
    row = db.query_one("SELECT * FROM users WHERE email = ?", (email,))
    return _user(row) if row else None


def insert(db: Database, user: User) -> User:
    db.execute(
        "INSERT INTO users (id, email, name, role, created_at) VALUES (?, ?, ?, ?, ?)",
        (user.id, user.email, user.name, str(user.role), user.created_at.isoformat()),
    )
    return user


def insert_token(db: Database, token: str, user_id: str, at: datetime) -> None:
    db.execute("INSERT INTO tokens (token, user_id, created_at) VALUES (?, ?, ?)", (token, user_id, at.isoformat()))


def token_exists(db: Database, token: str) -> bool:
    return db.query_one("SELECT 1 FROM tokens WHERE token = ?", (token,)) is not None


def user_for_token(db: Database, token: str) -> User | None:
    """The user of a token that is not revoked."""
    row = db.query_one(
        "SELECT u.* FROM tokens t JOIN users u ON u.id = t.user_id WHERE t.token = ? AND t.revoked_at IS NULL",
        (token,),
    )
    return _user(row) if row else None


def revoke_token(db: Database, token: str, at: datetime) -> None:
    db.execute("UPDATE tokens SET revoked_at = ? WHERE token = ? AND revoked_at IS NULL", (at.isoformat(), token))


def list_users(db: Database, role: Role | None = None, *, limit: int = 100, offset: int = 0) -> list[User]:
    """Users ordered by created_at then id, optionally of one role."""
    where, params = ("WHERE role = ?", [str(role)]) if role is not None else ("", [])
    rows = db.query(
        f"SELECT * FROM users {where} ORDER BY created_at, id LIMIT ? OFFSET ?",  # noqa: S608 (fixed fragments)
        (*params, limit, offset),
    )
    return [_user(r) for r in rows]


def count_by_role(db: Database) -> dict[Role, int]:
    """How many users hold each role; roles with no users count 0."""
    counts = {role: 0 for role in Role}
    for row in db.query("SELECT role, COUNT(*) AS n FROM users GROUP BY role"):
        counts[Role(row["role"])] = int(row["n"])
    return counts


def update_name(db: Database, user_id: str, name: str) -> None:
    db.execute("UPDATE users SET name = ? WHERE id = ?", (name, user_id))


def update_role(db: Database, user_id: str, role: Role) -> None:
    db.execute("UPDATE users SET role = ? WHERE id = ?", (str(role), user_id))


def tokens_for_user(db: Database, user_id: str) -> list[sqlite3.Row]:
    """Raw token rows (token, created_at, revoked_at) of a user, oldest first."""
    return db.query("SELECT token, created_at, revoked_at FROM tokens WHERE user_id = ? ORDER BY created_at, token", (user_id,))


def tokens_with_prefix(db: Database, prefix: str) -> list[str]:
    """Every stored token (revoked or not) whose first characters are `prefix`."""
    rows = db.query("SELECT token FROM tokens WHERE substr(token, 1, ?) = ? ORDER BY token", (len(prefix), prefix))
    return [r["token"] for r in rows]


def token_owner(db: Database, token: str) -> str | None:
    """The user id a token belongs to, revoked or not."""
    row = db.query_one("SELECT user_id FROM tokens WHERE token = ?", (token,))
    return row["user_id"] if row else None


def revoke_all_tokens(db: Database, user_id: str, at: datetime, *, keep: str | None = None) -> int:
    """Revoke every live token of a user except `keep`. Returns how many were revoked."""
    cur = db.execute(
        "UPDATE tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL AND token IS NOT ?",
        (at.isoformat(), user_id, keep),
    )
    return cur.rowcount
