"""The two date formats. API (JSON and query strings): "DD/MM/YYYY" + "HH:MM".
DB and event payloads: ISO "YYYY-MM-DDTHH:MM:SS". Convert only here."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from roombook.core.errors import ValidationError


def parse_api_date(text: str) -> date:
    """'05/03/2026' -> date(2026, 3, 5). ValidationError on bad input."""
    try:
        if not isinstance(text, str) or len(text) != 10:
            raise ValueError(text)
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError:
        raise ValidationError(f"bad date {text!r}, want DD/MM/YYYY") from None


def parse_api_time(text: str) -> tuple[int, int]:
    """'09:30' -> (9, 30). ValidationError on bad input."""
    try:
        if not isinstance(text, str) or len(text) != 5:
            raise ValueError(text)
        t = datetime.strptime(text, "%H:%M")
        return t.hour, t.minute
    except ValueError:
        raise ValidationError(f"bad time {text!r}, want HH:MM") from None


def format_api_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def parse_api_range(day: str, start: str, end: str) -> tuple[datetime, datetime]:
    """('05/03/2026', '10:00', '11:30') -> two datetimes. ValidationError if end <= start."""
    d = parse_api_date(day)
    s, e = datetime(d.year, d.month, d.day, *parse_api_time(start)), datetime(d.year, d.month, d.day, *parse_api_time(end))
    if e <= s:
        raise ValidationError("end must be after start")
    return s, e


def format_api_time(dt: datetime) -> str:
    """-> 'HH:MM'."""
    return dt.strftime("%H:%M")


def format_api_datetime(dt: datetime) -> str:
    """-> 'DD/MM/YYYY HH:MM'."""
    return dt.strftime("%d/%m/%Y %H:%M")


def to_db(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def from_db(text: str) -> datetime:
    return datetime.fromisoformat(text)


def parse_api_datetime(text: str) -> datetime:
    """'05/03/2026 10:30' -> datetime. ValidationError on bad input."""
    day, sep, clock_part = text.partition(" ") if isinstance(text, str) else ("", "", "")
    if not sep:
        raise ValidationError(f"bad datetime {text!r}, want DD/MM/YYYY HH:MM")
    d = parse_api_date(day)
    return datetime(d.year, d.month, d.day, *parse_api_time(clock_part))


def week_start(d: date) -> date:
    """The Monday of the ISO week that holds `d`."""
    return d - timedelta(days=d.weekday())


def week_bounds(d: date) -> tuple[datetime, datetime]:
    """[Monday 00:00, next Monday 00:00) of the ISO week that holds `d`."""
    monday = week_start(d)
    first = datetime(monday.year, monday.month, monday.day)
    return first, first + timedelta(days=7)


def day_bounds(d: date) -> tuple[datetime, datetime]:
    """[00:00, next day 00:00) of `d`."""
    first = datetime(d.year, d.month, d.day)
    return first, first + timedelta(days=1)


def minutes_between(start: datetime, end: datetime) -> int:
    """Whole minutes from start to end (negative when end is before start)."""
    return int((end - start).total_seconds() // 60)


def format_api_range(start: datetime, end: datetime) -> str:
    """-> 'DD/MM/YYYY HH:MM-HH:MM' (used in mails and reasons)."""
    return f"{format_api_date(start.date())} {format_api_time(start)}-{format_api_time(end)}"
