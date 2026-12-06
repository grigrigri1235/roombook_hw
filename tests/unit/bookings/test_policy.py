"""bookings.policy: cancel cutoffs by role, staff-only actions, edit rules, hook chain."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest

from roombook.bookings import lifecycle, policy
from roombook.core.errors import PolicyDenied
from roombook.core.models import BookingStatus as S
from roombook.core.models import Booking, Role, User
from roombook.core.registry import App
from roombook.rooms import catalog

pytestmark = pytest.mark.usefixtures("flat_pricing")

Mk = Callable[..., User]
At = Callable[..., datetime]


def ctx(app: App, action: Any, user: User, b: Booking) -> policy.PolicyContext:
    return policy.PolicyContext(app, action, user, catalog.get_room(app, b.room_id), b.start, b.end, b)


def test_cancel_cutoff_per_role(app: App, mk: Mk) -> None:
    assert policy.cancel_cutoff(app, mk()) == timedelta(minutes=60)
    assert policy.cancel_cutoff(app, mk(Role.STAFF)) is None
    assert policy.cancel_cutoff(app, mk(Role.ADMIN)) is None


@pytest.mark.parametrize("app_config", [{"policy": {"staff_cancel_cutoff_minutes": 30}}])
def test_staff_cutoff_is_optional_and_only_for_own_bookings(app: App, mk: Mk, at: At, confirmed: Callable[..., Booking]) -> None:
    staff, student = mk(Role.STAFF), mk()
    assert policy.cancel_cutoff(app, staff) == timedelta(minutes=30)
    own = confirmed(staff, "A101", at(8), at(9))
    theirs = confirmed(student, "A101", at(10), at(11))
    app.clock.advance(minutes=40)  # 07:40: own booking starts in 20 min
    with pytest.raises(PolicyDenied, match="too late"):
        lifecycle.transition(app, own.id, S.CANCELLED, by=staff)
    assert lifecycle.transition(app, theirs.id, S.CANCELLED, by=staff).status == S.CANCELLED


def test_student_cutoff_edge_is_inclusive(app: App, mk: Mk, at: At, confirmed: Callable[..., Booking]) -> None:
    u = mk()
    b = confirmed(u, "A101", at(9), at(10))
    app.clock.advance(minutes=59)  # 07:59: 61 minutes before start
    assert lifecycle.transition(app, b.id, S.CANCELLED, by=u).status == S.CANCELLED
    b2 = confirmed(u, "A101", at(11), at(12))
    app.clock.set(at(10))  # exactly on the cutoff: still allowed
    assert lifecycle.transition(app, b2.id, S.CANCELLED, by=u).status == S.CANCELLED


def test_held_and_pending_cancel_any_time_for_owner(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(8), end=at(9))
    app.clock.set(at(8, 5))  # inside the cutoff and after the start
    assert lifecycle.transition(app, b.id, S.CANCELLED, by=u).status == S.CANCELLED


def test_stranger_cannot_cancel(app: App, mk: Mk, at: At) -> None:
    b = lifecycle.create(app, user=mk(), room_id="A101", start=at(9), end=at(10))
    with pytest.raises(PolicyDenied, match="owner or staff"):
        policy.check(app, ctx(app, "cancel", mk(), b))


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_only_staff_approve_or_reject(app: App, mk: Mk, at: At, action: str) -> None:
    b = lifecycle.create(app, user=mk(), room_id="B110", start=at(9), end=at(10))
    with pytest.raises(PolicyDenied, match=f"only staff may {action}"):
        policy.check(app, ctx(app, action, mk(), b))
    policy.check(app, ctx(app, action, mk(Role.STAFF), b))
    policy.check(app, ctx(app, action, mk(Role.ADMIN), b))


def test_edit_needs_owner_or_staff(app: App, mk: Mk, at: At) -> None:
    owner = mk()
    b = lifecycle.create(app, user=owner, room_id="A101", start=at(9), end=at(10))
    policy.check(app, ctx(app, "edit", owner, b))
    policy.check(app, ctx(app, "edit", mk(Role.STAFF), b))
    with pytest.raises(PolicyDenied, match="owner or staff may edit"):
        policy.check(app, ctx(app, "edit", mk(), b))


def test_edit_applies_create_limits_to_the_new_range(app: App, mk: Mk, at: At) -> None:
    owner = mk()
    b = lifecycle.create(app, user=owner, room_id="A101", start=at(9), end=at(10))
    long = policy.PolicyContext(app, "edit", owner, catalog.get_room(app, "A101"), at(9), at(15), b)
    with pytest.raises(PolicyDenied, match="length"):
        policy.check(app, long)
    past = policy.PolicyContext(app, "edit", owner, catalog.get_room(app, "A101"), at(6), at(7), b)
    with pytest.raises(PolicyDenied, match="past"):
        policy.check(app, past)


def test_student_cannot_edit_confirmed_inside_cutoff_but_staff_can(app: App, mk: Mk, at: At, confirmed: Callable[..., Booking]) -> None:
    owner = mk()
    b = confirmed(owner, "A101", at(8), at(9))
    app.clock.advance(minutes=30)
    with pytest.raises(PolicyDenied, match="too late to edit"):
        policy.check(app, ctx(app, "edit", owner, b))
    policy.check(app, ctx(app, "edit", mk(Role.STAFF), b))


def test_hooks_run_after_core_reasons_and_see_every_action(app: App, mk: Mk, at: At) -> None:
    seen: list[str] = []

    def spy(reasons: list[str], c: policy.PolicyContext) -> list[str]:
        seen.append(f"{c.action}:{len(reasons)}")
        return reasons

    app.hooks.add("policy.checks", spy, order=100)
    b = lifecycle.create(app, user=mk(), room_id="A101", start=at(9), end=at(10))
    lifecycle.transition(app, b.id, S.CANCELLED, by=None)
    policy.check(app, ctx(app, "edit", mk(Role.ADMIN), b))
    assert seen == ["create:0", "edit:0"]


def test_needs_approval(app: App, mk: Mk) -> None:
    big, small = catalog.get_room(app, "B110"), catalog.get_room(app, "A101")
    assert policy.needs_approval(app, mk(), big) and not policy.needs_approval(app, mk(), small)
    assert not policy.needs_approval(app, mk(Role.STAFF), big)
