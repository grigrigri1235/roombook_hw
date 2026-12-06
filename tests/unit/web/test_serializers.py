"""Frozen JSON shapes (web/serializers.py): every field, API date formats, money text."""

from __future__ import annotations

from datetime import datetime

from roombook.core.models import Closure, LedgerEntry, Mail, PriceLine, Quote
from roombook.core.registry import NavItem
from roombook.web import serializers as ser

T = datetime(2026, 3, 2, 9, 0)


def test_quote_json() -> None:
    q = Quote("A101", T, datetime(2026, 3, 2, 10, 30), (PriceLine("base", "Room", 1500), PriceLine("d", "Disc", -500)), 1000)
    assert ser.quote_json(q) == {
        "room_id": "A101", "date": "02/03/2026", "start": "09:00", "end": "10:30",
        "lines": [{"code": "base", "label": "Room", "amount": 1500}, {"code": "d", "label": "Disc", "amount": -500}],
        "total": 1000, "total_text": "10.00 ILS",
    }


def test_mail_json() -> None:
    m = Mail("ml_1", "a@x.example", "Hi", "Body", "created", "bk_1", T, None)
    assert ser.mail_json(m) == {
        "id": "ml_1", "to": "a@x.example", "subject": "Hi", "body": "Body", "template": "created",
        "booking_id": "bk_1", "created_at": "02/03/2026 09:00",
    }


def test_ledger_json() -> None:
    e = LedgerEntry("lg_1", "bk_1", "charge", 1000, "charge-bk_1", T)
    assert ser.ledger_json(e) == {
        "id": "lg_1", "booking_id": "bk_1", "kind": "charge", "amount": 1000,
        "payment_key": "charge-bk_1", "at": "02/03/2026 09:00",
    }


def test_closure_json_every_room() -> None:
    c = Closure("cl_1", None, T, datetime(2026, 3, 2, 12, 0), "fire drill", "us_1", T)
    assert ser.closure_json(c) == {
        "id": "cl_1", "room_id": None, "date": "02/03/2026", "start": "09:00", "end": "12:00", "reason": "fire drill",
    }


def test_free_and_nav_json() -> None:
    assert ser.free_json([(T, datetime(2026, 3, 2, 11, 15))]) == [{"start": "09:00", "end": "11:15"}]
    assert ser.free_json([]) == []
    items = [NavItem("Rooms", "/static/index.html#rooms", 10, "web")]
    assert ser.nav_json(items) == [{"label": "Rooms", "href": "/static/index.html#rooms"}]
