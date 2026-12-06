"""users.accounts beyond create: lookup, listing, rename, role changes."""

from __future__ import annotations

import pytest

from roombook.core.errors import AuthRequired, Conflict, Forbidden, NotFound, ValidationError
from roombook.core.models import Role
from roombook.core.registry import App
from roombook.users import accounts


def test_name_is_cleaned_and_bounded(app: App) -> None:
    user, _ = accounts.create_user(app, email="n@campus.example", name="  Dana   Levi ")
    assert user.name == "Dana Levi"
    with pytest.raises(ValidationError):
        accounts.create_user(app, email="x@campus.example", name="x" * (accounts.MAX_NAME + 1))
    with pytest.raises(ValidationError):
        accounts.create_user(app, email="a b@campus.example", name="X")


def test_role_given_as_string(app: App) -> None:
    admin = accounts.ensure_admin(app)
    user, _ = accounts.create_user(app, email="s@campus.example", name="S", role="Staff", by=admin)  # type: ignore[arg-type]
    assert user.role == Role.STAFF


def test_failed_create_leaves_no_user_or_event(app: App) -> None:
    accounts.create_user(app, email="d@campus.example", name="D")
    before = len(app.events.log)
    with pytest.raises(Conflict):
        accounts.create_user(app, email="d@campus.example", name="D2")
    assert len(app.events.log) == before
    assert accounts.role_counts(app)[Role.STUDENT] == 1


def test_find_by_email(app: App) -> None:
    user, _ = accounts.create_user(app, email="f@campus.example", name="F")
    assert accounts.find_by_email(app, " F@Campus.Example") == user
    assert accounts.find_by_email(app, "ghost@campus.example") is None
    assert accounts.find_by_email(app, "not-an-email") is None


def test_view_user_self_or_staff(app: App) -> None:
    a, _ = accounts.create_user(app, email="a@campus.example", name="A")
    b, _ = accounts.create_user(app, email="b@campus.example", name="B")
    admin = accounts.ensure_admin(app)
    assert accounts.view_user(app, a.id, by=a) == a
    assert accounts.view_user(app, a.id, by=admin) == a
    with pytest.raises(Forbidden):
        accounts.view_user(app, a.id, by=b)
    with pytest.raises(AuthRequired):
        accounts.view_user(app, a.id, by=None)
    with pytest.raises(NotFound):
        accounts.view_user(app, "u_999999", by=admin)


def test_list_users_staff_only_paged_and_filtered(app: App) -> None:
    admin = accounts.ensure_admin(app)
    students = [accounts.create_user(app, email=f"s{i}@campus.example", name=f"S{i}")[0] for i in range(3)]
    staff, _ = accounts.create_user(app, email="t@campus.example", name="T", role=Role.STAFF, by=admin)
    assert accounts.list_users(app, by=staff) == [admin, *students, staff]
    assert accounts.list_users(app, by=admin, role="student") == students
    assert accounts.list_users(app, by=admin, limit=2, offset=1) == students[:2]
    with pytest.raises(Forbidden):
        accounts.list_users(app, by=students[0])
    with pytest.raises(ValidationError):
        accounts.list_users(app, by=admin, limit=0)
    with pytest.raises(ValidationError):
        accounts.list_users(app, by=admin, offset=-1)


def test_role_counts(app: App) -> None:
    admin = accounts.ensure_admin(app)
    accounts.create_user(app, email="s@campus.example", name="S")
    accounts.create_user(app, email="t@campus.example", name="T", role=Role.STAFF, by=admin)
    assert accounts.role_counts(app) == {Role.STUDENT: 1, Role.STAFF: 1, Role.ADMIN: 1}


def test_rename_self_or_admin(app: App) -> None:
    a, _ = accounts.create_user(app, email="a@campus.example", name="A")
    b, _ = accounts.create_user(app, email="b@campus.example", name="B")
    assert accounts.rename(app, a.id, " Alice ", by=a).name == "Alice"
    assert accounts.get_user(app, a.id).name == "Alice"
    with pytest.raises(Forbidden):
        accounts.rename(app, a.id, "Mallory", by=b)
    admin = accounts.ensure_admin(app)
    assert accounts.rename(app, b.id, "Bob", by=admin).name == "Bob"
    with pytest.raises(ValidationError):
        accounts.rename(app, a.id, "   ", by=a)
    with pytest.raises(NotFound):
        accounts.rename(app, "u_999999", "X", by=admin)


def test_change_role_admin_only(app: App) -> None:
    admin = accounts.ensure_admin(app)
    user, _ = accounts.create_user(app, email="p@campus.example", name="P")
    with pytest.raises(Forbidden):
        accounts.change_role(app, user.id, Role.STAFF, by=user)
    promoted = accounts.change_role(app, user.id, "staff", by=admin)
    assert promoted.role == Role.STAFF == accounts.get_user(app, user.id).role
    assert accounts.change_role(app, user.id, Role.STAFF, by=admin) == promoted
    with pytest.raises(ValidationError):
        accounts.change_role(app, user.id, "king", by=admin)


def test_last_admin_cannot_be_demoted(app: App) -> None:
    admin = accounts.ensure_admin(app)
    with pytest.raises(Conflict):
        accounts.change_role(app, admin.id, Role.STAFF, by=admin)
    second, _ = accounts.create_user(app, email="a2@campus.example", name="A2", role=Role.ADMIN, by=admin)
    accounts.change_role(app, admin.id, Role.STAFF, by=second)
    assert accounts.role_counts(app)[Role.ADMIN] == 1
    with pytest.raises(Conflict):
        accounts.change_role(app, second.id, Role.STUDENT, by=second)
