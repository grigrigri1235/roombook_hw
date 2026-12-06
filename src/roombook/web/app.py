"""create_app(): the one way to build the app (server, tests, demo, hidden tests)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from roombook.core import clock as clock_mod
from roombook.core.clock import Clock
from roombook.core.config import load_config
from roombook.core.registry import App
from roombook.payments.gateway import Gateway
from roombook.storage.db import Database
from roombook.storage.migrate import CORE_DIR, migrate


def create_app(
    db_path: str | Path,
    clock: Clock,
    gateway: Gateway,
    plugins: list[str] | None = None,
    *,
    config: dict[str, Any] | None = None,
) -> App:
    """Build a ready app. Steps, in this order:
    1. core.clock.install(clock); cfg = load_config(config); db = Database(db_path)
    2. migrate(db, "core", CORE_DIR); app = App(config=cfg, clock=clock, gateway=gateway, db=db)
    3. core wiring, each under app.owner_scope("<domain>") so report() names the domain
       (bookings, payments, notify, jobs, users, web, legacy): price_rules.register,
       payments.register, notify.register, jobs.register, users.accounts.ensure_admin,
       web.api.register_core_routes, legacy.v1.register
    4. plugins.loader.load_plugins(app, plugins): None = names in config/plugins.txt,
       a list = exactly those (plugins=[] loads none)
    Startup errors (duplicate route or job, unknown event, bad plugin) raise StartupError;
    create_app closes the db before re-raising.
    """
    from roombook import jobs, notify, payments
    from roombook.bookings import price_rules
    from roombook.legacy import v1
    from roombook.plugins.loader import load_plugins
    from roombook.users import accounts
    from roombook.web import api

    clock_mod.install(clock)
    cfg = load_config(config)
    db = Database(db_path)
    try:
        migrate(db, "core", CORE_DIR)
        app = App(config=cfg, clock=clock, gateway=gateway, db=db)
        wiring: list[tuple[str, Callable[[App], object]]] = [
            ("bookings", price_rules.register),
            ("payments", payments.register),
            ("notify", notify.register),
            ("jobs", jobs.register),
            ("users", accounts.ensure_admin),
            ("web", api.register_core_routes),
            ("legacy", v1.register),
        ]
        for owner, fn in wiring:
            with app.owner_scope(owner):
                fn(app)
        load_plugins(app, plugins)
    except BaseException:
        db.close()
        raise
    return app
