"""Is a slot bookable? One rule set, used by every write path.

A range [start, end) of a room is bookable when:
- start/end are on the slot grid (config hours.slot_minutes) and on one day;
- it is inside opening hours (config hours.open .. hours.close);
- no closure (room's own or all-rooms) overlaps it;
- no LIVE booking (pending, held, confirmed) clashes with it, cleaning buffer
  included (rooms/buffers.clashes with the room's cleaning_minutes).
- the room is active (an inactive room is NotFound here; catalog.get_room still returns it).
Closures use no cleaning buffer: a booking may end exactly when a closure starts.
LIVE bookings come from bookings.lifecycle.list_bookings(room_id=, status=LIVE, start=,
end=) with the window widened by the room's cleaning_minutes on both sides (a booking
ending at 10:00 + 15 min buffer clashes with 10:00-11:00); import lifecycle inside the
function (lifecycle imports this module).
Callers run assert_bookable() and the insert in ONE db.tx().
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import NamedTuple

from roombook.core.errors import NotFound, RoombookError, SlotTaken, ValidationError
from roombook.core.models import Room
from roombook.core.registry import App
from roombook.rooms import buffers, catalog, closures


def assert_bookable(
    app: App, room_id: str, start: datetime, end: datetime, *, exclude_booking_id: str | None = None
) -> Room:
    """Return the room, or raise NotFound / ValidationError (grid, hours) / SlotTaken.
    exclude_booking_id: a booking being moved; it never clashes with itself."""
    from roombook.bookings import lifecycle

    room = catalog.get_room(app, room_id)
    if not room.active:
        raise NotFound(f"room {room_id} is not active")
    check_range(app, start, end)
    if any(c.start < end and start < c.end for c in closures.closures_on(app, start.date(), room_id)):
        raise SlotTaken(f"room {room_id} is closed then")
    gap = timedelta(minutes=room.cleaning_minutes)
    for b in lifecycle.list_bookings(app, room_id=room_id, status=set(lifecycle.LIVE), start=start - gap, end=end + gap):
        if b.id != exclude_booking_id and buffers.clashes(b.start, b.end, start, end, room.cleaning_minutes):
            raise SlotTaken(f"room {room_id} is taken then (cleaning buffer included)")
    return room


def check_range(app: App, start: datetime, end: datetime) -> None:
    """ValidationError unless on one day, on the slot grid and inside opening hours."""
    slot = int(app.config.get("hours.slot_minutes"))
    if end <= start or start.date() != end.date():
        raise ValidationError("a booking is one range on one day")
    for t in (start, end):
        if t.second or t.microsecond or (t.hour * 60 + t.minute) % slot:
            raise ValidationError(f"times must be on the {slot}-minute grid")
    opens, closes = _hours(app)
    if start.time() < opens or end.time() > closes:
        raise ValidationError(f"outside opening hours {opens:%H:%M}-{closes:%H:%M}")


def is_free(app: App, room_id: str, start: datetime, end: datetime) -> bool:
    """assert_bookable() without raising."""
    try:
        assert_bookable(app, room_id, start, end)
    except RoombookError:
        return False
    return True


class _Span(NamedTuple):
    start: datetime
    end: datetime


def free_ranges(app: App, room_id: str, day: date) -> list[tuple[datetime, datetime]]:
    """Maximal free ranges of `day`, in time order, on the slot grid: a range [s, e) is
    bookable (length limits aside) iff it lies inside one returned range.

    Works backwards from the rules: take opening hours, cut out every closure as it is,
    cut out every live booking widened by the cleaning buffer on BOTH sides (a new range
    must end `gap` before a booking starts and begin `gap` after it ends), then shrink
    each remainder inward to the slot grid. NotFound for an unknown or inactive room."""
    from roombook.bookings import lifecycle

    room = catalog.get_room(app, room_id)
    if not room.active:
        raise NotFound(f"room {room_id} is not active")
    opens, closes = _hours(app)
    day_start, day_end = datetime.combine(day, opens), datetime.combine(day, closes)
    gap = timedelta(minutes=room.cleaning_minutes)
    blocked = [_Span(c.start, c.end) for c in closures.closures_on(app, day, room_id)]
    live = lifecycle.list_bookings(
        app, room_id=room_id, status=set(lifecycle.LIVE), start=day_start - gap, end=day_end + gap
    )
    blocked += [_Span(b.start - gap, b.end + gap) for b in live]
    slot = int(app.config.get("hours.slot_minutes"))
    out: list[tuple[datetime, datetime]] = []
    for span in _subtract(_Span(day_start, day_end), blocked):
        start, end = _ceil_to_grid(span.start, slot), _floor_to_grid(span.end, slot)
        if start < end:
            out.append((start, end))
    return out


def _hours(app: App) -> tuple[time, time]:
    return time.fromisoformat(app.config.get("hours.open")), time.fromisoformat(app.config.get("hours.close"))


def _subtract(whole: _Span, blocked: list[_Span]) -> list[_Span]:
    """`whole` minus the blocked spans (any order, may overlap), in time order."""
    out, cursor = [], whole.start
    for b in sorted(blocked):
        if b.end <= cursor:
            continue
        if b.start >= whole.end:
            break
        if b.start > cursor:
            out.append(_Span(cursor, b.start))
        cursor = max(cursor, b.end)
    if cursor < whole.end:
        out.append(_Span(cursor, whole.end))
    return out


def _ceil_to_grid(t: datetime, slot: int) -> datetime:
    midnight = t.replace(hour=0, minute=0, second=0, microsecond=0)
    unit = slot * 60
    return midnight + timedelta(seconds=-(-int((t - midnight).total_seconds()) // unit) * unit)


def _floor_to_grid(t: datetime, slot: int) -> datetime:
    midnight = t.replace(hour=0, minute=0, second=0, microsecond=0)
    unit = slot * 60
    return midnight + timedelta(seconds=int((t - midnight).total_seconds()) // unit * unit)


def next_free_start(app: App, room_id: str, after: datetime, minutes: int) -> datetime | None:
    """Earliest grid time >= `after` (same day) from which `minutes` are bookable, or None."""
    for start, end in free_ranges(app, room_id, after.date()):
        begin = max(start, _ceil_to_grid(after, int(app.config.get("hours.slot_minutes"))))
        if end - begin >= timedelta(minutes=minutes):
            return begin
    return None
