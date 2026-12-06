"""Event handlers: each booking step and each refund writes one mail to the booking's user."""

from __future__ import annotations

from datetime import datetime

from roombook.bookings import lifecycle
from roombook.bookings.dates import format_api_date, format_api_datetime, format_api_range, format_api_time
from roombook.core import money
from roombook.core.events import Event
from roombook.core.models import Booking, BookingStatus
from roombook.core.registry import App
from roombook.notify import mailer
from roombook.rooms import catalog
from roombook.users import accounts


def _fields(app: App, b: Booking) -> dict[str, object]:
    """Template fields every booking mail shares."""
    user, room = accounts.get_user(app, b.user_id), catalog.get_room(app, b.room_id)
    currency = str(app.config.get("payments.currency"))
    return {
        "user_name": user.name, "room": room.name,
        "when": f"{format_api_date(b.start.date())} {format_api_time(b.start)}-{format_api_time(b.end)}",
        "price": money.fmt(b.price, currency), "to": user.email,
    }


def _deadline(b: Booking) -> str:
    return format_api_datetime(b.expires_at) if b.expires_at else "the deadline"


def _send(app: App, event: Event, template: str, **extra: object) -> None:
    b = lifecycle.get_booking(app, str(event.payload["booking_id"]))
    fields = _fields(app, b) | extra
    mailer.send(app, template=template, booking_id=b.id, **fields)  # type: ignore[arg-type]


def on_created(app: App, event: Event) -> None:
    b = lifecycle.get_booking(app, str(event.payload["booking_id"]))
    if b.status == BookingStatus.PENDING:
        hours = app.config.get("bookings.approval_within_hours")
        step = f"Staff must approve it within {hours} hours, then you can pay."
    else:
        step = f"Pay before {_deadline(b)} or the booking expires."
    _send(app, event, "booking_created", next_step=step)


def on_held(app: App, event: Event) -> None:
    b = lifecycle.get_booking(app, str(event.payload["booking_id"]))
    _send(app, event, "booking_held", deadline=_deadline(b))


def on_cancelled(app: App, event: Event) -> None:
    reason = str(event.payload.get("reason") or "")
    refund = event.payload.get("from_status") == str(BookingStatus.CONFIRMED) and int(event.payload["price"]) > 0
    _send(
        app, event, "booking_cancelled",
        reason_line=f"Reason: {reason}\n" if reason else "",
        refund_line="A full refund is on its way, you get a second mail when it is done." if refund else "",
    )


def on_simple(template: str):  # type: ignore[no-untyped-def]
    """Handler for steps whose mail needs no extra fields (confirmed, expired, no_show)."""

    def handle(app: App, event: Event) -> None:
        _send(app, event, template)

    return handle


def on_refunded(app: App, event: Event) -> None:
    if event.payload.get("kind") != "refund":
        return
    currency = str(app.config.get("payments.currency"))
    _send(app, event, "payment_refunded", amount=money.fmt(int(event.payload["amount"]), currency))


def on_edited(app: App, event: Event) -> None:
    """booking.edited: one mail to the owner, old and new range (and the price if it changed).
    Not in the closed template table (subject and body are given here); the outbox label follows its naming: "booking_edited"."""
    p = event.payload
    b = lifecycle.get_booking(app, str(p["booking_id"]))
    user, currency = accounts.get_user(app, b.user_id), str(app.config.get("payments.currency"))
    old_start, old_end = datetime.fromisoformat(str(p["old_start"])), datetime.fromisoformat(str(p["old_end"]))
    old = f"{p['old_room_id']} {format_api_range(old_start, old_end)}"
    new = f"{b.room_id} {format_api_range(b.start, b.end)}"
    old_price = int(p["old_price"])
    cost = "" if old_price == b.price else f"\nPrice: {money.fmt(old_price, currency)} -> {money.fmt(b.price, currency)}."
    mailer.send(
        app, to=user.email, template="booking_edited", booking_id=b.id,
        subject="Booking {booking_id} changed",
        body="Hi {user_name},\n\nBooking {booking_id} moved from {old} to {new}.{cost}\n\nRoombook, campus room booking",
        user_name=user.name, old=old, new=new, cost=cost,
    )
