"""Whole-hour helpers for the v1 shim. v1 clients know only ints 0-24; the domain uses
datetimes on a 15-minute grid. All conversion between the two lives here."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from roombook.core.errors import ValidationError


def hour_to_datetime(day: date, hour: int) -> datetime:
    """Whole hour of `day` as a datetime; hour 24 is midnight of the next day."""
    return datetime(day.year, day.month, day.day) + timedelta(hours=hour)


def parse_hour(value: Any, name: str, *, high: int = 24) -> int:
    """v1 hours are plain ints. bool is an int subclass in Python but never a valid hour."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} must be a whole hour (int)")
    if not 0 <= value <= high:
        raise ValidationError(f"{name} must be between 0 and {high}")
    return value


def hour_range(day: date, start_hour: Any, end_hour: Any) -> tuple[datetime, datetime]:
    """v1 (day, start_hour, end_hour) -> datetimes. ValidationError unless
    0 <= start_hour < end_hour <= 24."""
    first = parse_hour(start_hour, "start_hour", high=23)
    last = parse_hour(end_hour, "end_hour")
    if last <= first:
        raise ValidationError("end_hour must be after start_hour")
    return hour_to_datetime(day, first), hour_to_datetime(day, last)


def free_hours(ranges: list[tuple[datetime, datetime]], day: date) -> list[int]:
    """Whole hours h (0-23) whose [h:00, h+1:00) lies inside one free range. Old clients
    cannot express quarter hours, so a half-free hour is not offered."""
    out = []
    for hour in range(24):
        lo, hi = hour_to_datetime(day, hour), hour_to_datetime(day, hour + 1)
        if any(start <= lo and hi <= end for start, end in ranges):
            out.append(hour)
    return out
