"""Payments: gateway (fake), pay, retry, idempotency, ledger, refunds.

Rule: the gateway is never called inside a DB transaction (a rollback cannot undo it).
"""

from __future__ import annotations

from roombook.core.events import Event
from roombook.core.registry import App


def register(app: App) -> None:
    """Subscribe refunds.on_cancelled to booking.cancelled (order=10) and add the job
    "retry_refunds" (every jobs.retry_refunds minutes) -> refunds.settle_open, then
    pay.reconcile_unknown. settle_open never raises (settle never raises), so
    reconcile_unknown always runs in the same tick."""
    from roombook.payments import pay, refunds

    def on_cancelled(event: Event) -> None:
        refunds.on_cancelled(app, event)

    app.events.on("booking.cancelled", on_cancelled, order=10)

    def retry_refunds(app: App) -> None:
        refunds.settle_open(app)
        pay.reconcile_unknown(app)

    app.jobs.every("retry_refunds", int(app.config.get("jobs.retry_refunds")), retry_refunds)
