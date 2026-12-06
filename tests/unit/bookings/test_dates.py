"""bookings.dates: the API <-> datetime conversions (pure)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from roombook.bookings import dates
from roombook.core.errors import ValidationError


def test_parse_and_format_round_trip() -> None:
    assert dates.parse_api_date("05/03/2026") == date(2026, 3, 5)
    assert dates.format_api_date(date(2026, 3, 5)) == "05/03/2026"
    s, e = dates.parse_api_range("05/03/2026", "10:00", "11:30")
    assert (s, e) == (datetime(2026, 3, 5, 10), datetime(2026, 3, 5, 11, 30))
    assert dates.format_api_time(e) == "11:30"
    assert dates.format_api_datetime(e) == "05/03/2026 11:30"
    assert dates.from_db(dates.to_db(e)) == e and dates.to_db(e) == "2026-03-05T11:30:00"


@pytest.mark.parametrize("bad", ["2026-03-05", "5/3/2026", "31/02/2026", "", "05/03/26"])
def test_bad_dates(bad: str) -> None:
    with pytest.raises(ValidationError):
        dates.parse_api_date(bad)


@pytest.mark.parametrize(("start", "end"), [("10:00", "10:00"), ("11:00", "10:00"), ("9:00", "10:00"), ("24:00", "25:00")])
def test_bad_ranges(start: str, end: str) -> None:
    with pytest.raises(ValidationError):
        dates.parse_api_range("05/03/2026", start, end)


def test_parse_api_datetime() -> None:
    assert dates.parse_api_datetime("05/03/2026 10:30") == datetime(2026, 3, 5, 10, 30)
    for bad in ("05/03/2026", "05/03/2026 25:00", "2026-03-05 10:30", 5):
        with pytest.raises(ValidationError):
            dates.parse_api_datetime(bad)  # type: ignore[arg-type]


def test_week_and_day_bounds() -> None:
    assert dates.week_start(date(2026, 3, 8)) == date(2026, 3, 2)  # a Sunday belongs to the week before
    assert dates.week_bounds(date(2026, 3, 4)) == (datetime(2026, 3, 2), datetime(2026, 3, 9))
    assert dates.day_bounds(date(2026, 3, 4)) == (datetime(2026, 3, 4), datetime(2026, 3, 5))


def test_minutes_and_range_format() -> None:
    start, end = datetime(2026, 3, 5, 9, 15), datetime(2026, 3, 5, 10, 45)
    assert dates.minutes_between(start, end) == 90 and dates.minutes_between(end, start) == -90
    assert dates.format_api_range(start, end) == "05/03/2026 09:15-10:45"
