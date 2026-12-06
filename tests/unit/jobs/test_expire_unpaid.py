from __future__ import annotations

import pytest

from roombook.bookings import lifecycle
from roombook.core.models import BookingStatus as S, Room
from roombook.jobs import expire_unpaid


def test_held_booking_expires_after_pay_window(app, make_booking, status_of):
    b = make_booking("09:00", "10:00")
    app.clock.advance(minutes=14)
    assert expire_unpaid.run(app) == 0
    assert status_of(b.id) == S.HELD
    app.clock.advance(minutes=1)  # expires_at is inclusive
    assert expire_unpaid.run(app) == 1
    assert status_of(b.id) == S.EXPIRED


def test_expiry_is_recorded_in_history_with_system_actor(app, make_booking):
    b = make_booking("09:00", "10:00")
    app.clock.advance(minutes=15)
    expire_unpaid.run(app)
    row = app.db.query_one("SELECT * FROM booking_history WHERE booking_id = ? ORDER BY id DESC", (b.id,))
    assert (row["to_status"], row["by_user_id"], row["reason"]) == ("expired", None, "payment window passed")


def test_expired_slot_can_be_booked_again(app, make_booking, student):
    b = make_booking("09:00", "10:00")
    app.clock.advance(minutes=15)
    expire_unpaid.run(app)
    again = lifecycle.create(app, user=student, room_id=b.room_id, start=b.start, end=b.end)
    assert again.status == S.HELD


def test_confirmed_and_not_yet_due_are_left_alone(app, make_booking, status_of):
    paid = make_booking("09:00", "10:00", status=S.CONFIRMED)
    waiting = make_booking("11:00", "12:00")
    app.clock.advance(minutes=10)
    assert expire_unpaid.run(app) == 0
    assert (status_of(paid.id), status_of(waiting.id)) == (S.CONFIRMED, S.HELD)


def test_pending_uses_approval_window(app, student, status_of, dt):
    # a 10-seat room needs approval for students: pending, 24h deadline
    from roombook.rooms import catalog  # noqa: PLC0415

    room = catalog.add_room(app, Room("BIG1", "Big", "B", 12, False, 15))
    b = lifecycle.create(app, user=student, room_id=room.id, start=dt("09:00"), end=dt("10:00"))
    assert b.status == S.PENDING
    app.clock.advance(hours=23)
    assert expire_unpaid.run(app) == 0
    app.clock.advance(hours=1)
    assert expire_unpaid.run(app) == 1
    assert status_of(b.id) == S.EXPIRED
    reason = app.db.query_one("SELECT reason FROM booking_history WHERE booking_id = ? ORDER BY id DESC", (b.id,))["reason"]
    assert reason == "approval window passed"


def test_run_twice_is_idempotent(app, make_booking):
    make_booking("09:00", "10:00")
    app.clock.advance(minutes=30)
    assert expire_unpaid.run(app) == 1
    assert expire_unpaid.run(app) == 0


def test_one_failing_handler_does_not_block_other_bookings(app, make_booking, status_of):
    first = make_booking("09:00", "10:00")
    app.clock.advance(minutes=1)
    second = make_booking("11:00", "12:00")  # a later deadline
    app.clock.advance(minutes=30)

    def boom(event):
        if event.payload["booking_id"] == first.id:
            from roombook.core.errors import ValidationError

            raise ValidationError("handler says no")

    app.events.on("booking.expired", boom, order=95)
    assert expire_unpaid.run(app) == 1
    assert status_of(first.id) == S.HELD  # rolled back, retried next run
    assert status_of(second.id) == S.EXPIRED


@pytest.mark.parametrize("n", [3])
def test_returns_count_of_many(app, make_booking, n):
    for i in range(n):
        make_booking(f"{9 + 2 * i:02d}:00", f"{10 + 2 * i:02d}:00")
    app.clock.advance(hours=1)
    assert expire_unpaid.run(app) == n
