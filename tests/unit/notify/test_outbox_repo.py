"""storage.repos.outbox on a bare migrated database: row <-> Mail round trip."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pytest

from roombook.core import clock
from roombook.core.clock import FakeClock
from roombook.core.models import Mail
from roombook.storage.db import Database
from roombook.storage.migrate import CORE_DIR, migrate
from roombook.storage.repos import outbox

T0 = datetime(2026, 3, 2, 7, 0)


@pytest.fixture
def db() -> Iterator[Database]:
    clock.install(FakeClock(T0))
    database = Database(":memory:")
    migrate(database, "core", CORE_DIR)
    yield database
    database.close()


def mail(n: int, to: str = "a@x.example", subject: str = "s", booking_id: str | None = None) -> Mail:
    return Mail(f"m_{n:06d}", to, subject, "body", "t", booking_id, T0, None)


def test_round_trip_and_mapping_of_to(db: Database) -> None:
    m = outbox.insert(db, mail(1, booking_id="bk_1"))
    assert outbox.get(db, "m_000001") == m
    assert db.query_one("SELECT to_addr FROM outbox")["to_addr"] == "a@x.example"
    assert outbox.get(db, "nope") is None


def test_find_filters_including_subject(db: Database) -> None:
    for m in (mail(1, subject="x"), mail(2, to="b@x.example", subject="y"), mail(3, subject="y")):
        outbox.insert(db, m)
    assert [m.id for m in outbox.find(db, subject="y")] == ["m_000002", "m_000003"]
    assert [m.id for m in outbox.find(db, to="a@x.example", subject="y")] == ["m_000003"]
    assert len(outbox.find(db)) == 3


def test_mark_sent_keeps_first_time(db: Database) -> None:
    outbox.insert(db, mail(1))
    outbox.mark_sent(db, "m_000001", T0)
    outbox.mark_sent(db, "m_000001", datetime(2026, 3, 3))
    got = outbox.get(db, "m_000001")
    assert got is not None and got.sent_at == T0
