"""API tokens: "Authorization: Bearer <token>".

A token never expires on its own; it lives until revoked. A user may hold several
(one per device). Listing shows only a short prefix so tokens never leak through the API.
Tokens are stored in clear text (teaching app, see audit #12): treat the database file as a secret.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from roombook.core import clock, ids
from roombook.core.errors import Forbidden, NotFound, ValidationError
from roombook.core.models import User
from roombook.core.registry import App
from roombook.storage.repos import users as repo
from roombook.users import roles

PREFIX_LEN = 6


@dataclass(frozen=True)
class TokenInfo:
    """What a user may see about one of their tokens."""

    prefix: str
    created_at: datetime
    revoked_at: datetime | None

    @property
    def live(self) -> bool:
        return self.revoked_at is None


def issue(app: App, user_id: str) -> str:
    token = ids.new_token()
    with app.db.tx():
        repo.insert_token(app.db, token, user_id, clock.now())
    return token


def issue_for(app: App, user_id: str, *, by: User) -> str:
    """A new token for `user_id`, asked for by `by`: the user itself or an admin."""
    if by.id != user_id and not roles.is_admin(by):
        raise Forbidden("only an admin may issue tokens for another user")
    if repo.get(app.db, user_id) is None:
        raise NotFound(f"no user {user_id}")
    return issue(app, user_id)


def resolve(app: App, token: str) -> User | None:
    """The token's user, or None if unknown or revoked."""
    return repo.user_for_token(app.db, token) if token else None


def revoke(app: App, token: str) -> None:
    with app.db.tx():
        repo.revoke_token(app.db, token, clock.now())


def find_by_prefix(app: App, prefix: str) -> str:
    """The full token that starts with `prefix` (as shown by list_tokens), revoked or not.
    ValidationError if the prefix is not PREFIX_LEN characters or matches several tokens,
    NotFound if none."""
    if len(prefix) != PREFIX_LEN:
        raise ValidationError(f"a token prefix has {PREFIX_LEN} characters")
    hits = repo.tokens_with_prefix(app.db, prefix)
    if not hits:
        raise NotFound("no such token")
    if len(hits) > 1:
        raise ValidationError("prefix matches several tokens")
    return hits[0]


def revoke_as(app: App, token: str, *, by: User) -> None:
    """Revoke a token on behalf of `by`: its owner or an admin. Unknown token = NotFound."""
    owner = repo.token_owner(app.db, token)
    if owner is None:
        raise NotFound("no such token")
    if owner != by.id and not roles.is_admin(by):
        raise Forbidden("not your token")
    revoke(app, token)


def rotate(app: App, token: str) -> str:
    """Swap a live token for a new one in one transaction. Unknown or revoked = NotFound."""
    with app.db.tx():
        user = repo.user_for_token(app.db, token)
        if user is None:
            raise NotFound("no such live token")
        now = clock.now()
        repo.revoke_token(app.db, token, now)
        fresh = ids.new_token()
        repo.insert_token(app.db, fresh, user.id, now)
    return fresh


def revoke_all(app: App, user_id: str, *, keep: str | None = None) -> int:
    """Log a user out everywhere (except `keep`, e.g. the token making the call)."""
    with app.db.tx():
        return repo.revoke_all_tokens(app.db, user_id, clock.now(), keep=keep)


def list_tokens(app: App, user_id: str) -> list[TokenInfo]:
    """The user's tokens, oldest first, shown by prefix only."""
    return [
        TokenInfo(
            prefix=row["token"][:PREFIX_LEN],
            created_at=datetime.fromisoformat(row["created_at"]),
            revoked_at=datetime.fromisoformat(row["revoked_at"]) if row["revoked_at"] else None,
        )
        for row in repo.tokens_for_user(app.db, user_id)
    ]
