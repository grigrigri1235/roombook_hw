from __future__ import annotations

from roombook.core.models import BookingStatus as S
from roombook.jobs import no_show


def _reasons(app, booking_id):
    rows = app.db.query("SELECT to_status, by_user_id, reason FROM booking_history WHERE booking_id = ? ORDER BY id", (booking_id,))
    return [(r["to_status"], r["by_user_id"], r["reason"]) for r in rows]


def test_unattended_booking_becomes_no_show_after_grace(app, make_booking, status_of):
    b = make_booking("09:00", "10:00", status=S.CONFIRMED)
    app.clock.set("2026-03-02T09:14:59")
    assert no_show.run(app) == 0
    app.clock.set("2026-03-02T09:15:00")  # start + 15 min grace, inclusive
    assert no_show.run(app) == 1
    assert status_of(b.id) == S.NO_SHOW
    assert _reasons(app, b.id)[-1] == ("no_show", None, "not checked in")


def test_checked_in_booking_is_left_until_it_ends_then_completed(app, make_booking, check_in, status_of):
    b = make_booking("09:00", "10:00", status=S.CONFIRMED)
    app.clock.set("2026-03-02T09:05:00")
    check_in(b.id)
    app.clock.set("2026-03-02T09:30:00")
    assert no_show.run(app) == 0
    assert status_of(b.id) == S.CONFIRMED
    app.clock.set("2026-03-02T09:59:59")
    assert no_show.run(app) == 0
    app.clock.set("2026-03-02T10:00:00")
    assert no_show.run(app) == 1
    assert status_of(b.id) == S.COMPLETED


def test_unattended_booking_noticed_only_after_it_ended_is_still_no_show(app, make_booking, status_of):
    b = make_booking("09:00", "10:00", status=S.CONFIRMED)
    app.clock.set("2026-03-02T18:00:00")
    no_show.run(app)
    assert status_of(b.id) == S.NO_SHOW


def test_future_and_unpaid_bookings_are_ignored(app, make_booking, status_of):
    future = make_booking("15:00", "16:00", status=S.CONFIRMED)
    unpaid = make_booking("09:00", "10:00")
    app.clock.set("2026-03-02T09:20:00")
    assert no_show.run(app) == 0
    assert (status_of(future.id), status_of(unpaid.id)) == (S.CONFIRMED, S.HELD)


def test_counts_both_kinds_and_is_idempotent(app, make_booking, check_in, status_of):
    absent = make_booking("09:00", "10:00", status=S.CONFIRMED)
    present = make_booking("11:00", "12:00", status=S.CONFIRMED)
    app.clock.set("2026-03-02T11:01:00")
    check_in(present.id)
    app.clock.set("2026-03-02T12:00:00")
    assert no_show.run(app) == 2
    assert no_show.run(app) == 0
    assert (status_of(absent.id), status_of(present.id)) == (S.NO_SHOW, S.COMPLETED)


def test_grace_comes_from_config(app, make_booking, status_of):
    app.config.data["bookings"]["no_show_grace_minutes"] = 30
    b = make_booking("09:00", "10:00", status=S.CONFIRMED)
    app.clock.set("2026-03-02T09:20:00")
    assert no_show.run(app) == 0
    app.clock.set("2026-03-02T09:30:00")
    assert no_show.run(app) == 1
    assert status_of(b.id) == S.NO_SHOW


def test_failing_handler_skips_only_that_booking(app, make_booking, status_of):
    first = make_booking("09:00", "10:00", status=S.CONFIRMED)
    second = make_booking("11:00", "12:00", status=S.CONFIRMED)

    def boom(event):
        if event.payload["booking_id"] == first.id:
            raise RuntimeError("mail down")

    app.events.on("booking.no_show", boom, order=95)
    app.clock.set("2026-03-02T13:00:00")
    assert no_show.run(app) == 1
    assert (status_of(first.id), status_of(second.id)) == (S.CONFIRMED, S.NO_SHOW)
