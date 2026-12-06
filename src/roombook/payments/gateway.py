"""The card gateway interface and the in-memory FakeGateway used in tests and demos.

The fake behaves like a real bank: it does NOT deduplicate by key. Charging the same
key twice charges twice. Callers stay idempotent by asking lookup(key) after a timeout.
FakeGateway.refund does not check charge_ref (any value is accepted); callers still pass
the charge intent's gateway_ref.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from roombook.core.errors import GatewayDeclined, GatewayTimeout

Outcome = Literal["ok", "decline", "timeout", "timeout_after_accept"]


@dataclass(frozen=True)
class GatewayResult:
    ref: str  # gateway reference, e.g. "ch_0001" / "rf_0001"
    key: str
    amount: int
    kind: str  # "charge" | "refund"


@dataclass(frozen=True)
class GatewayCall:
    op: str  # "charge" | "refund" | "lookup"
    key: str
    amount: int
    outcome: str  # "ok", "decline", "timeout", "timeout_after_accept", "found", "missing"


class Gateway(Protocol):
    def charge(self, key: str, amount: int) -> GatewayResult: ...
    def refund(self, key: str, charge_ref: str, amount: int) -> GatewayResult: ...
    def lookup(self, key: str) -> GatewayResult | None: ...


@dataclass
class FakeGateway:
    log: list[GatewayCall] = field(default_factory=list)  # every call, in order
    accepted: list[GatewayResult] = field(default_factory=list)  # money that really moved
    _script: list[Outcome] = field(default_factory=list)

    def fail_next(self, outcome: Outcome, times: int = 1) -> None:
        """Script the next `times` charge/refund calls. 'timeout_after_accept' = the bank
        took the money but the answer was lost."""
        self._script.extend([outcome] * times)

    def _call(self, kind: str, key: str, amount: int) -> GatewayResult:
        outcome: Outcome = self._script.pop(0) if self._script else "ok"
        self.log.append(GatewayCall(kind, key, amount, outcome))
        if amount <= 0 or outcome == "decline":
            raise GatewayDeclined(f"{kind} {key} declined")
        if outcome == "timeout":
            raise GatewayTimeout(f"{kind} {key}: no answer")
        prefix = "ch" if kind == "charge" else "rf"
        result = GatewayResult(f"{prefix}_{len(self.accepted) + 1:04d}", key, amount, kind)
        self.accepted.append(result)
        if outcome == "timeout_after_accept":
            raise GatewayTimeout(f"{kind} {key}: accepted, answer lost")
        return result

    def charge(self, key: str, amount: int) -> GatewayResult:
        return self._call("charge", key, amount)

    def refund(self, key: str, charge_ref: str, amount: int) -> GatewayResult:
        return self._call("refund", key, amount)

    def lookup(self, key: str) -> GatewayResult | None:
        found = next((r for r in self.accepted if r.key == key), None)
        self.log.append(GatewayCall("lookup", key, 0, "found" if found else "missing"))
        return found

    def charged_total(self) -> int:
        return sum(r.amount for r in self.accepted if r.kind == "charge")

    def refunded_total(self) -> int:
        return sum(r.amount for r in self.accepted if r.kind == "refund")

    def charges_for(self, key: str) -> int:
        """How many times money was taken for this key (must stay <= 1)."""
        return sum(1 for r in self.accepted if r.key == key and r.kind == "charge")
