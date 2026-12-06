"""Talk to the gateway safely. Never called inside a DB transaction: charge_once and
refund_once raise RuntimeError when app.db.in_tx (so do pay.pay and refunds.settle, which
call them). An event handler must use app.db.after_commit() instead."""

from __future__ import annotations

import logging
from collections.abc import Callable

from roombook.core.errors import GatewayDeclined, GatewayTimeout, PaymentDeclined, PaymentPending
from roombook.core.registry import App
from roombook.payments.gateway import GatewayResult

log = logging.getLogger(__name__)


def charge_once(app: App, key: str, amount: int) -> GatewayResult:
    """Charge `key` at most once, even across timeouts and repeated requests:
    lookup(key) first; if found, return it. Else charge; on GatewayTimeout, lookup(key)
    again, and only if still missing charge again, up to payments.max_attempts calls.
    Raises PaymentDeclined, or PaymentPending if the outcome is still unknown. Any other
    exception from the gateway (a dropped connection, a bug in an adapter) is also an unknown
    outcome: it becomes PaymentPending, so pay() records the intent as "unknown" and
    reconcile_unknown() can settle it, instead of a 500 with the intent stuck on "started"."""
    return _once(app, key, lambda: app.gateway.charge(key, amount))


def refund_once(app: App, key: str, charge_ref: str, amount: int) -> GatewayResult:
    """Same contract as charge_once, for refunds."""
    return _once(app, key, lambda: app.gateway.refund(key, charge_ref, amount))


def _once(app: App, key: str, call: Callable[[], GatewayResult]) -> GatewayResult:
    if app.db.in_tx:
        raise RuntimeError("the payment gateway must not be called inside a transaction")
    try:
        found = app.gateway.lookup(key)
        if found is not None:
            return found
        for _ in range(max(1, int(app.config.get("payments.max_attempts")))):
            try:
                return call()
            except GatewayDeclined as exc:
                raise PaymentDeclined(str(exc)) from exc
            except GatewayTimeout:
                # The bank may have taken the money: look before trying again.
                found = app.gateway.lookup(key)
                if found is not None:
                    return found
    except PaymentDeclined:
        raise
    except Exception as exc:  # noqa: BLE001 - the gateway's outcome is unknown, not a crash
        log.warning("gateway call for %s failed unexpectedly", key, exc_info=True)
        raise PaymentPending(f"outcome of {key} is unknown ({type(exc).__name__})") from exc
    raise PaymentPending(f"outcome of {key} is unknown")
