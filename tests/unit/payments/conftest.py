"""Fakes for payments-core tests: the ledger and refunds (payments-ledger, built in parallel)
are replaced by tiny in-memory versions that follow the frozen API."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import pytest

from roombook.bookings import lifecycle
from roombook.core.models import Booking, Role, User
from roombook.core.registry import App
from roombook.payments import idempotency, ledger, refunds
from roombook.users import accounts


@dataclass
class FakeLedger:
    app: App
    charges: dict[str, int] = field(default_factory=dict)  # payment_key -> amount
    refund_opens: list[str] = field(default_factory=list)  # booking ids
    fail_charge: bool = False

    def record_charge(self, app: App, *, booking_id: str, amount: int, payment_key: str) -> object:
        if self.fail_charge:
            raise ValueError("ledger down")
        self.charges.setdefault(payment_key, amount)
        return object()

    def open_refund(self, app: App, booking_id: str) -> str | None:
        assert app.db.in_tx, "open_refund runs inside the caller's tx"
        self.refund_opens.append(booking_id)
        return f"refund-{booking_id}"


@pytest.fixture
def fake_ledger(app: App, monkeypatch: pytest.MonkeyPatch) -> FakeLedger:
    fake = FakeLedger(app)
    monkeypatch.setattr(ledger, "record_charge", fake.record_charge)
    monkeypatch.setattr(refunds, "open_refund", fake.open_refund)
    monkeypatch.setattr(refunds, "on_cancelled", lambda app, event: None)
    monkeypatch.setattr(refunds, "settle_open", lambda app: 0)
    return fake


@pytest.fixture
def mk_user(app: App) -> Callable[..., User]:
    def _mk(role: Role = Role.STUDENT) -> User:
        n = len(app.db.query("SELECT id FROM users"))
        return accounts.create_user(app, email=f"p{n}@campus.example", name=f"P{n}", role=role,
                                    by=accounts.ensure_admin(app))[0]

    return _mk


@pytest.fixture
def held(app: App, mk_user: Callable[..., User]) -> tuple[Booking, User]:
    user = mk_user()
    b = lifecycle.create(app, user=user, room_id="A101", start=datetime(2026, 3, 2, 9), end=datetime(2026, 3, 2, 10))
    return b, user


@pytest.fixture
def add_intent(app: App) -> Callable[..., str]:
    def _add(booking_id: str, *, amount: int = 1000, status: str = "unknown") -> str:
        key = idempotency.charge_key(booking_id)
        idempotency.begin(app, key=key, booking_id=booking_id, kind="charge", amount=amount)
        if status != "started":
            idempotency.finish(app, key, status=status)
        return key

    return _add
