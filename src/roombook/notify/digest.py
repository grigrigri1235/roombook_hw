"""Daily staff digest: yesterday's bookings by status, revenue (ledger), no-shows."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from roombook.bookings import lifecycle
from roombook.bookings.dates import format_api_date
from roombook.core import money
from roombook.core.models import BookingStatus, Mail
from roombook.core.registry import App
from roombook.notify import mailer
from roombook.notify import outbox as outbox_api
from roombook.payments import idempotency, ledger


def send_digest(app: App, day: date) -> Mail | None:
    """One "staff_digest" mail to config mail.staff_to for `day` (bookings whose start is
    on `day`), subject "Daily report DD/MM/YYYY". Idempotent per day: if the outbox already
    has the staff_digest with that subject, return it and send nothing. A day with no
    bookings sends no mail and returns None.
    Revenue is the ledger balance (charges - refunds) of those bookings minus refunds still
    open, so a cancelled booking whose refund has not settled counts as 0 (domain_rules 3).
    Once per day: a later call for the same day returns the first mail and never counts
    bookings made after it, so the nightly job must call this after the day has ended."""
    to = str(app.config.get("mail.staff_to"))
    subject = f"Daily report {format_api_date(day)}"
    with app.db.tx():
        for mail in outbox_api.list_mail(app, to=to, template="staff_digest"):
            if mail.subject == subject:
                return mail
        midnight = datetime.combine(day, time.min)
        found = lifecycle.list_bookings(app, start=midnight, end=midnight + timedelta(days=1))
        bookings = [b for b in found if b.start.date() == day]
        if not bookings:
            return None
        counts = {s: sum(1 for b in bookings if b.status == s) for s in BookingStatus}
        by_status = "\n".join(f"  {s}: {n}" for s, n in counts.items() if n)
        open_refunds = {p.booking_id: p.amount for p in idempotency.list_open(app, "refund")}
        revenue = sum(ledger.balance(app, b.id) - open_refunds.get(b.id, 0) for b in bookings)
        no_shows = ", ".join(b.id for b in bookings if b.status == BookingStatus.NO_SHOW) or "none"
        return mailer.send(
            app, to=to, template="staff_digest", day=format_api_date(day), total=len(bookings),
            by_status=by_status, revenue=money.fmt(revenue, str(app.config.get("payments.currency"))),
            no_shows=no_shows,
        )
