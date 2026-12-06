"""Core price rules, each a "pricing.lines" hook: fn(lines, ctx) -> lines.

The chain runs by `order`; every rule sees the lines the earlier rules produced:

order 100 base            hourly * minutes (money.prorate); hourly is the tier of the room
                          size (pricing.hourly_by_size) or pricing.hourly
order 200 large_room      seats >= pricing.large_room_seats: + large_room_hourly_extra per hour
order 250 peak            pricing.peak windows: + hourly_extra per hour inside each window
order 300 evening         minutes after pricing.evening_start: + evening_hourly_extra per hour
order 400 weekend         booking starts on pricing.weekend_days: + weekend_percent of the sum so far
order 800 long_booking    >= pricing.long_booking_minutes: - long_booking_percent of the sum so far
order 900 staff_discount  staff/admin: - staff_discount_percent of the sum so far
order 950 minimum_charge  0 < total < pricing.minimum_charge: + a top-up line so the total equals it

Plugins add rules between these orders. `lines` is a list[PriceLine]; a rule may append,
remove or replace lines and returns the (new or same) list. A percent rule sees only the
lines of rules that ran before it, so a plugin rule after 900 is not discounted.
Every rule is a no-op (returns `lines` unchanged) when its amount is 0 or it does not apply.
All amounts are int agorot. Config keys beyond the original five have defaults here
(`DEFAULTS`); config/default.json lists them with the same values so admins see them, and
`validate_config` checks all of them.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from roombook.bookings.dates import parse_api_time
from roombook.core import money
from roombook.core.config import Config
from roombook.core.errors import StartupError, ValidationError
from roombook.core.models import PriceLine
from roombook.core.registry import App
from roombook.users import roles

# Defaults for keys that config/default.json may leave out. Monday is 0 (date.weekday()).
DEFAULTS: dict[str, Any] = {
    "hourly_by_size": [],  # [{"min_seats": 6, "hourly": 1200}, ...]; best matching tier wins
    "peak": [],  # [{"start": "12:00", "end": "14:00", "hourly_extra": 300, "days": [0, 1, 2, 3, 6]}]
    "weekend_days": [4, 5],  # Friday, Saturday
    "weekend_percent": 0,
    "long_booking_minutes": 180,
    "long_booking_percent": 0,
    "minimum_charge": 0,
}
_INT_KEYS = ("hourly", "large_room_seats", "large_room_hourly_extra", "evening_hourly_extra", "minimum_charge")
_PERCENT_KEYS = ("staff_discount_percent", "weekend_percent", "long_booking_percent")


def setting(config: Config, key: str) -> Any:
    """pricing.<key>: the configured value, else DEFAULTS[key]; a missing key without a
    default is a KeyError (hourly, large_room_seats, ... must be in config/default.json)."""
    if key in DEFAULTS:
        return config.get(f"pricing.{key}", DEFAULTS[key])
    return config.get(f"pricing.{key}")


def register(app: App) -> None:
    """Validate pricing.* (StartupError on a bad value) and add the core rules to the chain."""
    problems = validate_config(app.config)
    if problems:
        raise StartupError("bad pricing config: " + "; ".join(problems))
    for order, rule in RULES:
        app.hooks.add("pricing.lines", rule, order=order)


def validate_config(config: Config) -> list[str]:
    """Every problem in the pricing.* settings, as short messages ([] = valid)."""
    out: list[str] = []
    for key in _INT_KEYS:
        value = setting(config, key)
        if not _is_int(value) or value < 0:
            out.append(f"{key} must be a non-negative integer (agorot or count)")
    for key in _PERCENT_KEYS:
        value = setting(config, key)
        if not _is_int(value) or not 0 <= value <= 100:
            out.append(f"{key} must be an integer 0..100")
    if not _is_int(setting(config, "long_booking_minutes")) or setting(config, "long_booking_minutes") < 1:
        out.append("long_booking_minutes must be a positive integer")
    if not _valid_hhmm(setting(config, "evening_start")):
        out.append("evening_start must be HH:MM")
    days = setting(config, "weekend_days")
    if not isinstance(days, list) or not all(_is_int(d) and 0 <= d <= 6 for d in days):
        out.append("weekend_days must be a list of weekday numbers 0..6")
    out.extend(_validate_tiers(setting(config, "hourly_by_size")))
    out.extend(_validate_peak(setting(config, "peak")))
    return out


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _valid_hhmm(text: Any) -> bool:
    try:
        parse_api_time(text)
    except ValidationError:
        return False
    return True


def _validate_tiers(tiers: Any) -> list[str]:
    if not isinstance(tiers, list):
        return ["hourly_by_size must be a list"]
    out = []
    for i, tier in enumerate(tiers):
        if not isinstance(tier, dict) or not _is_int(tier.get("min_seats")) or not _is_int(tier.get("hourly")):
            out.append(f"hourly_by_size[{i}] needs integer min_seats and hourly")
        elif tier["min_seats"] < 1 or tier["hourly"] < 0:
            out.append(f"hourly_by_size[{i}] needs min_seats >= 1 and hourly >= 0")
    return out


def _validate_peak(windows: Any) -> list[str]:
    if not isinstance(windows, list):
        return ["peak must be a list"]
    out = []
    for i, w in enumerate(windows):
        if not isinstance(w, dict) or not (_valid_hhmm(w.get("start")) and _valid_hhmm(w.get("end"))):
            out.append(f"peak[{i}] needs start and end as HH:MM")
        elif _hm(w["end"]) <= _hm(w["start"]):
            out.append(f"peak[{i}] end must be after start")
        if isinstance(w, dict):
            if not _is_int(w.get("hourly_extra")) or w["hourly_extra"] < 0:
                out.append(f"peak[{i}] hourly_extra must be a non-negative integer")
            days = w.get("days", list(range(7)))
            if not isinstance(days, list) or not all(_is_int(d) and 0 <= d <= 6 for d in days):
                out.append(f"peak[{i}] days must be weekday numbers 0..6")
    return out


def _hm(text: str) -> tuple[int, int]:
    return parse_api_time(text)


def overlap_minutes(start: datetime, end: datetime, day: date, window_start: time, window_end: time | None) -> int:
    """Minutes of [start, end) inside window_start..window_end on `day` (None = to midnight)."""
    lo = max(start, datetime.combine(day, window_start))
    hi = min(end, datetime.combine(day, window_end) if window_end else datetime.combine(day + timedelta(days=1), time.min))
    return max(0, int((hi - lo).total_seconds() // 60))


def _days_touched(start: datetime, end: datetime) -> list[date]:
    n = (end.date() - start.date()).days + (1 if end.time() > time.min else 0)
    return [start.date() + timedelta(days=i) for i in range(max(1, n))]


def _sum(lines: list[PriceLine]) -> int:
    return sum(line.amount for line in lines)


def _hourly_for(config: Config, seats: int) -> int:
    best: dict[str, int] | None = None
    for tier in setting(config, "hourly_by_size"):
        if seats >= tier["min_seats"] and (best is None or tier["min_seats"] > best["min_seats"]):
            best = tier
    return best["hourly"] if best else int(config.get("pricing.hourly"))


def base(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    amount = money.prorate(_hourly_for(ctx.app.config, ctx.room.seats), ctx.minutes)
    return [*lines, PriceLine("base", "Room", amount)]


def large_room(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    cfg = ctx.app.config
    extra = int(cfg.get("pricing.large_room_hourly_extra"))
    if ctx.room.seats < int(cfg.get("pricing.large_room_seats")) or extra == 0:
        return lines
    return [*lines, PriceLine("large_room", "Large room", money.prorate(extra, ctx.minutes))]


def peak(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    """One "peak" line per configured window the booking touches (labelled with the window)."""
    out = list(lines)
    for w in setting(ctx.app.config, "peak"):
        ws, we = time(*_hm(w["start"])), time(*_hm(w["end"]))
        minutes = sum(
            overlap_minutes(ctx.start, ctx.end, d, ws, we)
            for d in _days_touched(ctx.start, ctx.end)
            if d.weekday() in w.get("days", range(7))
        )
        if minutes and w["hourly_extra"]:
            out.append(PriceLine("peak", f"Peak {w['start']}-{w['end']}", money.prorate(w["hourly_extra"], minutes)))
    return out


def evening(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    cfg = ctx.app.config
    extra = int(cfg.get("pricing.evening_hourly_extra"))
    from_ = time(*_hm(cfg.get("pricing.evening_start")))
    minutes = sum(overlap_minutes(ctx.start, ctx.end, d, from_, None) for d in _days_touched(ctx.start, ctx.end))
    if minutes <= 0 or extra == 0:
        return lines
    return [*lines, PriceLine("evening", "Evening", money.prorate(extra, minutes))]


def weekend(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    cfg = ctx.app.config
    pct = int(setting(cfg, "weekend_percent"))
    if pct == 0 or ctx.start.weekday() not in setting(cfg, "weekend_days") or not lines:
        return lines
    return [*lines, PriceLine("weekend", f"Weekend +{pct}%", money.percent(_sum(lines), pct))]


def long_booking(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    cfg = ctx.app.config
    pct = int(setting(cfg, "long_booking_percent"))
    if pct == 0 or ctx.minutes < int(setting(cfg, "long_booking_minutes")) or not lines:
        return lines
    return [*lines, PriceLine("long_booking", f"Long booking -{pct}%", -money.percent(_sum(lines), pct))]


def staff_discount(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    pct = int(ctx.app.config.get("pricing.staff_discount_percent"))
    if not roles.is_staff(ctx.user) or pct == 0 or not lines:
        return lines
    return [*lines, PriceLine("staff_discount", f"Staff -{pct}%", -money.percent(_sum(lines), pct))]


def minimum_charge(lines: list[PriceLine], ctx: Any) -> list[PriceLine]:
    """A booking that costs something never costs less than pricing.minimum_charge;
    a free one (total <= 0) stays free."""
    floor = int(setting(ctx.app.config, "minimum_charge"))
    total = _sum(lines)
    if floor == 0 or total <= 0 or total >= floor:
        return lines
    return [*lines, PriceLine("minimum_charge", "Minimum charge", floor - total)]


# (order, rule): the order is part of the contract in the module docstring.
RULES = (
    (100, base), (200, large_room), (250, peak), (300, evening), (400, weekend),
    (800, long_booking), (900, staff_discount), (950, minimum_charge),
)  # fmt: skip
