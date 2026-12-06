"""Accounts. Anyone may create a student; only an admin may create staff or admin.

Also: lookups and listing (staff), renaming (self or admin), role changes (admin only,
never leaving the system without an admin). Emails are stored trimmed and lower-case.
"""

from __future__ import annotations

import re

from roombook.core import clock, ids
from roombook.core.errors import Conflict, Forbidden, NotFound, ValidationError
from roombook.core.models import Role, User
from roombook.core.registry import App
from roombook.storage.repos import users as repo
from roombook.users import roles, tokens

MAX_NAME = 80
MAX_PAGE = 500  # same cap as the other list routes (web.params.MAX_LIMIT)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+$")


def normalize_email(email: str) -> str:
    """Trimmed, lower-case email; ValidationError if it is not one."""
    if not isinstance(email, str):
        raise ValidationError("email must be a string")
    email = email.strip().lower()
    if not _EMAIL.match(email):
        raise ValidationError("email and name are required")
    return email


def clean_name(name: str) -> str:
    """Trimmed display name with collapsed spaces; ValidationError if empty or too long."""
    if not isinstance(name, str):
        raise ValidationError("name must be a string")
    name = " ".join(name.split())
    if not name:
        raise ValidationError("email and name are required")
    if len(name) > MAX_NAME:
        raise ValidationError(f"name longer than {MAX_NAME} characters")
    return name


def create_user(app: App, *, email: str, name: str, role: Role = Role.STUDENT, by: User | None = None) -> tuple[User, str]:
    """Create a user and its first token. Emits user.created. Duplicate email = Conflict;
    role != student without an admin `by` = Forbidden."""
    email, name, role = normalize_email(email), clean_name(name), roles.parse(role)
    if not roles.can_grant(by, role):
        raise Forbidden("only an admin may create staff or admin users")
    with app.db.tx():
        if repo.get_by_email(app.db, email) is not None:
            raise Conflict(f"email {email} is taken")
        user = repo.insert(app.db, User(ids.new_id(app.db, "user"), email, name, role, clock.now()))
        token = tokens.issue(app, user.id)
        app.events.emit("user.created", {"user_id": user.id, "email": user.email, "role": str(user.role)})
    return user, token


def get_user(app: App, user_id: str) -> User:
    """The user, or NotFound."""
    user = repo.get(app.db, user_id)
    if user is None:
        raise NotFound(f"no user {user_id}")
    return user


def find_by_email(app: App, email: str) -> User | None:
    """The user with this email (any case), or None."""
    try:
        return repo.get_by_email(app.db, normalize_email(email))
    except ValidationError:
        return None


def view_user(app: App, user_id: str, *, by: User | None) -> User:
    """A user as seen by `by`: themselves, or anyone if `by` is staff."""
    roles.require_self_or_staff(by, user_id)
    return get_user(app, user_id)


def list_users(app: App, *, by: User | None, role: Role | str | None = None, limit: int = 50, offset: int = 0) -> list[User]:
    """Staff/admin only. Oldest first, paged."""
    roles.require_staff(by)
    if not (1 <= limit <= MAX_PAGE) or offset < 0:
        raise ValidationError(f"limit must be 1..{MAX_PAGE} and offset >= 0")
    return repo.list_users(app.db, roles.parse(role) if role is not None else None, limit=limit, offset=offset)


def role_counts(app: App) -> dict[Role, int]:
    return repo.count_by_role(app.db)


def rename(app: App, user_id: str, name: str, *, by: User) -> User:
    """Change a display name. Users rename themselves; admins rename anyone."""
    if by.id != user_id and not roles.is_admin(by):
        raise Forbidden("you may rename only yourself")
    name = clean_name(name)
    with app.db.tx():
        user = get_user(app, user_id)
        repo.update_name(app.db, user_id, name)
    return User(user.id, user.email, name, user.role, user.created_at)


def change_role(app: App, user_id: str, role: Role | str, *, by: User) -> User:
    """Admin only. Demoting the last admin is refused (Conflict) so the system keeps one.
    Demotion does not revoke tokens: the same token simply carries fewer rights."""
    roles.require_admin(by)
    role = roles.parse(role)
    with app.db.tx():
        user = get_user(app, user_id)
        if user.role == role:
            return user
        if user.role == Role.ADMIN and repo.count_by_role(app.db)[Role.ADMIN] <= 1:
            raise Conflict("cannot demote the last admin")
        repo.update_role(app.db, user_id, role)
    return User(user.id, user.email, user.name, role, user.created_at)


def ensure_admin(app: App) -> User:
    """Make sure the admin from config auth.admin_email exists and owns the token
    config auth.admin_token. Called once by create_app. Idempotent.
    Bootstrap: inserts directly, emits no user.created."""
    email, token = str(app.config.get("auth.admin_email")).lower(), str(app.config.get("auth.admin_token"))
    with app.db.tx():
        admin = repo.get_by_email(app.db, email)
        if admin is None:
            admin = repo.insert(app.db, User(ids.new_id(app.db, "user"), email, "Admin", Role.ADMIN, clock.now()))
        if not repo.token_exists(app.db, token):
            repo.insert_token(app.db, token, admin.id, clock.now())
    return admin
