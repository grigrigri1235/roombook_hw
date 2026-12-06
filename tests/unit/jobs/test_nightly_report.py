from __future__ import annotations

from datetime import date

from roombook.core.models import BookingStatus as S
from roombook.jobs import nightly_report


def test_report_day_is_yesterday(app):
    app.clock.set("2026-03-02T23:59:00")
    assert nightly_report.report_day() == date(2026, 3, 1)


def test_digest_is_mailed_for_yesterday(app, make_booking, outbox):
    make_booking("09:00", "10:00", status=S.CONFIRMED)
    app.clock.set("2026-03-03T00:05:00")
    nightly_report.run(app)
    mails = outbox(template="staff_digest")
    assert len(mails) == 1
    assert mails[0].subject == "Daily report 02/03/2026"


def test_second_run_same_day_sends_nothing_more(app, make_booking, outbox):
    make_booking("09:00", "10:00", status=S.CONFIRMED)
    app.clock.set("2026-03-03T00:05:00")
    nightly_report.run(app)
    nightly_report.run(app)
    assert len(outbox(template="staff_digest")) == 1


def test_quiet_day_sends_nothing(app, outbox):
    nightly_report.run(app)
    assert outbox(template="staff_digest") == []


def test_digest_counts_no_shows_marked_before_it(app, make_booking, outbox):
    from roombook.jobs import no_show

    b = make_booking("09:00", "10:00", status=S.CONFIRMED)
    app.clock.set("2026-03-03T00:05:00")
    no_show.run(app)
    nightly_report.run(app)
    assert b.id in outbox(template="staff_digest")[0].body


def test_digest_goes_out_after_midnight_not_at_server_start_time(app, make_booking, outbox):
    """Audit W3b #5: with a 1440-minute period the digest left at the first tick's time of day."""
    make_booking("09:00", "10:00", status=S.CONFIRMED)  # on 2026-03-02
    app.clock.set("2026-03-02T23:50:00")  # server started late in the evening
    app.tick()
    app.clock.set("2026-03-03T00:55:00")
    app.tick()
    subjects = [m.subject for m in outbox(template="staff_digest")]
    assert subjects == ["Daily report 02/03/2026"]
