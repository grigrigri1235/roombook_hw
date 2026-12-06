"""Model -> JSON dict. FROZEN shapes (hidden tests read them). API dates: DD/MM/YYYY,
times HH:MM, money int agorot plus a *_text field ("45.00 ILS").

room:    {id, name, building, seats, whiteboard, cleaning_minutes}
user:    {id, email, name, role}
booking: {id, room_id, user_id, date, start, end, status, price, price_text,
          lines: [{code, label, amount}], expires_at ("DD/MM/YYYY HH:MM" | null),
          checked_in (bool), source}
quote:   {room_id, date, start, end, lines, total, total_text}
mail:    {id, to, subject, body, template, booking_id, created_at ("DD/MM/YYYY HH:MM")}
ledger:  {id, booking_id, kind, amount, payment_key, at ("DD/MM/YYYY HH:MM")}
closure: {id, room_id, date, start, end, reason}
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from roombook.bookings import dates
from roombook.bookings.quotas import QuotaUsage
from roombook.core import money
from roombook.core.registry import NavItem
from roombook.users.tokens import TokenInfo
from roombook.core.models import Booking, Closure, LedgerEntry, Mail, PriceLine, Quote, Room, User


def room_json(r: Room) -> dict[str, Any]:
    return {"id": r.id, "name": r.name, "building": r.building, "seats": r.seats,
            "whiteboard": r.whiteboard, "cleaning_minutes": r.cleaning_minutes}


def user_json(u: User) -> dict[str, Any]:
    return {"id": u.id, "email": u.email, "name": u.name, "role": str(u.role)}


def booking_json(b: Booking, lines: list[PriceLine]) -> dict[str, Any]:
    """lines = bookings.lifecycle.get_price_lines(app, b.id)."""
    return {
        "id": b.id, "room_id": b.room_id, "user_id": b.user_id, "date": dates.format_api_date(b.start.date()),
        "start": dates.format_api_time(b.start), "end": dates.format_api_time(b.end), "status": str(b.status),
        "price": b.price, "price_text": money.fmt(b.price),
        "lines": [{"code": ln.code, "label": ln.label, "amount": ln.amount} for ln in lines],
        "expires_at": dates.format_api_datetime(b.expires_at) if b.expires_at else None,
        "checked_in": b.checked_in_at is not None, "source": b.source,
    }


def quote_json(q: Quote) -> dict[str, Any]:
    return {
        "room_id": q.room_id, "date": dates.format_api_date(q.start.date()),
        "start": dates.format_api_time(q.start), "end": dates.format_api_time(q.end),
        "lines": [{"code": ln.code, "label": ln.label, "amount": ln.amount} for ln in q.lines],
        "total": q.total, "total_text": money.fmt(q.total),
    }


def mail_json(m: Mail) -> dict[str, Any]:
    return {
        "id": m.id, "to": m.to, "subject": m.subject, "body": m.body, "template": m.template,
        "booking_id": m.booking_id, "created_at": dates.format_api_datetime(m.created_at),
    }


def ledger_json(e: LedgerEntry) -> dict[str, Any]:
    return {
        "id": e.id, "booking_id": e.booking_id, "kind": e.kind, "amount": e.amount,
        "payment_key": e.payment_key, "at": dates.format_api_datetime(e.at),
    }


def closure_json(c: Closure) -> dict[str, Any]:
    """date is the day the closure starts; a closure is one range on one day when made over HTTP."""
    return {
        "id": c.id, "room_id": c.room_id, "date": dates.format_api_date(c.start.date()),
        "start": dates.format_api_time(c.start), "end": dates.format_api_time(c.end), "reason": c.reason,
    }


def free_json(ranges: list[tuple[datetime, datetime]]) -> list[dict[str, str]]:
    """Free ranges of one day as [{start, end}] ("HH:MM")."""
    return [{"start": dates.format_api_time(s), "end": dates.format_api_time(e)} for s, e in ranges]


def nav_json(items: list[NavItem]) -> list[dict[str, str]]:
    return [{"label": i.label, "href": i.href} for i in items]


def token_json(t: TokenInfo) -> dict[str, Any]:
    """Never the secret: only its prefix."""
    return {
        "prefix": t.prefix, "created_at": dates.format_api_datetime(t.created_at),
        "revoked_at": dates.format_api_datetime(t.revoked_at) if t.revoked_at else None, "live": t.live,
    }


def quota_json(u: QuotaUsage) -> dict[str, Any]:
    """Usage next to the limits; a limit is null when the role has none."""
    return {
        "user_id": u.user_id, "date": dates.format_api_date(u.on), "week_start": dates.format_api_date(u.week_start),
        "week_minutes": u.week_minutes, "week_limit": u.week_limit, "week_left": u.week_left,
        "day_minutes": u.day_minutes, "day_limit": u.day_limit,
        "live_bookings": u.live_bookings, "live_limit": u.live_limit,
    }
