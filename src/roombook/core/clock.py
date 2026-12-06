"""The one clock. All code reads the time with `roombook.core.clock.now()`.

`create_app` installs the clock it is given (a FakeClock in tests) and also keeps it
as `app.clock`, so tests can move time. Reading the wall clock anywhere else is banned.
Datetimes are naive local time, whole seconds, no time zones.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """Real time, truncated to whole seconds."""

    def now(self) -> datetime:
        return datetime.now().replace(microsecond=0)


class FakeClock:
    """Time that moves only when a test moves it. It never goes back."""

    def __init__(self, start: datetime | str = "2026-03-02T07:00:00") -> None:
        self._now = datetime.fromisoformat(start) if isinstance(start, str) else start

    def now(self) -> datetime:
        return self._now

    def advance(self, *, days: int = 0, hours: int = 0, minutes: int = 0, seconds: int = 0) -> datetime:
        step = timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
        if step < timedelta(0):
            raise ValueError("FakeClock never goes back")
        self._now += step
        return self._now

    def set(self, when: datetime | str) -> datetime:
        when = datetime.fromisoformat(when) if isinstance(when, str) else when
        if when < self._now:
            raise ValueError("FakeClock never goes back")
        self._now = when
        return self._now


_current: Clock = SystemClock()


def install(clock: Clock) -> None:
    """Make `clock` the one clock. Called by create_app."""
    global _current
    _current = clock


def current() -> Clock:
    return _current


def now() -> datetime:
    """The current time from the installed clock."""
    return _current.now()
