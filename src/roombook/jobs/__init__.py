"""Clock-driven jobs. Run by App.tick() (POST /admin/tick, or the server's ticker thread)."""

from __future__ import annotations

from roombook.core.errors import StartupError
from roombook.core.registry import App

NIGHTLY_POLL_MINUTES = 60


def _minutes(app: App, name: str) -> int:
    value = app.config.get(f"jobs.{name}")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise StartupError(f"config jobs.{name} must be a whole number of minutes >= 1, got {value!r}")
    return value


def register(app: App) -> None:
    """app.jobs.every() for expire_unpaid, no_show and nightly_report, with minutes from config
    jobs.* (retry_refunds is registered by payments). Order matters inside one tick: bookings
    expire first, then the no-show sweep, then the nightly digest sees the final statuses."""
    from roombook.jobs import expire_unpaid, nightly_report, no_show

    app.jobs.every("expire_unpaid", _minutes(app, "expire_unpaid"), expire_unpaid.run)
    app.jobs.every("no_show", _minutes(app, "no_show"), no_show.run)
    # Periods count from the first tick, so a 1440-minute job would fire at server-start time of
    # day, not after midnight. The digest is idempotent per day, so poll at least hourly:
    # it goes out on the first tick after midnight whatever time the server started.
    app.jobs.every("nightly_report", min(_minutes(app, "nightly_report"), NIGHTLY_POLL_MINUTES), nightly_report.run)
