"""users.roles: ranking, parsing and the self-or-staff rule."""

from __future__ import annotations

from datetime import datetime

import pytest

from roombook.core.errors import AuthRequired, Forbidden, ValidationError
from roombook.core.models import Role, User
from roombook.users import roles

T0 = datetime(2026, 1, 1)
STUDENT = User("u_1", "s@x", "S", Role.STUDENT, T0)
STAFF = User("u_2", "t@x", "T", Role.STAFF, T0)
ADMIN = User("u_3", "a@x", "A", Role.ADMIN, T0)


@pytest.mark.parametrize("raw", ["staff", " STAFF ", Role.STAFF])
def test_parse_accepts_any_case(raw: object) -> None:
    assert roles.parse(raw) == Role.STAFF


@pytest.mark.parametrize("raw", ["king", "", None, 3])
def test_parse_rejects_unknown(raw: object) -> None:
    with pytest.raises(ValidationError):
        roles.parse(raw)


def test_rank_orders_roles() -> None:
    assert roles.rank(Role.STUDENT) < roles.rank(Role.STAFF) < roles.rank(Role.ADMIN)
    assert roles.at_least(ADMIN, Role.STAFF) and not roles.at_least(STUDENT, Role.STAFF)
    assert not roles.at_least(None, Role.STUDENT)


def test_staff_and_admin_predicates() -> None:
    assert [roles.is_staff(u) for u in (None, STUDENT, STAFF, ADMIN)] == [False, False, True, True]
    assert [roles.is_admin(u) for u in (None, STUDENT, STAFF, ADMIN)] == [False, False, False, True]


def test_require_staff_and_admin() -> None:
    assert roles.require_staff(STAFF) == STAFF
    assert roles.require_admin(ADMIN) == ADMIN
    with pytest.raises(Forbidden):
        roles.require_admin(STAFF)
    with pytest.raises(Forbidden):
        roles.require_staff(STUDENT)
    with pytest.raises(AuthRequired):
        roles.require_staff(None)


def test_can_grant() -> None:
    assert roles.can_grant(None, Role.STUDENT)
    assert not roles.can_grant(None, Role.STAFF)
    assert not roles.can_grant(STAFF, Role.ADMIN)
    assert roles.can_grant(ADMIN, Role.ADMIN)


def test_self_or_staff() -> None:
    assert roles.can_see_user(STUDENT, STUDENT.id)
    assert not roles.can_see_user(STUDENT, STAFF.id)
    assert roles.can_see_user(STAFF, STUDENT.id)
    assert roles.require_self_or_staff(ADMIN, "u_any") == ADMIN
    with pytest.raises(Forbidden):
        roles.require_self_or_staff(STUDENT, STAFF.id)
    with pytest.raises(AuthRequired):
        roles.require_self_or_staff(None, STUDENT.id)
