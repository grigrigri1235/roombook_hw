"""bookings.price_rules: each core rule, the order they run in, config validation."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from roombook.bookings import price_rules, pricing
from roombook.core.config import load_config
from roombook.core.errors import StartupError
from roombook.core.models import Role, Room, User
from roombook.core.registry import App
from roombook.web.app import create_app

MON, FRI = 2, 6  # March 2026: Monday the 2nd, Friday the 6th


def at(h: int, m: int = 0, day: int = MON) -> datetime:
    return datetime(2026, 3, day, h, m)


def room(seats: int = 2) -> Room:
    return Room("R", "R", "A", seats, False, 15)


def user(role: Role = Role.STUDENT) -> User:
    return User("u1", "u@x", "U", role, datetime(2026, 1, 1))


@pytest.fixture
def pricing_cfg() -> dict[str, Any]:
    return {}


@pytest.fixture
def app_config(pricing_cfg: dict[str, Any]) -> dict[str, Any]:
    return {"pricing": pricing_cfg}


def codes(app: App, r: Room, s: datetime, e: datetime, u: User) -> dict[str, int]:
    return {line.code: line.amount for line in pricing.quote(app, r, s, e, u).lines}


def test_core_chain_order(app: App) -> None:
    orders = [h.order for h in app.hooks.hooks if h.chain == "pricing.lines"]
    assert orders == [100, 200, 250, 300, 400, 800, 900, 950]


def test_large_room_extra(app: App) -> None:
    assert codes(app, room(8), at(9), at(10), user()) == {"base": 1000, "large_room": 500}
    assert codes(app, room(7), at(9), at(10), user()) == {"base": 1000}
    assert codes(app, room(8), at(9), at(9, 30), user())["large_room"] == 250


def test_evening_only_minutes_after_start(app: App) -> None:
    assert codes(app, room(), at(17, 30), at(18, 30), user()) == {"base": 1000, "evening": 250}
    assert codes(app, room(), at(18), at(19), user())["evening"] == 500
    assert "evening" not in codes(app, room(), at(17), at(18), user())


def test_staff_discount_applies_to_earlier_rules_only(app: App) -> None:
    app.hooks.add("pricing.lines", lambda ls, c: [*ls, type(ls[0])("late", "Late", 200)], order=910)
    got = codes(app, room(8), at(9), at(10), user(Role.STAFF))
    assert got == {"base": 1000, "large_room": 500, "staff_discount": -750, "late": 200}
    assert codes(app, room(), at(9), at(10), user(Role.ADMIN))["staff_discount"] == -500


@pytest.mark.parametrize("pricing_cfg", [{"weekend_percent": 20}])
def test_weekend_surcharge_on_configured_days(app: App) -> None:
    assert codes(app, room(), at(9, day=FRI), at(10, day=FRI), user()) == {"base": 1000, "weekend": 200}
    assert "weekend" not in codes(app, room(), at(9), at(10), user())


@pytest.mark.parametrize("pricing_cfg", [{"weekend_percent": 10, "weekend_days": [0]}])
def test_weekend_days_are_configurable(app: App) -> None:
    assert codes(app, room(), at(9), at(10), user())["weekend"] == 100
    assert "weekend" not in codes(app, room(), at(9, day=FRI), at(10, day=FRI), user())


@pytest.mark.parametrize("pricing_cfg", [{"long_booking_percent": 10, "long_booking_minutes": 120}])
def test_long_booking_discount_threshold(app: App) -> None:
    assert "long_booking" not in codes(app, room(), at(9), at(10, 59), user())
    assert codes(app, room(), at(9), at(11), user()) == {"base": 2000, "long_booking": -200}


@pytest.mark.parametrize("pricing_cfg", [{"minimum_charge": 800}])
def test_minimum_charge_tops_up_small_bookings(app: App) -> None:
    q = pricing.quote(app, room(), at(9), at(9, 30), user())
    assert [(line.code, line.amount) for line in q.lines] == [("base", 500), ("minimum_charge", 300)]
    assert q.total == 800
    assert "minimum_charge" not in codes(app, room(), at(9), at(10), user())


@pytest.mark.parametrize("pricing_cfg", [{"minimum_charge": 800, "hourly": 0, "large_room_hourly_extra": 0}])
def test_free_booking_stays_free(app: App) -> None:
    assert pricing.quote(app, room(), at(9), at(10), user()).total == 0
    assert codes(app, room(), at(9), at(10), user()) == {"base": 0}


@pytest.mark.parametrize("pricing_cfg", [{"hourly_by_size": [{"min_seats": 4, "hourly": 1400}, {"min_seats": 10, "hourly": 2000}]}])
def test_hourly_by_room_size_picks_largest_matching_tier(app: App) -> None:
    assert codes(app, room(2), at(9), at(10), user())["base"] == 1000
    assert codes(app, room(4), at(9), at(10), user())["base"] == 1400
    assert codes(app, room(12), at(9), at(10), user())["base"] == 2000


@pytest.mark.parametrize(
    "pricing_cfg", [{"peak": [{"start": "12:00", "end": "14:00", "hourly_extra": 400, "days": [0, 1]}]}]
)
def test_peak_window_counts_only_overlap_and_days(app: App) -> None:
    q = pricing.quote(app, room(), at(11, 30), at(12, 30), user())
    assert [(line.code, line.label, line.amount) for line in q.lines][1] == ("peak", "Peak 12:00-14:00", 200)
    assert "peak" not in codes(app, room(), at(14), at(15), user())
    assert "peak" not in codes(app, room(), at(12, day=FRI), at(13, day=FRI), user())


@pytest.mark.parametrize(
    "pricing_cfg",
    [
        {
            "weekend_percent": 20, "long_booking_percent": 10, "long_booking_minutes": 120,
            "minimum_charge": 99999,
        }
    ],
)
def test_rules_compose_in_documented_order(app: App) -> None:
    q = pricing.quote(app, room(8), at(18), at(20), user(Role.STAFF))
    assert [line.code for line in q.lines] == [
        "base", "large_room", "evening", "long_booking", "staff_discount", "minimum_charge",
    ]
    assert q.total == 99999  # the floor wins over the discounted sum
    plain = [line for line in q.lines if line.code != "minimum_charge"]
    assert sum(line.amount for line in plain) == (2000 + 1000 + 1000) - 400 - 1800


@pytest.mark.parametrize("pricing_cfg", [{"weekend_percent": 15}])
def test_percent_rules_round_half_up(app: App) -> None:
    app.config.data["pricing"]["hourly"] = 1001
    assert codes(app, room(), at(9, day=FRI), at(10, day=FRI), user())["weekend"] == 150  # 150.15 -> 150


def test_validate_default_config_is_clean(app: App) -> None:
    assert price_rules.validate_config(app.config) == []


@pytest.mark.parametrize(
    "bad,needle",
    [
        ({"hourly": -1}, "hourly"),
        ({"hourly": 10.5}, "hourly"),
        ({"staff_discount_percent": 101}, "staff_discount_percent"),
        ({"weekend_percent": -1}, "weekend_percent"),
        ({"evening_start": "25:00"}, "evening_start"),
        ({"weekend_days": [7]}, "weekend_days"),
        ({"long_booking_minutes": 0}, "long_booking_minutes"),
        ({"hourly_by_size": [{"min_seats": 0, "hourly": 5}]}, "hourly_by_size[0]"),
        ({"hourly_by_size": "x"}, "hourly_by_size"),
        ({"peak": [{"start": "14:00", "end": "12:00", "hourly_extra": 1}]}, "peak[0] end"),
        ({"peak": [{"start": "12:00", "end": "13:00", "hourly_extra": -1}]}, "peak[0] hourly_extra"),
        ({"peak": [{"start": "12:00", "end": "13:00", "hourly_extra": 1, "days": [9]}]}, "peak[0] days"),
        ({"peak": ["x"]}, "peak[0]"),
        ({"minimum_charge": True}, "minimum_charge"),
    ],
)
def test_validate_config_reports_each_problem(bad: dict[str, Any], needle: str) -> None:
    cfg = load_config({"pricing": bad})
    problems = price_rules.validate_config(cfg)
    assert any(needle in p for p in problems), problems


def test_register_refuses_bad_config(clock: Any, gateway: Any) -> None:
    with pytest.raises(StartupError, match="bad pricing config"):
        create_app(":memory:", clock, gateway, plugins=[], config={"pricing": {"staff_discount_percent": 150}})


def test_defaults_documented_for_every_optional_key(app: App) -> None:
    for key, default in price_rules.DEFAULTS.items():
        assert price_rules.setting(app.config, key) == default


def test_setting_missing_required_key_raises(app: App) -> None:
    del app.config.data["pricing"]["hourly"]
    with pytest.raises(KeyError):
        price_rules.setting(app.config, "hourly")


def test_overlap_minutes_edges() -> None:
    from datetime import date, time

    d = date(2026, 3, 2)
    assert price_rules.overlap_minutes(at(9), at(10), d, time(10), time(11)) == 0
    assert price_rules.overlap_minutes(at(9), at(11), d, time(10), time(10, 30)) == 30
    assert price_rules.overlap_minutes(at(23), datetime(2026, 3, 3, 1), d, time(22), None) == 60


def test_multi_day_range_touches_both_days() -> None:
    days = price_rules._days_touched(at(23), datetime(2026, 3, 3, 1))
    assert [d.day for d in days] == [2, 3]
    assert [d.day for d in price_rules._days_touched(at(9), at(10))] == [2]


