"""Mail templates: name -> (subject, body) with str.format fields."""

from __future__ import annotations

TEMPLATE_NAMES = (
    "booking_created", "booking_held", "booking_confirmed", "booking_cancelled",
    "booking_expired", "booking_no_show", "payment_refunded", "staff_digest",
)

# Common booking fields: name, booking_id, room, when ("DD/MM/YYYY HH:MM-HH:MM"), price.
_FOOTER = "\n\nRoombook, campus room booking"

_TEMPLATES: dict[str, tuple[str, str]] = {
    "booking_created": (
        "Booking {booking_id} received",
        "Hi {user_name},\n\nWe received your booking {booking_id} for {room} on {when} (price {price}).\n"
        "{next_step}" + _FOOTER,
    ),
    "booking_held": (
        "Booking {booking_id} approved",
        "Hi {user_name},\n\nStaff approved booking {booking_id} for {room} on {when}.\n"
        "Pay {price} before {deadline} or the booking expires." + _FOOTER,
    ),
    "booking_confirmed": (
        "Booking {booking_id} confirmed",
        "Hi {user_name},\n\nBooking {booking_id} for {room} on {when} is confirmed ({price} paid).\n"
        "Check in at the room when you arrive." + _FOOTER,
    ),
    "booking_cancelled": (
        "Booking {booking_id} cancelled",
        "Hi {user_name},\n\nBooking {booking_id} for {room} on {when} was cancelled.\n"
        "{reason_line}{refund_line}" + _FOOTER,
    ),
    "booking_expired": (
        "Booking {booking_id} expired",
        "Hi {user_name},\n\nBooking {booking_id} for {room} on {when} expired, it was not "
        "approved or paid in time. The slot is free again." + _FOOTER,
    ),
    "booking_no_show": (
        "Booking {booking_id} marked no-show",
        "Hi {user_name},\n\nNobody checked in for booking {booking_id} ({room}, {when}), "
        "so it was marked as a no-show. Paid amounts are not refunded." + _FOOTER,
    ),
    "payment_refunded": (
        "Refund for booking {booking_id}",
        "Hi {user_name},\n\nWe refunded {amount} for booking {booking_id} ({room}, {when})." + _FOOTER,
    ),
    "staff_digest": (
        "Daily report {day}",
        "Bookings on {day}: {total}\n{by_status}\nRevenue: {revenue}\nNo-shows: {no_shows}" + _FOOTER,
    ),
}


def render(name: str, **fields: object) -> tuple[str, str]:
    """(subject, body). KeyError for an unknown template (or a field the template needs)."""
    if name not in _TEMPLATES:
        raise KeyError(f"unknown mail template {name!r}")
    subject, body = _TEMPLATES[name]
    return subject.format(**fields), body.format(**fields)
