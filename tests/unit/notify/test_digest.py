"""notify.digest.send_digest: per-day report, idempotent, ledger revenue (ledger faked)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from roombook.bookings import lifecycle
from roombook.core.models import BookingStatus as S
from roombook.core.models import User
from roombook.core.registry import App
from roombook.notify import digest, outbox
from roombook.payments.gateway import FakeGateway
from roombook.payments import idempotency, ledger
from roombook.users import accounts

DAY = date(2026, 3, 2)


@pytest.fixture
def student(app: App) -> User:
    return accounts.create_user(app, email="dana@campus.example", name="Dana")[0]


def book(app: App, user: User, h: int, status: S | None = None, day: int = 2) -> str:
    b = lifecycle.create(app, user=user, room_id="A101", start=datetime(2026, 3, day, h), end=datetime(2026, 3, day, h + 1))
    if status is not None:
        paid = status in (S.NO_SHOW, S.CONFIRMED)
        lifecycle.transition(app, b.id, S.CONFIRMED if paid else status, by=None)
        if paid:
            ledger.record_charge(app, booking_id=b.id, amount=b.price, payment_key=idempotency.charge_key(b.id))
    if status == S.NO_SHOW:
        lifecycle.transition(app, b.id, S.NO_SHOW, by=None)
    return b.id


def test_no_bookings_sends_nothing(app: App) -> None:
    assert digest.send_digest(app, DAY) is None
    assert outbox.list_mail(app, template="staff_digest") == []


def test_digest_counts_revenue_and_no_shows(app: App, student: User) -> None:
    book(app, student, 9, S.CONFIRMED)
    ns = book(app, student, 11, S.NO_SHOW)
    book(app, student, 13, S.CANCELLED)
    mail = digest.send_digest(app, DAY)
    assert mail is not None
    assert (mail.to, mail.template, mail.booking_id) == ("staff@campus.example", "staff_digest", None)
    assert mail.subject == "Daily report 02/03/2026"
    assert "Bookings on 02/03/2026: 3" in mail.body
    assert "confirmed: 1" in mail.body and "no_show: 1" in mail.body and "cancelled: 1" in mail.body
    assert "held" not in mail.body
    assert "Revenue: 20.00 ILS" in mail.body and f"No-shows: {ns}" in mail.body


def test_digest_is_idempotent_per_day(app: App, student: User) -> None:
    book(app, student, 9)
    first = digest.send_digest(app, DAY)
    book(app, student, 11)  # a later booking must not trigger a second mail
    again = digest.send_digest(app, DAY)
    assert again == first
    assert len(outbox.list_mail(app, template="staff_digest")) == 1


def test_other_day_gets_its_own_mail_and_only_its_bookings(app: App, student: User) -> None:
    book(app, student, 9)
    book(app, student, 9, day=3)
    d2, d3 = digest.send_digest(app, DAY), digest.send_digest(app, date(2026, 3, 3))
    assert d2 is not None and d3 is not None and d2.id != d3.id
    assert "Bookings on 02/03/2026: 1" in d2.body and d3.subject == "Daily report 03/03/2026"


def test_digest_goes_to_configured_staff_address(student: User, app: App) -> None:
    app.config.data["mail"]["staff_to"] = "ops@campus.example"  # type: ignore[attr-defined]
    book(app, student, 9)
    mail = digest.send_digest(app, DAY)
    assert mail is not None and mail.to == "ops@campus.example"


def test_no_revenue_no_shows_say_none(app: App, student: User) -> None:
    book(app, student, 9)
    mail = digest.send_digest(app, DAY)
    assert mail is not None and "Revenue: 0.00 ILS" in mail.body and "No-shows: none" in mail.body


def test_open_refund_counts_as_zero_revenue(app: App, gateway: FakeGateway, student: User) -> None:
    kept = book(app, student, 9, S.CONFIRMED)
    gone = book(app, student, 11, S.CONFIRMED)
    gateway.fail_next("decline", 5)  # the refund of `gone` stays open
    lifecycle.transition(app, gone, S.CANCELLED, by=student)
    assert [p.booking_id for p in idempotency.list_open(app, "refund")] == [gone]
    mail = digest.send_digest(app, DAY)
    assert mail is not None and "Revenue: 10.00 ILS" in mail.body
    assert ledger.check_invariant(app) == [] and kept
