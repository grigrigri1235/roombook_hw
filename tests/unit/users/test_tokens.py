"""users.tokens: issue on behalf, rotate, revoke-all, listing by prefix."""

from __future__ import annotations

import pytest

from roombook.core.clock import FakeClock
from roombook.core.errors import Forbidden, NotFound
from roombook.core.models import Role
from roombook.core.registry import App
from roombook.users import accounts, tokens


def test_user_holds_several_tokens(app: App) -> None:
    user, t1 = accounts.create_user(app, email="m@campus.example", name="M")
    t2 = tokens.issue_for(app, user.id, by=user)
    assert t1 != t2
    assert tokens.resolve(app, t1) == tokens.resolve(app, t2) == user


def test_issue_for_other_needs_admin(app: App) -> None:
    a, _ = accounts.create_user(app, email="a@campus.example", name="A")
    b, _ = accounts.create_user(app, email="b@campus.example", name="B")
    with pytest.raises(Forbidden):
        tokens.issue_for(app, b.id, by=a)
    admin = accounts.ensure_admin(app)
    assert tokens.resolve(app, tokens.issue_for(app, b.id, by=admin)) == b
    with pytest.raises(NotFound):
        tokens.issue_for(app, "u_999999", by=admin)


def test_rotate_swaps_token(app: App) -> None:
    user, old = accounts.create_user(app, email="r@campus.example", name="R")
    new = tokens.rotate(app, old)
    assert tokens.resolve(app, old) is None
    assert tokens.resolve(app, new) == user
    with pytest.raises(NotFound):
        tokens.rotate(app, old)
    with pytest.raises(NotFound):
        tokens.rotate(app, "nope")


def test_revoke_all_keeps_current(app: App) -> None:
    user, t1 = accounts.create_user(app, email="k@campus.example", name="K")
    t2, t3 = tokens.issue(app, user.id), tokens.issue(app, user.id)
    assert tokens.revoke_all(app, user.id, keep=t2) == 2
    assert tokens.resolve(app, t2) == user
    assert tokens.resolve(app, t1) is None and tokens.resolve(app, t3) is None
    assert tokens.revoke_all(app, user.id) == 1
    assert tokens.resolve(app, t2) is None


def test_revoke_all_leaves_other_users(app: App) -> None:
    a, ta = accounts.create_user(app, email="a@campus.example", name="A")
    b, tb = accounts.create_user(app, email="b@campus.example", name="B")
    tokens.revoke_all(app, a.id)
    assert tokens.resolve(app, ta) is None and tokens.resolve(app, tb) == b


def test_revoke_as_owner_or_admin(app: App) -> None:
    a, ta = accounts.create_user(app, email="a@campus.example", name="A")
    b, tb = accounts.create_user(app, email="b@campus.example", name="B")
    with pytest.raises(Forbidden):
        tokens.revoke_as(app, ta, by=b)
    with pytest.raises(NotFound):
        tokens.revoke_as(app, "nope", by=a)
    tokens.revoke_as(app, ta, by=a)
    tokens.revoke_as(app, tb, by=accounts.ensure_admin(app))
    assert tokens.resolve(app, ta) is None and tokens.resolve(app, tb) is None


def test_list_tokens_shows_prefix_and_revocation(app: App, clock: FakeClock) -> None:
    user, t1 = accounts.create_user(app, email="l@campus.example", name="L")
    clock.advance(minutes=5)
    t2 = tokens.issue(app, user.id)
    tokens.revoke(app, t1)
    infos = tokens.list_tokens(app, user.id)
    assert [i.prefix for i in infos] == [t1[: tokens.PREFIX_LEN], t2[: tokens.PREFIX_LEN]]
    assert [i.live for i in infos] == [False, True]
    assert infos[0].created_at < infos[1].created_at
    assert infos[0].revoked_at is not None
    assert all(len(i.prefix) == tokens.PREFIX_LEN for i in infos)


def test_demoted_token_carries_new_role(app: App) -> None:
    admin = accounts.ensure_admin(app)
    staff, token = accounts.create_user(app, email="s@campus.example", name="S", role=Role.STAFF, by=admin)
    accounts.change_role(app, staff.id, Role.STUDENT, by=admin)
    resolved = tokens.resolve(app, token)
    assert resolved is not None and resolved.role == Role.STUDENT


def test_find_by_prefix(app: App) -> None:
    from roombook.core.errors import ValidationError

    user, t1 = accounts.create_user(app, email="p@campus.example", name="P")
    assert tokens.find_by_prefix(app, t1[: tokens.PREFIX_LEN]) == t1
    tokens.revoke(app, t1)
    assert tokens.find_by_prefix(app, t1[: tokens.PREFIX_LEN]) == t1  # revoked tokens are found too
    with pytest.raises(NotFound):
        tokens.find_by_prefix(app, "zzzzzz")
    with pytest.raises(ValidationError):
        tokens.find_by_prefix(app, t1[:3])
    # two tokens sharing a prefix are ambiguous
    from roombook.storage.repos import users as repo

    with app.db.tx():
        repo.insert_token(app.db, t1[: tokens.PREFIX_LEN] + "-other", user.id, app.clock.now())
    with pytest.raises(ValidationError):
        tokens.find_by_prefix(app, t1[: tokens.PREFIX_LEN])
