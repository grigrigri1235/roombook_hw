"""Route handlers for web/api.py CORE_ROUTES. Thin: parse, call one domain function,
serialize. No business rules here (roles and quotas live in bookings.policy).
Input parsing and paging: web/params.py (public, plugins use it too).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from roombook.bookings import dates, lifecycle, pricing
from roombook.core import money
from roombook.core.config import PLUGINS_DIR
from roombook.core.errors import Forbidden, NotFound, ValidationError
from roombook.core.models import Booking, BookingStatus, Room
from roombook.core.registry import Request, Response
from roombook.notify import outbox as mail_outbox
from roombook.payments import ledger as pay_ledger
from roombook.payments import pay as pay_mod
from roombook.rooms import availability as rooms_availability
from roombook.rooms import catalog, closures
from roombook.rooms import search as room_search
from roombook.bookings import quotas
from roombook.users import accounts, roles, tokens
from roombook.web import serializers as ser
from roombook.web.params import (
    body_fields, limit_offset, opt_bool, opt_int, opt_str, page, query_bool, query_date, query_int, query_required,
)

STATIC_DIR = Path(__file__).parent / "static"
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".txt": "text/plain; charset=utf-8",
}
Result = Response | dict[str, Any] | list[Any]


def _booking(req: Request, b: Booking) -> dict[str, Any]:
    return ser.booking_json(b, lifecycle.get_price_lines(req.app, b.id))


def _user(req: Request) -> Any:
    assert req.user is not None, "router lets only authenticated users reach this handler"
    return req.user


def _user_or_none(req: Request) -> Any:
    """Price preview needs a user (staff discount); no token = priced as a student."""
    if req.user is not None:
        return req.user
    from roombook.core.models import Role, User

    return User("", "", "", Role.STUDENT, datetime.min)


def _range(body: dict[str, Any]) -> tuple[Any, Any]:
    return dates.parse_api_range(body["date"], body["start"], body["end"])


def health(req: Request) -> Result:
    return {"ok": True}


def create_user(req: Request) -> Result:
    body = body_fields(req, "email", "name")
    role = body.get("role", "student")
    user, token = accounts.create_user(req.app, email=body["email"], name=body["name"], role=role, by=req.user)
    return Response(201, {"user": ser.user_json(user), "token": token})


def me(req: Request) -> Result:
    return ser.user_json(_user(req))


# ---------------------------------------------------------------- rooms and closures
def list_rooms(req: Request) -> Result:
    """?seats (minimum) &building &whiteboard=true|false; date+start+end together = free rooms only;
    with &preview=true each room also has price/price_text for that range (pricing.preview)."""
    seats = query_int(req, "seats", 1)
    assert seats is not None
    given = [n for n in ("date", "start", "end") if req.query.get(n)]
    start = end = None
    if given:
        if len(given) != 3:
            raise ValidationError("date, start and end go together")
        start, end = dates.parse_api_range(req.query["date"], req.query["start"], req.query["end"])
    query = room_search.SearchQuery(
        seats=seats, building=req.query.get("building") or None, whiteboard=query_bool(req, "whiteboard"),
        start=start, end=end, user=req.user,
    )
    found = room_search.search(req.app, query)
    if query_bool(req, "preview"):
        if start is None or end is None:
            raise ValidationError("preview needs date, start and end")
        prices = pricing.preview(req.app, found, start, end, _user_or_none(req))
        return page(req, found, lambda r: {**ser.room_json(r), "price": prices[r.id].total, "price_text": money.fmt(prices[r.id].total)})
    return page(req, found, ser.room_json)


def get_room(req: Request) -> Result:
    return ser.room_json(catalog.get_room(req.app, req.params["room_id"]))


def availability(req: Request) -> Result:
    day = dates.parse_api_date(query_required(req, "date"))
    room_id = req.params["room_id"]
    free = rooms_availability.free_ranges(req.app, room_id, day)
    return {"room_id": room_id, "date": dates.format_api_date(day), "free": ser.free_json(free)}


def add_room(req: Request) -> Result:
    body = body_fields(req, "id", "name", "building")
    seats = opt_int(body, "seats")
    if seats is None:
        raise ValidationError("field 'seats' is required (integer)")
    cleaning = opt_int(body, "cleaning_minutes", int(req.app.config.get("rooms.default_cleaning_minutes")))
    assert cleaning is not None
    room = Room(body["id"], body["name"], body["building"], seats, opt_bool(body, "whiteboard"), cleaning)
    return Response(201, ser.room_json(catalog.add_room(req.app, room)))


def list_closures(req: Request) -> Result:
    """?date (one day) or ?from&to (both days included); exactly one form."""
    room_id = req.query.get("room_id") or None
    if req.query.get("date") and not (req.query.get("from") or req.query.get("to")):
        found = closures.closures_on(req.app, dates.parse_api_date(req.query["date"]), room_id)
    elif req.query.get("from") and req.query.get("to") and not req.query.get("date"):
        first, last = dates.parse_api_date(req.query["from"]), dates.parse_api_date(req.query["to"])
        if last < first:
            raise ValidationError("'to' must not be before 'from'")
        start = datetime(first.year, first.month, first.day)
        found = closures.closures_between(req.app, start, datetime(last.year, last.month, last.day) + timedelta(days=1), room_id)
    else:
        raise ValidationError("give ?date, or ?from and ?to")
    return page(req, found, ser.closure_json)


def add_closure(req: Request) -> Result:
    body = body_fields(req, "date", "start", "end", "reason")
    room_id = body.get("room_id")
    if room_id is not None and not isinstance(room_id, str):
        raise ValidationError("room_id must be a string or null")
    start, end = _range(body)
    c = closures.add_closure(req.app, room_id=room_id or None, start=start, end=end, reason=body["reason"], by=_user(req))
    return Response(201, ser.closure_json(c))


# ---------------------------------------------------------------- bookings
def quote(req: Request) -> Result:
    """Room (404) and formats (400) only: no availability or policy check."""
    body = body_fields(req, "room_id", "date", "start", "end")
    start, end = _range(body)
    room = catalog.get_room(req.app, body["room_id"])
    return ser.quote_json(pricing.quote(req.app, room, start, end, _user(req)))


def create_booking(req: Request) -> Result:
    body = body_fields(req, "room_id", "date", "start", "end")
    start, end = _range(body)
    b = lifecycle.create(req.app, user=_user(req), room_id=body["room_id"], start=start, end=end)
    return Response(201, _booking(req, b))


def list_bookings(req: Request) -> Result:
    """Students see only their own (user_id is ignored); staff may filter by user_id, room_id, status."""
    user = _user(req)
    user_id = req.query.get("user_id") or None if roles.is_staff(user) else user.id
    status = None
    if req.query.get("status"):
        try:
            status = {BookingStatus(req.query["status"])}
        except ValueError:
            raise ValidationError(f"unknown status {req.query['status']!r}") from None
    found = lifecycle.list_bookings(req.app, user_id=user_id, room_id=req.query.get("room_id") or None, status=status)
    return page(req, found, lambda b: _booking(req, b))


def _visible_booking(req: Request) -> Booking:
    """The booking of the path, or NotFound for an unknown id AND for someone else's booking
    (non-staff), so ids cannot be probed."""
    b = lifecycle.get_booking(req.app, req.params["booking_id"])
    if not roles.is_staff(req.user) and (req.user is None or b.user_id != req.user.id):
        raise NotFound(f"no booking {b.id}")
    return b


def get_booking(req: Request) -> Result:
    return _booking(req, _visible_booking(req))


def approve_booking(req: Request) -> Result:
    b = lifecycle.approve(req.app, req.params["booking_id"], by=_user(req))
    return _booking(req, b)


def pay_booking(req: Request) -> Result:
    """Only the owner pays (staff included: Forbidden). Safe to repeat: payments is idempotent."""
    user = _user(req)
    b = _visible_booking(req)
    if b.user_id != user.id:
        raise Forbidden("only the owner may pay")
    return _booking(req, pay_mod.pay(req.app, b.id, by=user))


def cancel_booking(req: Request) -> Result:
    reason = opt_str(req.body or {}, "reason")
    _visible_booking(req)
    b = lifecycle.transition(req.app, req.params["booking_id"], BookingStatus.CANCELLED, by=req.user, reason=reason)
    return _booking(req, b)


def checkin_booking(req: Request) -> Result:
    _visible_booking(req)
    return _booking(req, lifecycle.check_in(req.app, req.params["booking_id"], by=_user(req)))


# ---------------------------------------------------------------- staff and admin
def ledger(req: Request) -> Result:
    """?booking_id -> {entries, total, total_text}; total is for that booking, or for everything."""
    booking_id = req.query.get("booking_id") or None
    if booking_id is not None:
        lifecycle.get_booking(req.app, booking_id)  # 404 for an unknown booking
    entries = pay_ledger.entries(req.app, booking_id)
    total = pay_ledger.balance(req.app, booking_id) if booking_id else pay_ledger.total(req.app)
    paged = page(req, entries, ser.ledger_json)
    return Response(200, {"entries": paged.body, "total": total, "total_text": money.fmt(total)}, paged.headers)


def outbox(req: Request) -> Result:
    found = mail_outbox.list_mail(
        req.app, to=req.query.get("to") or None, template=req.query.get("template") or None,
        booking_id=req.query.get("booking_id") or None,
    )
    return page(req, found, ser.mail_json)


def tick(req: Request) -> Result:
    return {"ran": req.app.tick()}


def report(req: Request) -> Result:
    return req.app.report()


# ---------------------------------------------------------------- tokens, quota, users
def list_tokens(req: Request) -> Result:
    return [ser.token_json(t) for t in tokens.list_tokens(req.app, _user(req).id)]


def rotate_token(req: Request) -> Result:
    """Swap the token that made this call for a new one; the old one stops working."""
    auth = req.headers.get("authorization", "")
    return {"token": tokens.rotate(req.app, auth.partition(" ")[2].strip())}


def revoke_token(req: Request) -> Result:
    """Owner of the token or admin (tokens.revoke_as decides). Revoking twice is fine."""
    prefix = req.params["prefix"]
    tokens.revoke_as(req.app, tokens.find_by_prefix(req.app, prefix), by=_user(req))
    return {"revoked": prefix}


def quota_usage(req: Request) -> Result:
    return ser.quota_json(quotas.usage_report(req.app, _user(req), query_date(req, "date")))


def list_users(req: Request) -> Result:
    limit, offset = limit_offset(req)
    role = req.query.get("role") or None
    found = accounts.list_users(req.app, by=_user(req), role=role, limit=limit, offset=offset)
    counts = accounts.role_counts(req.app)
    total = sum(counts.values()) if role is None else counts.get(roles.parse(role), 0)
    return Response(200, [ser.user_json(u) for u in found], {"X-Total-Count": str(total)})


def role_counts(req: Request) -> Result:
    return {str(role): n for role, n in accounts.role_counts(req.app).items()}


def next_free(req: Request) -> Result:
    """?date&start&minutes: the earliest bookable start at or after date+start, same day only."""
    day = dates.parse_api_date(query_required(req, "date"))
    hour, minute = dates.parse_api_time(query_required(req, "start"))
    minutes = query_int(req, "minutes")
    if minutes is None or minutes < 1:
        raise ValidationError("minutes must be a positive integer")
    room_id = req.params["room_id"]
    found = rooms_availability.next_free_start(req.app, room_id, datetime(day.year, day.month, day.day, hour, minute), minutes)
    return {"room_id": room_id, "start": dates.format_api_time(found) if found else None}


def edit_booking(req: Request) -> Result:
    """{room_id?, date?, start?, end?}: date+start+end go together (the new range)."""
    body = req.body or {}
    room_id = body.get("room_id")
    if room_id is not None and (not isinstance(room_id, str) or not room_id):
        raise ValidationError("room_id must be a string")
    given = [n for n in ("date", "start", "end") if n in body]
    start = end = None
    if given:
        if len(given) != 3:
            raise ValidationError("date, start and end go together")
        start, end = _range(body_fields(req, "date", "start", "end"))
    if room_id is None and start is None:
        raise ValidationError("give room_id and/or date, start and end")
    _visible_booking(req)
    b = lifecycle.edit_booking(req.app, req.params["booking_id"], by=_user(req), start=start, end=end, room_id=room_id)
    return _booking(req, b)


def reject_booking(req: Request) -> Result:
    reason = body_fields(req, "reason")["reason"]
    return _booking(req, lifecycle.reject(req.app, req.params["booking_id"], by=_user(req), reason=reason))


# ---------------------------------------------------------------- nav and static
def nav(req: Request) -> Result:
    """Only links the caller may use (NavItem.role), so a token changes the list."""
    u = req.user
    may = {None: True, "user": u is not None, "staff": roles.is_staff(u), "admin": roles.is_admin(u)}
    return ser.nav_json([i for i in req.app.nav.ordered() if may[i.role]])


def index(req: Request) -> Result:
    return _static("index.html")


def static_file(req: Request) -> Result:
    return _static(req.params["name"])


def plugin_static(req: Request) -> Result:
    """A file of src/roombook/plugins/<plugin>/static/, for loaded plugins only."""
    plugin = req.params["plugin"]
    if plugin not in req.app.plugins:
        raise NotFound(f"no plugin {plugin}")
    return _static(req.params["name"], PLUGINS_DIR / plugin / "static")


def _static(name: str, folder: Path = STATIC_DIR) -> Response:
    """A file of `folder`. Only plain names (no path parts, no dotfiles) with a known suffix."""
    path = folder / name
    if name.startswith(".") or "/" in name or "\\" in name or path.suffix not in CONTENT_TYPES or not path.is_file():
        raise NotFound(f"no static file {name}")
    return Response(200, headers={"Content-Type": CONTENT_TYPES[path.suffix], "Cache-Control": "no-cache"}, raw=path.read_bytes())
