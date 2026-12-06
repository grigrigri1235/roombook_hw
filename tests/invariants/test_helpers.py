"""The invariant helpers hold on real runs and fire on broken rows (raw INSERTs only)."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from roombook.core.registry import App
from roombook.web.testclient import Client

COLS = "id, room_id, user_id, start, end, status, price, created_at, updated_at, expires_at, version"


def _raw_booking(app: App, bid: str, user_id: str, start: str, end: str, status: str, *,
                 price: int = 0, version: int = 1, expires: str | None = None, history: list[tuple[Any, str]] = ()) -> None:
    with app.db.tx():
        app.db.execute(f"INSERT INTO bookings ({COLS}) VALUES (?, 'A101', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (bid, user_id, start, end, status, price, start, start, expires, version))
        for frm, to in history:
            app.db.execute("INSERT INTO booking_history (booking_id, from_status, to_status, at) VALUES (?, ?, ?, ?)",
                           (bid, frm, to, start))


def test_clean_run_has_no_violations(
    client: Client, app: App, book: Callable[..., dict[str, Any]],
    make_user: Callable[..., tuple[dict[str, Any], str]], invariants: SimpleNamespace,
) -> None:
    _, token = make_user()
    b = book(client, token)
    book(client, token, start="10:15", end="11:00")
    client.post(f"/bookings/{b['id']}/cancel", token=token)
    assert invariants.all(app) == []


def test_overlap_helper_fires(app: App, make_user: Callable[..., tuple[dict[str, Any], str]],
                              invariants: SimpleNamespace) -> None:
    user, _ = make_user()
    hist = [(None, "held")]
    _raw_booking(app, "bk_x1", user["id"], "2026-03-02T09:00:00", "2026-03-02T10:00:00", "held",
                 expires="2026-03-02T07:15:00", history=hist)
    _raw_booking(app, "bk_x2", user["id"], "2026-03-02T10:00:00", "2026-03-02T11:00:00", "held",
                 expires="2026-03-02T07:15:00", history=hist)  # inside bk_x1's 15-min buffer
    _raw_booking(app, "bk_x3", user["id"], "2026-03-02T21:30:00", "2026-03-02T22:10:00", "cancelled",
                 version=2, history=[*hist, ("held", "cancelled")])
    msgs = invariants.overlap(app)
    assert any("bk_x1 and bk_x2 clash" in m for m in msgs)
    assert any("bk_x3: off the" in m for m in msgs) and any("bk_x3: outside opening" in m for m in msgs)
    assert invariants.state(app) == []


def test_ledger_helper_fires(app: App, make_user: Callable[..., tuple[dict[str, Any], str]],
                             invariants: SimpleNamespace) -> None:
    user, _ = make_user()
    _raw_booking(app, "bk_l1", user["id"], "2026-03-02T09:00:00", "2026-03-02T10:00:00", "held",
                 expires="2026-03-02T07:15:00", history=[(None, "held")])
    with app.db.tx():
        app.db.execute("INSERT INTO ledger VALUES ('le_1', 'bk_l1', 'charge', 1000, 'charge-bk_l1', '2026-03-02T07:00:00')")
    msgs = invariants.ledger(app)
    assert any("bk_l1 (held): charges - refunds = 1000, want 0" in m for m in msgs)


def test_state_helper_fires(app: App, make_user: Callable[..., tuple[dict[str, Any], str]],
                            invariants: SimpleNamespace) -> None:
    user, _ = make_user()
    _raw_booking(app, "bk_s1", user["id"], "2026-03-02T09:00:00", "2026-03-02T10:00:00", "completed",
                 version=2, history=[(None, "held"), ("held", "completed")])  # held -> completed is illegal
    _raw_booking(app, "bk_s2", user["id"], "2026-03-02T12:00:00", "2026-03-02T13:00:00", "cancelled",
                 version=1, expires="2026-03-02T07:15:00")  # no history at all
    msgs = invariants.state(app)
    assert any("bk_s1: illegal held -> completed" in m for m in msgs)
    assert any("bk_s2: no history" in m for m in msgs)


def test_money_and_mail_helpers_fire(
    client: Client, app: App, book: Callable[..., dict[str, Any]],
    make_user: Callable[..., tuple[dict[str, Any], str]], invariants: SimpleNamespace,
) -> None:
    _, token = make_user()
    b = book(client, token)
    assert client.post(f"/bookings/{b['id']}/pay", token=token).status == 200
    assert invariants.money(app) == [] and invariants.mail(app) == []
    app.gateway.charge(f"charge-{b['id']}", 1000)  # the bank took the money a second time
    with app.db.tx():
        app.db.execute("INSERT INTO outbox (id, to_addr, subject, body, template, booking_id, created_at) "
                       "SELECT 'm_dup', to_addr, subject, body, template, booking_id, created_at FROM outbox "
                       "WHERE template = 'booking_confirmed'")
    assert any("moved money 2 times" in m for m in invariants.money(app))
    assert any("duplicate mail booking_confirmed" in m for m in invariants.mail(app))
