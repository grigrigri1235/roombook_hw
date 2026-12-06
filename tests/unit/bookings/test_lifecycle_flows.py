"""lifecycle: approve/reject, check-in, edit/move, history, and the job sweeps."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest

from roombook.bookings import lifecycle, pricing
from roombook.core.errors import (
    Forbidden, InvalidTransition, NotFound, PolicyDenied, SlotTaken, ValidationError,
)
from roombook.core.models import Booking, Quote, Role, User
from roombook.core.models import BookingStatus as S
from roombook.core.registry import App

pytestmark = pytest.mark.usefixtures("flat_pricing")

Mk = Callable[..., User]
At = Callable[..., datetime]
Conf = Callable[..., Booking]


def mails(app: App, template: str) -> list[Any]:
    from roombook.notify.outbox import list_mail

    return list_mail(app, template=template)


# ---- approve / reject
def test_approve_pending(app: App, mk: Mk, at: At) -> None:
    owner, staff = mk(), mk(Role.STAFF)
    b = lifecycle.create(app, user=owner, room_id="B110", start=at(9), end=at(10))
    app.clock.advance(hours=2)
    held = lifecycle.approve(app, b.id, by=staff)
    assert held.status == S.HELD and held.expires_at == app.clock.now() + timedelta(minutes=15)
    assert [m.template for m in mails(app, "booking_held")] == ["booking_held"]
    with pytest.raises(InvalidTransition):
        lifecycle.approve(app, b.id, by=staff)  # no longer pending


def test_student_cannot_approve(app: App, mk: Mk, at: At) -> None:
    b = lifecycle.create(app, user=mk(), room_id="B110", start=at(9), end=at(10))
    with pytest.raises(PolicyDenied):
        lifecycle.approve(app, b.id, by=mk())


def test_reject_needs_reason_and_pending(app: App, mk: Mk, at: At) -> None:
    owner, staff = mk(), mk(Role.STAFF)
    b = lifecycle.create(app, user=owner, room_id="B110", start=at(9), end=at(10))
    with pytest.raises(ValidationError):
        lifecycle.reject(app, b.id, by=staff, reason="  ")
    with pytest.raises(PolicyDenied):
        lifecycle.reject(app, b.id, by=owner, reason="no")
    out = lifecycle.reject(app, b.id, by=staff, reason="exam room")
    assert out.status == S.CANCELLED
    assert lifecycle.history(app, b.id)[-1].reason == "rejected: exam room"
    assert "rejected: exam room" in mails(app, "booking_cancelled")[0].body
    held = lifecycle.create(app, user=owner, room_id="A101", start=at(11), end=at(12))
    with pytest.raises(InvalidTransition):
        lifecycle.reject(app, held.id, by=staff, reason="x")


# ---- check-in
def test_check_in_window_and_repeat(app: App, mk: Mk, at: At, confirmed: Conf) -> None:
    u = mk()
    b = confirmed(u, "A101", at(9), at(10))
    with pytest.raises(ValidationError, match="check-in is open"):
        lifecycle.check_in(app, b.id, by=u)  # 07:00, window opens 08:45
    app.clock.set(at(8, 45))
    done = lifecycle.check_in(app, b.id, by=u)
    assert done.checked_in_at == at(8, 45) and done.status == S.CONFIRMED and done.version == b.version
    n = len([e for e in app.events.log if e.name == "booking.checked_in"])
    app.clock.set(at(11))  # after the end: a repeat still answers, silently
    assert lifecycle.check_in(app, b.id, by=u) == done
    assert len([e for e in app.events.log if e.name == "booking.checked_in"]) == n == 1
    assert len(lifecycle.history(app, b.id)) == 2  # created, confirmed: no row for check-in


def test_check_in_errors(app: App, mk: Mk, at: At, confirmed: Conf) -> None:
    u, staff = mk(), mk(Role.STAFF)
    held = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    with pytest.raises(InvalidTransition):
        lifecycle.check_in(app, held.id, by=u)
    b = confirmed(u, "A101", at(11), at(12))
    app.clock.set(at(11))
    with pytest.raises(Forbidden):
        lifecycle.check_in(app, b.id, by=staff)
    with pytest.raises(NotFound):
        lifecycle.check_in(app, "bk_404", by=u)
    app.clock.set(at(12))  # end is exclusive
    with pytest.raises(ValidationError):
        lifecycle.check_in(app, b.id, by=u)


# ---- edit / move

def test_edit_held_moves_reprices_and_logs(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    out = lifecycle.edit_booking(app, b.id, by=u, start=at(10), end=at(12))
    assert (out.start, out.end, out.price, out.version, out.status) == (at(10), at(12), 2000, 1, S.HELD)
    assert out.expires_at == b.expires_at  # the deadline is not extended
    assert lifecycle.get_booking(app, b.id) == out
    assert [(ln.code, ln.amount) for ln in lifecycle.get_price_lines(app, b.id)] == [("base", 2000)]
    last = lifecycle.history(app, b.id)[-1]
    assert (last.from_status, last.to_status, last.by_user_id) == (S.HELD, S.HELD, u.id)
    assert "A101 02/03/2026 09:00-10:00 -> A101 02/03/2026 10:00-12:00" in last.reason
    (mail,) = mails(app, "booking_edited")
    assert mail.to == u.email and "Price: 10.00 ILS -> 20.00 ILS" in mail.body
    (ev,) = [e for e in app.events.log if e.name == "booking.edited"]
    assert (ev.payload["old_start"], ev.payload["start"], ev.payload["old_price"], ev.payload["price"]) == (
        at(9).isoformat(), at(10).isoformat(), 1000, 2000,
    )


def test_edit_room_and_staff_edit_uses_owner(app: App, mk: Mk, at: At) -> None:
    u, staff = mk(), mk(Role.STAFF)
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    out = lifecycle.edit_booking(app, b.id, by=staff, room_id="A102")
    assert out.room_id == "A102" and lifecycle.history(app, b.id)[-1].by_user_id == staff.id
    assert mails(app, "booking_edited")[0].to == u.email


def test_edit_rechecks_availability_but_not_against_itself(app: App, mk: Mk, at: At) -> None:
    u, other = mk(), mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    lifecycle.edit_booking(app, b.id, by=u, start=at(9), end=at(11))  # overlaps its old self: fine
    lifecycle.create(app, user=other, room_id="A101", start=at(12), end=at(13))
    with pytest.raises(SlotTaken):
        lifecycle.edit_booking(app, b.id, by=u, start=at(11), end=at(12, 30))  # 11:00 + buffer vs 12:00
    with pytest.raises(SlotTaken):
        lifecycle.edit_booking(app, b.id, by=u, end=at(12))  # touching: the cleaning buffer needs a gap
    with pytest.raises(ValidationError):
        lifecycle.edit_booking(app, b.id, by=u, start=at(9, 10))  # off the grid
    assert lifecycle.get_booking(app, b.id).end == at(11)


def test_edit_errors(app: App, mk: Mk, at: At, confirmed: Conf) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    with pytest.raises(ValidationError, match="nothing"):
        lifecycle.edit_booking(app, b.id, by=u)
    with pytest.raises(PolicyDenied):
        lifecycle.edit_booking(app, b.id, by=mk(), start=at(11), end=at(12))
    with pytest.raises(NotFound):
        lifecycle.edit_booking(app, b.id, by=u, room_id="Z999")
    with pytest.raises(PolicyDenied, match="length"):
        lifecycle.edit_booking(app, b.id, by=u, end=at(15))
    lifecycle.transition(app, b.id, S.CANCELLED, by=u)
    with pytest.raises(InvalidTransition):
        lifecycle.edit_booking(app, b.id, by=u, start=at(11), end=at(12))


def test_edit_started_booking_denied(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(8), end=at(9))
    app.clock.set(at(8, 15))
    with pytest.raises(PolicyDenied, match="already started"):
        lifecycle.edit_booking(app, b.id, by=u, end=at(10))


def test_edit_counts_quota_without_the_old_range(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(8), end=at(12))  # 240 min
    lifecycle.create(app, user=u, room_id="A102", start=at(8), end=at(12))  # 480 of 600
    lifecycle.edit_booking(app, b.id, by=u, start=at(10, 30), end=at(14, 30))  # same length: fine
    with pytest.raises(PolicyDenied, match="quota"):
        lifecycle.create(app, user=u, room_id="A101", start=at(15), end=at(18))  # 480 + 180 > 600


def test_edit_confirmed_same_price_only(app: App, mk: Mk, at: At, confirmed: Conf, monkeypatch: pytest.MonkeyPatch) -> None:
    u = mk()
    b = confirmed(u, "A101", at(9), at(10))
    moved = lifecycle.edit_booking(app, b.id, by=u, start=at(13), end=at(14))
    assert moved.status == S.CONFIRMED and moved.price == 1000 and moved.start == at(13)
    with pytest.raises(ValidationError, match="same price"):
        lifecycle.edit_booking(app, b.id, by=u, end=at(15))  # 2 hours: 2000 vs 1000 paid
    assert lifecycle.get_booking(app, b.id).end == at(14)


def test_edit_confirmed_inside_cutoff_denied_for_student(app: App, mk: Mk, at: At, confirmed: Conf) -> None:
    u = mk()
    b = confirmed(u, "A101", at(8), at(9))
    app.clock.advance(minutes=30)
    with pytest.raises(PolicyDenied, match="too late to edit"):
        lifecycle.edit_booking(app, b.id, by=u, start=at(13), end=at(14))


# ---- history
def test_history(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    app.clock.advance(minutes=5)
    lifecycle.transition(app, b.id, S.CANCELLED, by=u, reason="changed my mind")
    trail = lifecycle.history(app, b.id)
    assert [(h.from_status, h.to_status) for h in trail] == [(None, S.HELD), (S.HELD, S.CANCELLED)]
    assert trail[1].reason == "changed my mind" and trail[1].at == at(7, 5)
    with pytest.raises(NotFound):
        lifecycle.history(app, "bk_404")


# ---- deadlines (audit W3b #6)
def test_approve_after_the_approval_deadline_is_refused(app: App, mk: Mk, at: At) -> None:
    b = lifecycle.create(app, user=mk(), room_id="B110", start=at(9), end=at(10))
    app.clock.advance(hours=int(app.config.get("bookings.approval_within_hours")) + 1)
    with pytest.raises(InvalidTransition):
        lifecycle.approve(app, b.id, by=mk(Role.STAFF))
    assert lifecycle.get_booking(app, b.id).status == S.PENDING  # the sweep expires it


def test_edit_after_the_pay_deadline_is_refused(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    app.clock.advance(minutes=int(app.config.get("bookings.pay_within_minutes")) + 1)
    with pytest.raises(InvalidTransition):
        lifecycle.edit_booking(app, b.id, by=u, start=at(10), end=at(11))


def test_staff_and_admin_share_the_staff_rules(app: App, mk: Mk) -> None:
    """Audit W3b #14: policy asks users.roles, so staff and admin never differ here."""
    from roombook.bookings import policy
    from roombook.rooms import catalog

    big = catalog.get_room(app, "B110")
    for role, staffish in ((Role.STUDENT, False), (Role.STAFF, True), (Role.ADMIN, True)):
        u = mk(role)
        assert policy.is_staffish(u) is staffish
        assert policy.needs_approval(app, u, big) is (not staffish)
        assert (policy.cancel_cutoff(app, u) is None) is staffish


def test_edit_pending_into_free_room_becomes_held(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="B110", start=at(9), end=at(10))
    assert b.status == S.PENDING
    out = lifecycle.edit_booking(app, b.id, by=u, room_id="A101")
    assert out.status == S.HELD and out.expires_at == app.clock.now() + timedelta(minutes=15)
    assert [(h.from_status, h.to_status) for h in lifecycle.history(app, b.id)[-2:]] == [(S.PENDING, S.PENDING), (S.PENDING, S.HELD)]


def test_edit_held_into_approval_room_becomes_pending(app: App, mk: Mk, at: At) -> None:
    u = mk()
    b = lifecycle.create(app, user=u, room_id="A101", start=at(9), end=at(10))
    out = lifecycle.edit_booking(app, b.id, by=u, room_id="B110")
    assert out.status == S.PENDING and out.room_id == "B110"
    assert out.expires_at == app.clock.now() + timedelta(hours=int(app.config.get("bookings.approval_within_hours")))
    assert lifecycle.history(app, b.id)[-1].to_status == S.PENDING


def test_edit_confirmed_into_approval_room_denied(app: App, mk: Mk, at: At, confirmed: Conf) -> None:
    u = mk()
    b = confirmed(u, "A101", at(9), at(10))
    with pytest.raises(PolicyDenied, match="needs staff approval"):
        lifecycle.edit_booking(app, b.id, by=u, room_id="B110")
