"""In-process event bus and the full list of core events with their payloads.

Rules (frozen):
- emit() runs handlers synchronously, inside the caller's DB transaction, in
  (order, registration) order. A handler that raises aborts the whole operation.
  Exception: booking.create_failed runs after create's tx (or savepoint) rolled back;
  its handler errors are logged and the create error is still raised.
- Handlers must not call the payment gateway; use app.db.after_commit() for that.
- Only declared names can be emitted or subscribed to. Plugins declare their own
  events with events.declare("<plugin>.<what>").
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypedDict

from roombook.core import clock
from roombook.core.errors import UnknownNameError


class BookingPayload(TypedDict):
    """Payload of every booking.* event. Times are ISO strings (YYYY-MM-DDTHH:MM:SS)."""

    booking_id: str
    room_id: str
    user_id: str
    start: str
    end: str
    status: str  # status after the change
    from_status: str | None  # None for booking.created
    price: int  # agorot
    by_user_id: str | None  # None = system (job, payment, plugin)
    reason: str
    source: str  # Booking.source: "web", "legacy", or the plugin name given to create()


class BookingEditedPayload(BookingPayload):
    """booking.edited: BookingPayload of the booking AFTER the move (from_status == status)
    plus where it was before. The old range is free again when handlers run."""

    old_room_id: str
    old_start: str
    old_end: str
    old_price: int


class CreateFailedPayload(TypedDict):
    """booking.create_failed: lifecycle.create() refused. code = the error code (slot_taken,
    policy_denied, quota_exceeded, invalid, not_found). Times are ISO strings."""

    user_id: str
    room_id: str
    start: str
    end: str
    code: str
    source: str  # the source given to create()


class PaymentPayload(TypedDict):
    booking_id: str
    payment_id: str
    kind: str  # "charge" | "refund"
    amount: int
    key: str
    reason: str  # "" on success, decline text on payment.failed (a timeout emits nothing)


class ClosurePayload(TypedDict):
    closure_id: str
    room_id: str | None
    start: str
    end: str
    reason: str


class UserPayload(TypedDict):
    user_id: str
    email: str
    role: str


# name -> payload type. booking.<status> fires on every transition into <status>.
CORE_EVENTS: dict[str, type] = {
    "booking.created": BookingPayload,  # status is "pending" or "held"
    "booking.held": BookingPayload,  # pending -> held (approved, or edited into a room without approval)
    "booking.pending": BookingPayload,  # held -> pending (edited into a room that needs approval)
    "booking.confirmed": BookingPayload,
    "booking.cancelled": BookingPayload,
    "booking.expired": BookingPayload,
    "booking.no_show": BookingPayload,
    "booking.completed": BookingPayload,
    "booking.checked_in": BookingPayload,  # not a status change
    "booking.edited": BookingEditedPayload,  # moved/re-priced (lifecycle.edit_booking), not a status change
    "booking.create_failed": CreateFailedPayload,  # create refused; no booking row
    "payment.captured": PaymentPayload,
    "payment.failed": PaymentPayload,
    "payment.refunded": PaymentPayload,
    "room.closed": ClosurePayload,
    "user.created": UserPayload,
}

Handler = Callable[["Event"], None]


@dataclass(frozen=True)
class Event:
    name: str
    payload: dict[str, Any]
    at: datetime


@dataclass(frozen=True)
class Subscription:
    name: str
    handler: Handler
    order: int
    owner: str
    seq: int


@dataclass
class EventBus:
    names: set[str] = field(default_factory=lambda: set(CORE_EVENTS))
    subs: list[Subscription] = field(default_factory=list)
    log: deque[Event] = field(default_factory=lambda: deque(maxlen=1000))
    owner: str = "core"  # set by App.owner_scope() while a plugin registers

    def declare(self, name: str) -> None:
        self.names.add(name)

    def on(self, name: str, handler: Handler, *, order: int = 100) -> None:
        """Subscribe. Core domains use order 10-90; plugins default to 100."""
        if name not in self.names:
            raise UnknownNameError(f"unknown event {name!r}; declare it first")
        self.subs.append(Subscription(name, handler, order, self.owner, len(self.subs)))

    def handlers(self, name: str) -> list[Subscription]:
        return sorted((s for s in self.subs if s.name == name), key=lambda s: (s.order, s.seq))

    def emit(self, name: str, payload: dict[str, Any]) -> Event:
        if name not in self.names:
            raise UnknownNameError(f"unknown event {name!r}")
        event = Event(name, dict(payload), clock.now())
        self.log.append(event)
        for sub in self.handlers(name):
            sub.handler(event)
        return event
