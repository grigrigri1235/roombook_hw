"""Old v1 routes, translated to the current domain calls:

GET  /api/v1/rooms/{room_id}/free?date=DD/MM/YYYY  (auth none)
     -> 200 {"room": "A101", "free_hours": [8, 9, 12]}
     h is listed iff [h:00, h+1:00) lies inside one rooms.availability.free_ranges range.
POST /api/v1/book {"room": "A101", "date": "02/03/2026", "start_hour": 9, "end_hour": 10}
     (auth user) -> lifecycle.create(source="legacy")
     -> 201 {"booking_id": "...", "status": "held", "price": 1000}
Hours are ints: 0 <= start_hour < end_hour <= 24, else 400 "invalid". Errors use the
normal body {"error": {code, message}} (domain_rules.md section 7) and the same Deprecation/Link
headers as successes (a 401 is answered by the router, without them).
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from roombook.bookings import dates, lifecycle
from roombook.core.errors import RoombookError, ValidationError
from roombook.core.registry import App, Request, Response
from roombook.legacy.hours import free_hours, hour_range
from roombook.rooms import availability
from roombook.web.errors import to_response

SOURCE = "legacy"
# Old clients get a hint that the v2 API exists; the shim itself never changes behaviour.
DEPRECATION_HEADERS = {"Deprecation": "true", "Link": '</rooms>; rel="successor-version"'}


def register(app: App) -> None:
    """Add the two v1 routes above."""
    app.routes.add("GET", "/api/v1/rooms/{room_id}/free", _deprecated(free_hours_route), auth="none")
    app.routes.add("POST", "/api/v1/book", _deprecated(book_route), auth="user")


def _reply(status: int, body: dict[str, Any]) -> Response:
    return Response(status, body, headers=dict(DEPRECATION_HEADERS))


def _deprecated(handler: Callable[[Request], Response]) -> Callable[[Request], Response]:
    """Errors raised by a v1 handler get the same hint headers as its successes
    (a missing or bad token is refused by the router before it gets here)."""

    @wraps(handler)
    def wrapper(req: Request) -> Response:
        try:
            return handler(req)
        except RoombookError as exc:
            err = to_response(exc)
            return _reply(err.status, err.body)

    return wrapper


def free_hours_route(req: Request) -> Response:
    raw = req.query.get("date")
    if not raw:
        raise ValidationError("query parameter 'date' is required (DD/MM/YYYY)")
    day = dates.parse_api_date(raw)
    room_id = req.params["room_id"]
    ranges = availability.free_ranges(req.app, room_id, day)
    return _reply(200, {"room": room_id, "free_hours": free_hours(ranges, day)})


def book_route(req: Request) -> Response:
    body = req.body or {}
    for name in ("room", "date"):
        if not isinstance(body.get(name), str) or not body[name]:
            raise ValidationError(f"field {name!r} is required (string)")
    day = dates.parse_api_date(body["date"])
    start, end = hour_range(day, body.get("start_hour"), body.get("end_hour"))
    assert req.user is not None
    booking = lifecycle.create(req.app, user=req.user, room_id=body["room"], start=start, end=end, source=SOURCE)
    return _reply(201, {"booking_id": booking.id, "status": str(booking.status), "price": booking.price})
