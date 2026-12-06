"""Mail: templates, mailer (writes the outbox in the caller's tx), outbox, daily digest."""

from __future__ import annotations

from functools import partial

from roombook.core.registry import App

# Core mail runs after the domains that change state (they use 10-40) and before plugins (100).
ORDER = 50


def register(app: App) -> None:
    """Subscribe (order=50) to booking.created/held/confirmed/cancelled/expired/no_show/edited
    and payment.refunded; each writes one mail to the booking's user."""
    from roombook.notify import listeners as ls

    handlers = {
        "booking.created": ls.on_created,
        "booking.held": ls.on_held,
        "booking.confirmed": ls.on_simple("booking_confirmed"),
        "booking.cancelled": ls.on_cancelled,
        "booking.expired": ls.on_simple("booking_expired"),
        "booking.no_show": ls.on_simple("booking_no_show"),
        "booking.edited": ls.on_edited,
        "payment.refunded": ls.on_refunded,
    }
    for name, fn in handlers.items():
        app.events.on(name, partial(fn, app), order=ORDER)
