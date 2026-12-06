"""users.accounts / tokens / roles on a bare App (no create_app: users sits below web)."""

from __future__ import annotations

import pytest

from roombook.core.errors import AuthRequired, Conflict, Forbidden, NotFound, ValidationError
from roombook.core.models import Role
from roombook.core.registry import App
from roombook.users import accounts, roles, tokens


def test_create_student_issues_working_token_and_emits(app: App) -> None:
    user, token = accounts.create_user(app, email=" Dana@Campus.example ", name="Dana")
    assert user.role == Role.STUDENT and user.email == "dana@campus.example"
    assert tokens.resolve(app, token) == user
    assert accounts.get_user(app, user.id) == user
    created = [e for e in app.events.log if e.name == "user.created"]
    assert created[-1].payload == {"user_id": user.id, "email": user.email, "role": "student"}


def test_duplicate_email_conflict_and_bad_input(app: App) -> None:
    accounts.create_user(app, email="a@campus.example", name="A")
    with pytest.raises(Conflict):
        accounts.create_user(app, email="A@campus.example", name="A2")
    with pytest.raises(ValidationError):
        accounts.create_user(app, email="no-at", name="X")
    with pytest.raises(ValidationError):
        accounts.create_user(app, email="r@campus.example", name="R", role="king")  # type: ignore[arg-type]


def test_only_admin_creates_staff(app: App) -> None:
    student, _ = accounts.create_user(app, email="s@campus.example", name="S")
    with pytest.raises(Forbidden):
        accounts.create_user(app, email="t@campus.example", name="T", role=Role.STAFF)
    with pytest.raises(Forbidden):
        accounts.create_user(app, email="t@campus.example", name="T", role=Role.STAFF, by=student)
    admin = accounts.ensure_admin(app)
    staff, _ = accounts.create_user(app, email="t@campus.example", name="T", role=Role.STAFF, by=admin)
    assert staff.role == Role.STAFF


def test_ensure_admin_is_idempotent_and_owns_config_token(app: App) -> None:
    a1, a2 = accounts.ensure_admin(app), accounts.ensure_admin(app)
    assert a1 == a2 and a1.role == Role.ADMIN
    assert tokens.resolve(app, str(app.config.get("auth.admin_token"))) == a1


def test_revoke_and_unknown(app: App) -> None:
    user, token = accounts.create_user(app, email="r@campus.example", name="R")
    tokens.revoke(app, token)
    assert tokens.resolve(app, token) is None
    assert tokens.resolve(app, "") is None
    with pytest.raises(NotFound):
        accounts.get_user(app, "u_999999")


def test_roles_require(app: App) -> None:
    user, _ = accounts.create_user(app, email="q@campus.example", name="Q")
    with pytest.raises(AuthRequired):
        roles.require(None, Role.STUDENT)
    with pytest.raises(Forbidden):
        roles.require(user, Role.STAFF, Role.ADMIN)
    assert roles.require(user, Role.STUDENT) == user
    assert not roles.is_staff(user) and roles.is_staff(accounts.ensure_admin(app))
