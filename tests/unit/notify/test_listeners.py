"""Core mail handlers: one mail per booking step and per refund, to the booking's user."""

from __future__ import annotations

from datetime import datetime

import pytest

from roombook.bookings import lifecycle
from roombook.core.models import Booking, BookingStatus as S
from roombook.core.models import Mail, Role, Room, User
from roombook.core.registry import App
from roombook.notify import outbox
from roombook.rooms import catalog
from roombook.users import accounts


def at(h: int, day: int = 2) -> datetime:
    return datetime(2026, 3, day, h)


@pytest.fixture
def student(app: App) -> User:
    return accounts.create_user(app, email="dana@campus.example", name="Dana")[0]


@pytest.fixture
def staff(app: App) -> User:
    return accounts.create_user(app, email="sam@campus.example", name="Sam", role=Role.STAFF, by=accounts.ensure_admin(app))[0]


def mails(app: App, booking: Booking) -> list[Mail]:
    return outbox.list_mail(app, booking_id=booking.id)


def held(app: App, user: User) -> Booking:
    return lifecycle.create(app, user=user, room_id="A101", start=at(9), end=at(10))


def pending(app: App, user: User) -> Booking:
    catalog.add_room(app, Room("BIG1", "Big Hall", "B", 30, True, 15))
    return lifecycle.create(app, user=user, room_id="BIG1", start=at(9), end=at(10))


def test_created_held_mail_has_deadline_and_price(app: App, student: User) -> None:
    b = held(app, student)
    (m,) = mails(app, b)
    assert (m.to, m.template) == ("dana@campus.example", "booking_created")
    assert f"Booking {b.id} received" == m.subject
    assert "Dana" in m.body and "02/03/2026 09:00-10:00" in m.body
    assert "10.00 ILS" in m.body and "02/03/2026 07:15" in m.body


def test_created_pending_mail_mentions_approval_not_deadline(app: App, student: User) -> None:
    b = pending(app, student)
    assert b.status == S.PENDING
    (m,) = mails(app, b)
    assert "Staff must approve it within 24 hours" in m.body and "Big Hall" in m.body


def test_approval_sends_held_mail_once(app: App, student: User, staff: User) -> None:
    b = pending(app, student)
    lifecycle.transition(app, b.id, S.HELD, by=staff)
    assert [m.template for m in mails(app, b)] == ["booking_created", "booking_held"]
    assert "Pay " in mails(app, b)[1].body and "02/03/2026 07:15" in mails(app, b)[1].body


def test_confirmed_mail(app: App, student: User) -> None:
    b = held(app, student)
    lifecycle.transition(app, b.id, S.CONFIRMED, by=None)
    last = mails(app, b)[-1]
    assert (last.template, last.to) == ("booking_confirmed", "dana@campus.example")
    assert "confirmed" in last.subject


def test_cancel_unpaid_has_no_refund_line(app: App, student: User) -> None:
    b = held(app, student)
    lifecycle.transition(app, b.id, S.CANCELLED, by=student, reason="plans changed")
    last = mails(app, b)[-1]
    assert last.template == "booking_cancelled"
    assert "Reason: plans changed" in last.body and "refund" not in last.body


def test_cancel_confirmed_mentions_refund(app: App, student: User) -> None:
    b = held(app, student)
    lifecycle.transition(app, b.id, S.CONFIRMED, by=None)
    lifecycle.transition(app, b.id, S.CANCELLED, by=student)
    last = mails(app, b)[-1]
    assert "full refund" in last.body and "Reason" not in last.body


def test_cancel_with_price_zero_has_no_refund_line(app: App, student: User) -> None:
    b = held(app, student)
    app.events.emit("booking.cancelled", {
        "booking_id": b.id, "room_id": b.room_id, "user_id": student.id, "start": "", "end": "", "status": "cancelled",
        "from_status": "confirmed", "price": 0, "by_user_id": None, "reason": "", "source": "web",
    })
    assert "refund" not in mails(app, b)[-1].body


def test_expired_and_no_show_mails(app: App, student: User) -> None:
    b1 = held(app, student)
    lifecycle.transition(app, b1.id, S.EXPIRED, by=None)
    assert mails(app, b1)[-1].template == "booking_expired"
    b2 = lifecycle.create(app, user=student, room_id="A101", start=at(12), end=at(13))
    lifecycle.transition(app, b2.id, S.CONFIRMED, by=None)
    lifecycle.transition(app, b2.id, S.NO_SHOW, by=None)
    assert mails(app, b2)[-1].template == "booking_no_show"
    assert "not refunded" in mails(app, b2)[-1].body


def test_completed_and_checked_in_send_nothing(app: App, student: User) -> None:
    b = held(app, student)
    lifecycle.transition(app, b.id, S.CONFIRMED, by=None)
    before = len(mails(app, b))
    app.events.emit("booking.checked_in", {"booking_id": b.id})
    assert len(mails(app, b)) == before


def test_refunded_mail_carries_amount(app: App, student: User) -> None:
    b = held(app, student)
    app.events.emit("payment.refunded", {
        "booking_id": b.id, "payment_id": "pay_1", "kind": "refund", "amount": 1250, "key": f"refund-{b.id}", "reason": "",
    })
    last = mails(app, b)[-1]
    assert (last.template, last.to) == ("payment_refunded", "dana@campus.example")
    assert "12.50 ILS" in last.body


def test_handler_failure_undoes_the_caller(app: App, student: User) -> None:
    b = held(app, student)
    with pytest.raises(Exception):  # noqa: B017, PT011  (NotFound from the unknown booking)
        app.events.emit("booking.expired", {"booking_id": "bk_nope"})
    assert lifecycle.get_booking(app, b.id).status == S.HELD


def test_report_lists_notify_handlers_at_order_50(app: App) -> None:
    ev = app.report()["events"]
    for name in ("booking.created", "booking.held", "booking.confirmed", "booking.cancelled",
                 "booking.expired", "booking.no_show", "payment.refunded"):
        assert any(h.startswith("50 notify:") for h in ev[name]), name
    assert not any("notify" in h for h in ev["booking.completed"])
