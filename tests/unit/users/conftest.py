"""Shared fixture for users tests: a bare App (no create_app; users sits below web)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from roombook.core import clock as clock_mod
from roombook.core.clock import FakeClock
from roombook.core.config import load_config
from roombook.core.registry import App
from roombook.payments.gateway import FakeGateway
from roombook.storage.db import Database
from roombook.storage.migrate import CORE_DIR, migrate


@pytest.fixture
def app(clock: FakeClock, gateway: FakeGateway) -> Iterator[App]:
    clock_mod.install(clock)
    db = Database(":memory:")
    migrate(db, "core", CORE_DIR)
    application = App(config=load_config(), clock=clock, gateway=gateway, db=db)
    yield application
    application.close()
