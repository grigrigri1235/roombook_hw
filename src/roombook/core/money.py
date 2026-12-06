"""Money is an int of agorot (1 ILS = 100 agorot). Never a float."""

from __future__ import annotations

Agorot = int


def agorot(shekels: int, extra_agorot: int = 0) -> Agorot:
    return shekels * 100 + extra_agorot


def parse(text: str) -> Agorot:
    """'12' -> 1200, '12.5' -> 1250, '12.50' -> 1250. Rejects 3+ decimals and junk."""
    text = text.strip()
    sign = -1 if text.startswith("-") else 1
    whole, _, frac = text.lstrip("-").partition(".")
    if not whole.isdigit() or (frac and not frac.isdigit()) or len(frac) > 2:
        raise ValueError(f"not an amount: {text!r}")
    return sign * (int(whole) * 100 + int(frac.ljust(2, "0") or 0))


def fmt(amount: Agorot, currency: str = "ILS") -> str:
    """1250 -> '12.50 ILS'."""
    sign = "-" if amount < 0 else ""
    return f"{sign}{abs(amount) // 100}.{abs(amount) % 100:02d} {currency}"


def prorate(per_hour: Agorot, minutes: int) -> Agorot:
    """Share of an hourly amount for `minutes`, rounded half up to a whole agora."""
    return (per_hour * minutes * 2 + 60) // 120


def percent(amount: Agorot, pct: int) -> Agorot:
    """pct percent of amount, rounded half up."""
    return (amount * pct * 2 + 100) // 200
