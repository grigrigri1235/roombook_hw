"""HTTP layer of the waitlist: parse the request, call one function of logic.py, shape the JSON answer."""

from __future__ import annotations

from typing import Any

from roombook.bookings import dates, lifecycle
from roombook.core.errors import ValidationError
from roombook.core.models import User
from roombook.core.registry import Request, Response
from roombook.plugins.waitlist import logic
from roombook.web import params
from roombook.web import serializers as ser


def user_of(req: Request) -> User:
    """The caller; every waitlist route needs a token, so the user is always there."""
    assert req.user is not None
    return req.user


def entry_json(e: dict[str, Any]) -> dict[str, Any]:
    deadline = e["hold_expires_at"]
    return {
        "id": e["id"], "user_id": e["user_id"], "room_id": e["room_id"], "date": dates.format_api_date(e["start"].date()),
        "start": dates.format_api_time(e["start"]), "end": dates.format_api_time(e["end"]), "status": e["status"],
        "position": e["position"], "hold_id": e["hold_id"],
        "hold_expires_at": dates.format_api_datetime(deadline) if deadline else None,
    }


def join(req: Request) -> Response:
    body = params.body_fields(req, "room_id", "date", "start", "end")
    start, end = dates.parse_api_range(body["date"], body["start"], body["end"])
    entry = logic.join(req.app, user_of(req), body["room_id"], start, end)  # insert your function here
    return Response(201, entry_json(entry))


def list_line(req: Request) -> Response:
    room = params.query_required(req, "room")
    day = params.query_date(req, "date")
    if day is None:
        raise ValidationError("query 'date' is required")
    found = logic.line(req.app, user_of(req), room, day)  # insert your function here
    return Response(200, [entry_json(e) for e in found])


def leave(req: Request) -> Response:
    entry = logic.leave(req.app, user_of(req), req.params["id"])  # insert your function here
    return Response(200, entry_json(entry))


def confirm(req: Request) -> Response:
    booking = logic.confirm(req.app, user_of(req), req.params["id"])  # insert your function here
    return Response(200, ser.booking_json(booking, lifecycle.get_price_lines(req.app, booking.id)))
