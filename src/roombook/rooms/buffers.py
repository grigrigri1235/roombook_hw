"""The cleaning buffer rule. Two bookings of one room clash when they overlap after
the earlier one is extended by the room's cleaning_minutes."""

from __future__ import annotations

from datetime import datetime, timedelta


def clashes(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime, buffer_minutes: int) -> bool:
    """True when [a_start, a_end + buffer) and [b_start, b_end + buffer) overlap."""
    gap = timedelta(minutes=buffer_minutes)
    return a_start < b_end + gap and b_start < a_end + gap
