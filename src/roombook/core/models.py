"""Domain records. Frozen dataclasses: change a record by writing a new row, not by mutation.

Datetimes are naive local time. Money fields are int agorot.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Role(StrEnum):
    STUDENT = "student"
    STAFF = "staff"
    ADMIN = "admin"


class BookingStatus(StrEnum):
    PENDING = "pending"  # waits for staff approval; slot reserved
    HELD = "held"  # approved or needs no approval; slot reserved; must be paid by expires_at
    CONFIRMED = "confirmed"  # paid
    CANCELLED = "cancelled"
    EXPIRED = "expired"  # not approved / not paid in time
    NO_SHOW = "no_show"  # paid, never checked in
    COMPLETED = "completed"  # paid, checked in, end passed


@dataclass(frozen=True, slots=True)
class User:
    id: str
    email: str
    name: str
    role: Role
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Room:
    id: str  # e.g. "A101"
    name: str
    building: str
    seats: int
    whiteboard: bool
    cleaning_minutes: int  # buffer kept free after every live booking
    active: bool = True


@dataclass(frozen=True, slots=True)
class Closure:
    id: str
    room_id: str | None  # None = every room
    start: datetime
    end: datetime
    reason: str
    created_by: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PriceLine:
    code: str  # stable rule id, e.g. "base", "evening", "staff_discount"
    label: str  # shown to users
    amount: int  # agorot; negative = discount


@dataclass(frozen=True, slots=True)
class Quote:
    room_id: str
    start: datetime
    end: datetime
    lines: tuple[PriceLine, ...]
    total: int  # max(0, sum of lines)


@dataclass(frozen=True, slots=True)
class Booking:
    id: str
    room_id: str
    user_id: str
    start: datetime
    end: datetime
    status: BookingStatus
    price: int  # agorot, fixed at creation from the quote
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None  # deadline while pending/held, else None
    checked_in_at: datetime | None
    version: int  # +1 on every status change
    source: str  # "web", "legacy", or a plugin name


@dataclass(frozen=True, slots=True)
class Payment:
    """One payment intent (charge or refund), unique by idempotency `key`."""

    id: str
    booking_id: str
    kind: str  # "charge" | "refund"
    key: str
    amount: int
    status: str  # "started" | "captured" | "declined" | "unknown"
    gateway_ref: str | None
    attempts: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    id: str
    booking_id: str
    kind: str  # "charge" | "refund"
    amount: int  # > 0 always; kind gives the sign
    payment_key: str
    at: datetime


@dataclass(frozen=True, slots=True)
class Mail:
    id: str
    to: str
    subject: str
    body: str
    template: str
    booking_id: str | None
    created_at: datetime
    sent_at: datetime | None
