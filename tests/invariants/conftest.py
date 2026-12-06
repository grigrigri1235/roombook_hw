"""Invariant helpers (domain_rules.md sections 1-3), read straight from the tables so they
stay an independent oracle. Each returns a list of violation messages; [] = holds.

Fixtures for tests under tests/invariants/:
  invariants -> namespace with .overlap(app), .ledger(app), .state(app), .money(app), .mail(app), .all(app)
  check_invariants -> all(app)
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, time, timedelta
from types import SimpleNamespace

import pytest

from roombook.bookings.lifecycle import INITIAL, LIVE, PAID, TRANSITIONS
from roombook.core.models import BookingStatus
from roombook.core.registry import App

_LIVE = tuple(str(s) for s in LIVE)
_PAID = {str(s) for s in PAID}


def overlap_violations(app: App) -> list[str]:
    """Rule 2: live bookings of a room never clash (cleaning buffer included), never sit in
    a closure; every booking is on the grid, on one day, inside opening hours."""
    out: list[str] = []
    slot = int(app.config.get("hours.slot_minutes"))
    opens, closes = (time.fromisoformat(app.config.get(k)) for k in ("hours.open", "hours.close"))
    rows = app.db.query(
        "SELECT b.id, b.room_id, b.start, b.end, b.status, r.cleaning_minutes AS buf "
        "FROM bookings b JOIN rooms r ON r.id = b.room_id ORDER BY b.room_id, b.start, b.id"
    )
    live: dict[str, list[tuple[str, datetime, datetime, int]]] = defaultdict(list)
    for r in rows:
        s, e = datetime.fromisoformat(r["start"]), datetime.fromisoformat(r["end"])
        if s.date() != e.date() or e <= s:
            out.append(f"{r['id']}: not one range on one day ({s} - {e})")
        if any((t.hour * 60 + t.minute) % slot or t.second for t in (s, e)):
            out.append(f"{r['id']}: off the {slot}-minute grid")
        if s.time() < opens or e.time() > closes:
            out.append(f"{r['id']}: outside opening hours")
        if r["status"] in _LIVE:
            live[r["room_id"]].append((r["id"], s, e, r["buf"]))
    for room, items in live.items():
        for i, (a, a_s, a_e, buf) in enumerate(items):
            for b, b_s, b_e, _ in items[i + 1:]:
                gap = timedelta(minutes=buf)
                if a_s < b_e + gap and b_s < a_e + gap:
                    out.append(f"{room}: live {a} and {b} clash (buffer {buf} min)")
    for c in app.db.query("SELECT * FROM closures"):  # only bookings not ended when it was made
        hits = app.db.query(
            f"SELECT id FROM bookings WHERE status IN ({','.join('?' * len(_LIVE))}) AND start < ? AND end > ?"
            + " AND end > ?" + ("" if c["room_id"] is None else " AND room_id = ?"),
            (*_LIVE, c["end"], c["start"], c["created_at"], *(() if c["room_id"] is None else (c["room_id"],))),
        )
        out += [f"closure {c['id']}: live booking {h['id']} inside it" for h in hits]
    return out


def ledger_violations(app: App) -> list[str]:
    """Rule 3: charges - refunds == price if paid else 0; with an open refund intent,
    charges - refunds - open refund == 0. Price == max(0, sum of its price lines)."""
    out: list[str] = []
    for b in app.db.query(
        "SELECT b.id, b.status, b.price, "
        "COALESCE((SELECT SUM(amount) FROM ledger WHERE booking_id = b.id AND kind = 'charge'), 0) AS charges, "
        "COALESCE((SELECT SUM(amount) FROM ledger WHERE booking_id = b.id AND kind = 'refund'), 0) AS refunds, "
        "COALESCE((SELECT SUM(amount) FROM payments WHERE booking_id = b.id AND kind = 'refund' "
        "          AND status IN ('started', 'unknown')), 0) AS open_refund, "
        "(SELECT SUM(amount) FROM price_lines WHERE booking_id = b.id) AS lines "
        "FROM bookings b ORDER BY b.id"
    ):
        net = b["charges"] - b["refunds"]
        if b["refunds"] > b["charges"]:
            out.append(f"{b['id']}: refunds {b['refunds']} > charges {b['charges']}")
        if b["open_refund"]:
            if net - b["open_refund"] != 0:
                out.append(f"{b['id']}: net {net} - open refund {b['open_refund']} != 0")
        else:
            want = b["price"] if b["status"] in _PAID else 0
            if net != want:
                out.append(f"{b['id']} ({b['status']}): charges - refunds = {net}, want {want}")
        if b["price"] != max(0, b["lines"] or 0):
            out.append(f"{b['id']}: price {b['price']} != max(0, sum of lines {b['lines']})")
    return out


def state_violations(app: App) -> list[str]:
    """Rule 1: history starts NULL -> pending|held, every step is in TRANSITIONS, the chain is
    continuous and ends at the current status; version == status-change rows (edit rows,
    from == to, are skipped); expires_at is set exactly while pending/held."""
    out: list[str] = []
    hist: dict[str, list[tuple[str | None, str]]] = defaultdict(list)
    for h in app.db.query("SELECT booking_id, from_status, to_status FROM booking_history ORDER BY id"):
        if h["from_status"] != h["to_status"]:  # from == to: an edit, not a transition
            hist[h["booking_id"]].append((h["from_status"], h["to_status"]))
    for b in app.db.query("SELECT id, status, version, expires_at FROM bookings ORDER BY id"):
        steps = hist.get(b["id"], [])
        if not steps:
            out.append(f"{b['id']}: no history")
            continue
        first_from, first_to = steps[0]
        if first_from is not None or BookingStatus(first_to) not in INITIAL:
            out.append(f"{b['id']}: first step {first_from} -> {first_to}")
        for (_, prev_to), (frm, to) in zip(steps, steps[1:]):
            if frm != prev_to:
                out.append(f"{b['id']}: history gap {prev_to} then {frm} -> {to}")
            elif BookingStatus(to) not in TRANSITIONS[BookingStatus(frm)]:
                out.append(f"{b['id']}: illegal {frm} -> {to}")
        if steps[-1][1] != b["status"]:
            out.append(f"{b['id']}: status {b['status']} but history ends at {steps[-1][1]}")
        if b["version"] != len(steps):
            out.append(f"{b['id']}: version {b['version']} != {len(steps)} history rows")
        if (b["expires_at"] is not None) != (b["status"] in ("pending", "held")):
            out.append(f"{b['id']}: expires_at {b['expires_at']} with status {b['status']}")
    return out


def money_violations(app: App) -> list[str]:
    """Rules 3-4: payments.ledger.check_invariant agrees; the gateway took money at most once
    per key; the ledger never records more than the gateway accepted for a key."""
    from roombook.payments.ledger import check_invariant

    out = [f"ledger.check_invariant: {m}" for m in check_invariant(app)]
    gw = app.gateway
    for key in {r.key for r in getattr(gw, "accepted", [])}:
        if (n := sum(1 for r in gw.accepted if r.key == key)) > 1:
            out.append(f"gateway: key {key} moved money {n} times")
    for row in app.db.query("SELECT kind, payment_key, amount FROM ledger"):
        moved = [r for r in getattr(gw, "accepted", []) if r.key == row["payment_key"] and r.kind == row["kind"]]
        if hasattr(gw, "accepted") and not moved:
            out.append(f"ledger {row['kind']} {row['payment_key']}: no money moved at the gateway")
    return out


# booking mail template -> history rows (from, to) that send it; None = any from.
_MAIL_STEPS = {"booking_held": ("pending", "held"), "booking_confirmed": (None, "confirmed"),
               "booking_cancelled": (None, "cancelled"), "booking_expired": (None, "expired"),
               "booking_no_show": (None, "no_show")}


def mail_violations(app: App) -> list[str]:
    """One mail per event: per booking, created == 1, each step mail == its history rows,
    booking_edited == edit rows (from == to), payment_refunded == ledger refund rows."""
    out: list[str] = []
    sent: dict[tuple[str, str], int] = defaultdict(int)
    for m in app.db.query("SELECT booking_id, template FROM outbox WHERE booking_id IS NOT NULL"):
        sent[(m["booking_id"], m["template"])] += 1
    steps: dict[str, list[tuple[str | None, str]]] = defaultdict(list)
    for h in app.db.query("SELECT booking_id, from_status, to_status FROM booking_history ORDER BY id"):
        steps[h["booking_id"]].append((h["from_status"], h["to_status"]))
    refunds = {r["booking_id"]: r["n"] for r in
               app.db.query("SELECT booking_id, COUNT(*) AS n FROM ledger WHERE kind = 'refund' GROUP BY booking_id")}
    for bid, rows in steps.items():
        want = {"booking_created": 1, "booking_edited": sum(1 for f, t in rows if f == t),
                "payment_refunded": refunds.get(bid, 0)}
        for tpl, (frm, to) in _MAIL_STEPS.items():
            want[tpl] = sum(1 for f, t in rows if t == to and f != t and (frm is None or f == frm))
        for tpl, n in want.items():
            got = sent.get((bid, tpl), 0)
            if got > n:
                out.append(f"{bid}: duplicate mail {tpl} ({got} sent, {n} events)")
            elif got < n:
                out.append(f"{bid}: missing mail {tpl} ({got} sent, {n} events)")
    return out


def all_violations(app: App) -> list[str]:
    return (overlap_violations(app) + ledger_violations(app) + state_violations(app)
            + money_violations(app) + mail_violations(app))


@pytest.fixture
def invariants() -> SimpleNamespace:
    return SimpleNamespace(overlap=overlap_violations, ledger=ledger_violations, state=state_violations,
                           money=money_violations, mail=mail_violations, all=all_violations)


@pytest.fixture
def check_invariants() -> Callable[[App], list[str]]:
    return all_violations
