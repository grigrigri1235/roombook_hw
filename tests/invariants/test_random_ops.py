"""Seeded random ops over HTTP; every invariant (conftest.all_violations) checked after each op.

Ops: sign-up, search, book, pay (scripted gateway decline / timeout / lost answer, double
click), cancel, edit, approve / reject, closure, check-in, clock + tick.
Small by default. ROOMBOOK_INVARIANT_OPS=N raises the op count; ROOMBOOK_INVARIANT_SEED=N
runs only that seed (repro). Every failure message carries the repro command.
"""

from __future__ import annotations

import os
import random
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from roombook.core.registry import App
from roombook.web.testclient import Client

OPS = int(os.environ.get("ROOMBOOK_INVARIANT_OPS", "200"))
SEEDS = [int(os.environ["ROOMBOOK_INVARIANT_SEED"])] if os.environ.get("ROOMBOOK_INVARIANT_SEED") else [1, 2, 3]
ROOMS = ["A101", "A102", "B110", "C021"]  # 15- and 30-minute buffers; B110/C021 need approval for students
WEIGHTS = {"signup": 1, "search": 1, "book": 7, "pay": 5, "cancel": 2, "edit": 2, "review": 2,
           "closure": 1, "checkin": 2, "clock": 3}
OK = {  # HTTP statuses each op may answer (never 500)
    "book": {201, 400, 403, 404, 409}, "pay": {200, 402, 409, 504}, "cancel": {200, 403, 404, 409},
    "edit": {200, 400, 403, 409}, "review": {200, 403, 409}, "closure": {201, 400},
    "checkin": {200, 400, 409}, "signup": {201}, "search": {200}, "clock": {0, 200},
}


def _api(dt: datetime) -> tuple[str, str]:
    return dt.strftime("%d/%m/%Y"), dt.strftime("%H:%M")


class Run:
    """One seeded run: people, the ops, and the outcome histogram."""

    def __init__(self, seed: int, app: App, client: Client, admin_token: str,
                 make_user: Callable[..., tuple[dict[str, Any], str]]) -> None:
        self.rng, self.app, self.client, self.admin = random.Random(seed), app, client, admin_token
        self.make_user = make_user
        made = [make_user() for _ in range(3)] + [make_user("staff")]
        self.token_of = {u["id"]: t for u, t in made}
        self.staff = [made[-1][1], admin_token]
        self.people = [t for _, t in made] + [admin_token]
        self.seen: Counter[str] = Counter()

    def pick(self, status: str) -> Any:
        rows = self.app.db.query("SELECT * FROM bookings WHERE status = ? ORDER BY id", (status,))
        return self.rng.choice(rows) if rows else None

    def owner(self, row: Any) -> str:
        return self.token_of.get(row["user_id"], self.admin)

    def slot(self) -> dict[str, str]:
        now, rng = self.app.clock.now(), self.rng
        day = (now + timedelta(days=rng.choice([0, 0, 1, 2]))).replace(hour=8, minute=0, second=0, microsecond=0)
        if day.date() == now.date():
            day = max(day, now.replace(second=0, microsecond=0) + timedelta(minutes=15 - now.minute % 15))
            if day.date() != now.date() or day.hour * 60 + day.minute > 21 * 60 + 30:  # today is over
                day = (now + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
        start = min(day + timedelta(minutes=15 * rng.randrange(0, 40)), day.replace(hour=21, minute=30))
        end = min(start + timedelta(minutes=rng.choice([30, 45, 60, 90, 120])), start.replace(hour=22, minute=0))
        (d, s), (_, e) = _api(start), _api(end)
        return {"date": d, "start": s, "end": e}

    # ---- ops: each returns the HTTP status (0 = no request made, None = nothing to do)
    def signup(self) -> int:
        user, token = self.make_user()
        self.token_of[user["id"]] = token
        self.people.append(token)
        return 201

    def search(self) -> int:
        q = self.slot()
        a = self.client.get("/rooms", **q).status
        b = self.client.get(f"/rooms/{self.rng.choice(ROOMS)}/availability", date=q["date"]).status
        return a if a != 200 else b

    def book(self) -> int:
        body = {"room_id": self.rng.choice(ROOMS), **self.slot()}
        return self.client.post("/bookings", body, token=self.rng.choice(self.people)).status

    def pay(self) -> int | None:
        row = self.pick("held")
        if row is None:
            return None
        if self.rng.random() < 0.35:
            self.app.gateway.fail_next(self.rng.choice(["decline", "timeout", "timeout_after_accept"]), self.rng.choice([1, 1, 2]))
        status = self.client.post(f"/bookings/{row['id']}/pay", token=self.owner(row)).status
        if self.rng.random() < 0.25:  # double click / retry after an error
            status = self.client.post(f"/bookings/{row['id']}/pay", token=self.owner(row)).status
        return status

    def cancel(self) -> int | None:
        row = self.pick(self.rng.choice(["pending", "held", "confirmed", "confirmed"]))
        if row is None:
            return None
        who = self.owner(row) if self.rng.random() < 0.6 else self.rng.choice(self.people)
        return self.client.post(f"/bookings/{row['id']}/cancel", {"reason": "random"}, token=who).status

    def edit(self) -> int | None:
        row = self.pick(self.rng.choice(["pending", "held", "confirmed"]))
        if row is None:
            return None
        body: dict[str, str] = self.slot() if self.rng.random() < 0.7 else {}
        if not body or self.rng.random() < 0.3:
            body["room_id"] = self.rng.choice(ROOMS)
        who = self.owner(row) if self.rng.random() < 0.7 else self.rng.choice(self.staff)
        return self.client.request("PATCH", f"/bookings/{row['id']}", json_body=body, token=who).status

    def review(self) -> int | None:
        row = self.pick("pending")
        if row is None:
            return None
        if self.rng.random() < 0.7:
            return self.client.post(f"/bookings/{row['id']}/approve", token=self.rng.choice(self.staff)).status
        return self.client.post(f"/bookings/{row['id']}/reject", {"reason": "no"}, token=self.rng.choice(self.staff)).status

    def closure(self) -> int:
        room = None if self.rng.random() < 0.15 else self.rng.choice(ROOMS)
        body = {"room_id": room, "reason": "maintenance", **self.slot()}
        return self.client.post("/closures", body, token=self.rng.choice(self.staff)).status

    def checkin(self) -> int | None:
        row = self.pick("confirmed")
        if row is None:
            return None
        early = datetime.fromisoformat(row["start"]) - timedelta(minutes=10)
        if early > self.app.clock.now() and self.rng.random() < 0.7:  # jump into the check-in window
            self.app.clock.advance(seconds=int((early - self.app.clock.now()).total_seconds()))
        return self.client.post(f"/bookings/{row['id']}/checkin", token=self.owner(row)).status

    def clock(self) -> int:
        self.app.clock.advance(minutes=self.rng.choice([5, 15, 20, 60, 240, 24 * 60]))
        if self.rng.random() < 0.5:
            return self.client.post("/admin/tick", token=self.admin).status
        self.app.tick()
        return 0


@pytest.mark.parametrize("seed", SEEDS)
def test_random_ops_keep_invariants(
    seed: int, app: App, client: Client, admin_token: str,
    make_user: Callable[..., tuple[dict[str, Any], str]], invariants: SimpleNamespace,
) -> None:
    run = Run(seed, app, client, admin_token, make_user)
    repro = f"repro: ROOMBOOK_INVARIANT_SEED={seed} ROOMBOOK_INVARIANT_OPS={OPS} pytest tests/invariants/test_random_ops.py"
    names, weights = list(WEIGHTS), list(WEIGHTS.values())
    for i in range(OPS):
        op = run.rng.choices(names, weights)[0]
        status = getattr(run, op)()
        if status is None:
            continue
        run.seen[f"{op}:{status}"] += 1
        assert status in OK[op], f"seed {seed} op {i} {op}: HTTP {status}\n{repro}"
        broken = invariants.all(app)
        assert broken == [], f"seed {seed} op {i} {op}:{status}: {broken}\n{dict(run.seen)}\n{repro}"
    if OPS >= 150:  # the run must reach money and the system states, not only bookings (any seed)
        reached = {r["to_status"] for r in app.db.query("SELECT DISTINCT to_status FROM booking_history")}
        assert run.seen["book:201"] and run.seen["pay:200"], f"seed {seed}: {dict(run.seen)}"
        assert "confirmed" in reached and len(reached) >= 4, f"seed {seed}: reached {reached}"
