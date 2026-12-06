"""Waitlist plugin. Spec: docs/spec_waitlist.md. The HTTP layer is given (routes.py);
you write logic.py (and any helper files, a migration, config.json)."""

from __future__ import annotations

from roombook.core.registry import App
from roombook.plugins.waitlist import routes


def register(app: App) -> None:
    # --- routes (given: do not change) ---
    app.routes.add("POST", "/waitlist", routes.join)
    app.routes.add("GET", "/waitlist", routes.list_line)
    app.routes.add("DELETE", "/waitlist/{id}", routes.leave)
    app.routes.add("POST", "/holds/{id}/confirm", routes.confirm)

    # --- add your event handlers / jobs here (app.events.on, app.events.declare, app.jobs.every) ---
