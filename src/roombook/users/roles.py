"""Role checks used by policy and web.

Roles are ordered: student < staff < admin. Staff and admins share the "staff" powers
(approve, closures, see everything); only admins manage other users' roles.
"""

from __future__ import annotations

from roombook.core.errors import AuthRequired, Forbidden, ValidationError
from roombook.core.models import Role, User

_RANK = {Role.STUDENT: 0, Role.STAFF: 1, Role.ADMIN: 2}


def parse(value: object) -> Role:
    """A Role from a string such as a JSON body field; ValidationError if unknown."""
    if isinstance(value, Role):
        return value
    if not isinstance(value, str) or value.strip().lower() not in set(Role):
        raise ValidationError(f"unknown role {value!r}")
    return Role(value.strip().lower())


def rank(role: Role) -> int:
    return _RANK[role]


def at_least(user: User | None, role: Role) -> bool:
    """True if the user's role is `role` or higher."""
    return user is not None and rank(user.role) >= rank(role)


def is_staff(user: User | None) -> bool:
    """Staff or admin."""
    return at_least(user, Role.STAFF)


def is_admin(user: User | None) -> bool:
    return at_least(user, Role.ADMIN)


def require(user: User | None, *roles: Role) -> User:
    """AuthRequired if no user, Forbidden if user.role not in roles."""
    if user is None:
        raise AuthRequired("login required")
    if user.role not in roles:
        raise Forbidden(f"needs role {' or '.join(str(r) for r in roles)}")
    return user


def require_staff(user: User | None) -> User:
    return require(user, Role.STAFF, Role.ADMIN)


def require_admin(user: User | None) -> User:
    return require(user, Role.ADMIN)


def can_grant(by: User | None, role: Role) -> bool:
    """May `by` create a user with `role` (or move someone to it)? Anyone may make a student
    (self sign-up); only an admin may hand out staff or admin."""
    return role == Role.STUDENT or is_admin(by)


def can_see_user(viewer: User | None, user_id: str) -> bool:
    """Users see themselves; staff and admins see everyone."""
    return viewer is not None and (viewer.id == user_id or is_staff(viewer))


def require_self_or_staff(viewer: User | None, user_id: str) -> User:
    """AuthRequired if no viewer, Forbidden unless the viewer is `user_id` or staff."""
    if viewer is None:
        raise AuthRequired("login required")
    if not can_see_user(viewer, user_id):
        raise Forbidden("not your account")
    return viewer
