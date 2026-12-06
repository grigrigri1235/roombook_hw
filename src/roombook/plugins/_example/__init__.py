"""Example plugin: writes one audit line per cancelled booking (table example_audit,
from its own migration) and serves them at GET /example/audit (staff)."""

from __future__ import annotations

from datetime import timedelta

from roombook.core import clock
from roombook.core.events import Event
from roombook.core.registry import App, Request, Response
from roombook.web import params


def register(app: App) -> None:
    """app.events.on("booking.cancelled", <insert audit row>, order=100);
    app.routes.add("GET", "/example/audit", <list rows>, auth="staff").
    Shows app.plugin_state (a per-App counter) and web.params.page (?limit&offset)."""
    state = app.plugin_state("_example")
    state["cancelled"] = 0

    def on_cancelled(event: Event) -> None:
        p = event.payload
        state["cancelled"] += 1  # in memory, this App only; a rollback does not undo it
        line = f"{p['booking_id']} {p['from_status']} -> cancelled by {p['by_user_id'] or 'system'}: {p['reason']}"
        # Runs inside the cancel's transaction: if this insert fails, the cancel is undone too.
        app.db.execute(
            "INSERT INTO example_audit (booking_id, line, at) VALUES (?, ?, ?)",
            (p["booking_id"], line, clock.now().isoformat()),
        )

    def list_audit(req: Request) -> Response:
        rows = req.app.db.query("SELECT booking_id, line, at FROM example_audit ORDER BY id")
        return params.page(req, rows, dict)  # 400 invalid on a bad ?limit; X-Total-Count header

    app.events.on("booking.cancelled", on_cancelled, order=100)
    app.routes.add("GET", "/example/audit", list_audit, auth="staff")


def demo(app: App) -> None:
    """Create a user, book, cancel, print the audit line."""
    from roombook.bookings import lifecycle
    from roombook.core.models import BookingStatus
    from roombook.users import accounts

    user, _ = accounts.create_user(app, email="demo.example@campus.example", name="Demo")
    day = (clock.now() + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    booking = lifecycle.create(app, user=user, room_id="A101", start=day, end=day + timedelta(hours=1))
    lifecycle.transition(app, booking.id, BookingStatus.CANCELLED, by=user, reason="demo")
    for row in app.db.query("SELECT line FROM example_audit WHERE booking_id = ?", (booking.id,)):
        print(row["line"])
