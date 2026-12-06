"""Every expected failure is a RoombookError. web/errors.py turns it into
HTTP `status` with body {"error": {"code": code, "message": str(exc)}}."""

from __future__ import annotations


class RoombookError(Exception):
    status = 400
    code = "bad_request"


class ValidationError(RoombookError):
    code = "invalid"


class NotFound(RoombookError):
    status, code = 404, "not_found"


class AuthRequired(RoombookError):
    status, code = 401, "auth_required"


class Forbidden(RoombookError):
    status, code = 403, "forbidden"


class PolicyDenied(Forbidden):
    """A policy check said no. `reasons` lists every failed check."""

    code = "policy_denied"

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


class QuotaExceeded(PolicyDenied):
    code = "quota_exceeded"


class Conflict(RoombookError):
    status, code = 409, "conflict"


class SlotTaken(Conflict):
    """Overlaps a live booking (cleaning buffer included) or a closure."""

    code = "slot_taken"


class InvalidTransition(Conflict):
    code = "invalid_transition"


class MethodNotAllowed(RoombookError):
    """The path exists but not for this HTTP method."""

    status, code = 405, "method_not_allowed"


class PaymentDeclined(RoombookError):
    status, code = 402, "payment_declined"


class PaymentPending(RoombookError):
    """Gateway outcome unknown after all attempts. Retrying the same request is safe."""

    status, code = 504, "payment_pending"


# Gateway-level signals (raised by Gateway.charge/refund, handled in payments/).
class GatewayTimeout(Exception):
    """No answer in time. The gateway may or may not have accepted the call."""


class GatewayDeclined(Exception):
    """The gateway refused the call. Nothing was charged."""


# Startup errors: raised by create_app / registration, never caught.
class StartupError(Exception):
    pass


class DuplicateRouteError(StartupError):
    pass


class DuplicateJobError(StartupError):
    pass


class UnknownNameError(StartupError):
    """Event or hook chain name that was never declared (usually a typo)."""


class PluginError(StartupError):
    pass
