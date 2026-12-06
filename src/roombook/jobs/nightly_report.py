"""notify.digest.send_digest(app, <clock date> - 1 day). The job is polled at least hourly
(jobs/__init__.py) and is due at the first tick too; send_digest itself skips a day already
sent and a day with no bookings, so the job keeps no state of its own."""

from __future__ import annotations

from datetime import date, timedelta

from roombook.core import clock
from roombook.core.registry import App


def report_day() -> date:
    """The day the next digest covers: yesterday on the app clock (the last whole day)."""
    return clock.now().date() - timedelta(days=1)


def run(app: App) -> None:
    from roombook.notify import digest

    digest.send_digest(app, report_day())
