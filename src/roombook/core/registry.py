"""The App object and its registries: routes, hook chains, nav, jobs (events: core/events.py).

Core domains and plugins extend the app the same way, from a `register(app)` function.
While a plugin registers, App.owner_scope(name) tags everything it adds with its name,
so App.report() (and `python -m roombook.plugins --list`) can show who runs what, in order.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from roombook.core.errors import DuplicateJobError, DuplicateRouteError, StartupError, UnknownNameError
from roombook.core.events import EventBus

if TYPE_CHECKING:
    from roombook.core.config import Config
    from roombook.core.clock import Clock
    from roombook.core.models import User
    from roombook.payments.gateway import Gateway
    from roombook.storage.db import Database

Auth = Literal["none", "user", "staff", "admin"]  # staff = staff or admin


@dataclass
class _Scope:
    owner: str = "core"


# ---------------------------------------------------------------- HTTP contract
@dataclass
class Request:
    app: App
    method: str
    path: str
    params: dict[str, str]  # from {name} segments of the route path
    query: dict[str, str]  # last value wins
    body: Any  # parsed JSON, or None
    headers: dict[str, str]  # lower-case names
    user: User | None  # resolved from "Authorization: Bearer <token>"


@dataclass
class Response:
    status: int = 200
    body: Any = None  # JSON-able (dict/list/str/int/None) unless raw is set
    headers: dict[str, str] = field(default_factory=dict)
    raw: bytes | None = None  # static files; content-type then comes from headers

    def encode(self) -> bytes:
        if self.raw is not None:
            return self.raw
        return json.dumps(self.body, ensure_ascii=False).encode("utf-8")


Handler = Callable[[Request], "Response | dict[str, Any] | list[Any] | None"]


@dataclass(frozen=True)
class Route:
    method: str
    path: str  # "/bookings/{id}/pay"
    handler: Handler
    auth: Auth
    owner: str

    def match(self, method: str, path: str) -> dict[str, str] | None:
        if method != self.method:
            return None
        want, got = self.path.strip("/").split("/"), path.strip("/").split("/")
        if len(want) != len(got):
            return None
        params: dict[str, str] = {}
        for w, g in zip(want, got):
            if w.startswith("{") and w.endswith("}"):
                if not g:
                    return None
                params[w[1:-1]] = g
            elif w != g:
                return None
        return params


class RouteTable:
    def __init__(self, scope: _Scope) -> None:
        self._scope = scope
        self.routes: list[Route] = []

    def add(self, method: str, path: str, handler: Handler, *, auth: Auth = "user") -> Route:
        """Register a route. Same method + same path shape twice = DuplicateRouteError."""
        method = method.upper()
        shape = _shape(path)
        for r in self.routes:
            if r.method == method and _shape(r.path) == shape:
                raise DuplicateRouteError(f"{method} {path} ({self._scope.owner}) clashes with {r.path} ({r.owner})")
        route = Route(method, path, handler, auth, self._scope.owner)
        self.routes.append(route)
        return route

    def match(self, method: str, path: str) -> tuple[Route, dict[str, str]] | None:
        """Literal segments beat {params}: fewer params wins."""
        hits = [(r, p) for r in self.routes if (p := r.match(method.upper(), path)) is not None]
        return min(hits, key=lambda h: len(h[1])) if hits else None

    def allowed_methods(self, path: str) -> list[str]:
        return sorted({r.method for r in self.routes if r.match(r.method, path) is not None})


def _shape(path: str) -> str:
    return "/".join("{}" if s.startswith("{") else s for s in path.strip("/").split("/"))


# ---------------------------------------------------------------- hook chains
# A hook is fn(value, ctx) -> value. run() threads value through the hooks by (order, seq).
CORE_CHAINS: dict[str, str] = {
    "pricing.lines": "value: list[PriceLine]; ctx: bookings.pricing.PriceContext. Core rules use order 100-900.",
    "policy.checks": "value: list[str] (denial reasons); ctx: bookings.policy.PolicyContext. Non-empty = denied.",
    "search.results": "value: list[Room]; ctx: rooms.search.SearchQuery. Filter or re-rank.",
}


@dataclass(frozen=True)
class Hook:
    chain: str
    fn: Callable[[Any, Any], Any]
    order: int
    owner: str
    seq: int


class HookChains:
    def __init__(self, scope: _Scope) -> None:
        self._scope = scope
        self.names: set[str] = set(CORE_CHAINS)
        self.hooks: list[Hook] = []

    def declare(self, chain: str) -> None:
        self.names.add(chain)

    def add(self, chain: str, fn: Callable[[Any, Any], Any], *, order: int) -> None:
        """order is required: it says where in the chain this hook runs."""
        if chain not in self.names:
            raise UnknownNameError(f"unknown hook chain {chain!r}")
        self.hooks.append(Hook(chain, fn, order, self._scope.owner, len(self.hooks)))

    def handlers(self, chain: str) -> list[Hook]:
        return sorted((h for h in self.hooks if h.chain == chain), key=lambda h: (h.order, h.seq))

    def run(self, chain: str, value: Any, ctx: Any) -> Any:
        if chain not in self.names:
            raise UnknownNameError(f"unknown hook chain {chain!r}")
        for hook in self.handlers(chain):
            value = hook.fn(value, ctx)
        return value


# ---------------------------------------------------------------- nav + jobs
@dataclass(frozen=True)
class NavItem:
    label: str
    href: str  # e.g. "/static/index.html#rooms" or a plugin page
    order: int
    owner: str
    role: str | None = None  # None = everyone; "user" | "staff" | "admin" = who sees it in /nav


class Nav:
    def __init__(self, scope: _Scope) -> None:
        self._scope = scope
        self.items: list[NavItem] = []

    def add(self, label: str, href: str, *, order: int = 100, role: str | None = None) -> None:
        if role not in (None, "user", "staff", "admin"):
            raise StartupError(f"nav role must be user, staff or admin, not {role!r}")
        self.items.append(NavItem(label, href, order, self._scope.owner, role))

    def ordered(self) -> list[NavItem]:
        return sorted(self.items, key=lambda i: i.order)


@dataclass
class Job:
    name: str
    minutes: int
    fn: Callable[[App], None]
    owner: str
    next_due: datetime | None = None  # None = due at the first tick


class JobTable:
    """Job registrations. jobs/scheduler.run_due() executes them on App.tick()."""

    def __init__(self, scope: _Scope) -> None:
        self._scope = scope
        self.jobs: dict[str, Job] = {}

    def every(self, name: str, minutes: int, fn: Callable[[App], None]) -> None:
        """Run fn(app) at most once per `minutes` of clock time. Jobs must be idempotent."""
        if name in self.jobs:
            raise DuplicateJobError(f"job {name!r} registered twice")
        self.jobs[name] = Job(name, minutes, fn, self._scope.owner)

    def due(self, now: datetime) -> list[Job]:
        return [j for j in self.jobs.values() if j.next_due is None or j.next_due <= now]

    def mark_ran(self, job: Job, now: datetime) -> None:
        job.next_due = now + timedelta(minutes=job.minutes)


# ---------------------------------------------------------------- the app
class App:
    """Built by roombook.web.app.create_app(). Also the WSGI callable."""

    def __init__(self, *, config: Config, clock: Clock, gateway: Gateway, db: Database) -> None:
        self.config = config
        self.clock = clock
        self.gateway = gateway
        self.db = db
        self._scope = _Scope()
        self.events = EventBus()
        self.routes = RouteTable(self._scope)
        self.hooks = HookChains(self._scope)
        self.nav = Nav(self._scope)
        self.jobs = JobTable(self._scope)
        self.plugins: list[str] = []  # loaded plugins, in load order
        self.startup_messages: list[str] = []
        self._plugin_state: dict[str, dict[str, Any]] = {}

    def plugin_state(self, name: str) -> dict[str, Any]:
        """A plugin's in-memory dict for this App only (counters, caches); not saved in the db."""
        return self._plugin_state.setdefault(name, {})

    @contextmanager
    def owner_scope(self, owner: str) -> Iterator[None]:
        old = self._scope.owner
        self._scope.owner = self.events.owner = owner
        try:
            yield
        finally:
            self._scope.owner = self.events.owner = old

    def tick(self) -> list[str]:
        """Run every due job now. Returns the job names that ran."""
        from roombook.jobs.scheduler import run_due

        return run_due(self)

    def __call__(self, environ: dict[str, Any], start_response: Callable[..., Any]) -> list[bytes]:
        from roombook.web.router import dispatch

        return dispatch(self, environ, start_response)

    def close(self) -> None:
        self.db.close()

    def report(self) -> dict[str, Any]:
        """Who handles what, in run order. Used by `python -m roombook.plugins --list`."""
        return {
            "plugins": list(self.plugins),
            "events": {
                n: [f"{s.order} {s.owner}:{getattr(s.handler, '__qualname__', s.handler)}" for s in self.events.handlers(n)]
                for n in sorted(self.events.names)
            },
            "hooks": {
                c: [f"{h.order} {h.owner}:{getattr(h.fn, '__qualname__', h.fn)}" for h in self.hooks.handlers(c)]
                for c in sorted(self.hooks.names)
            },
            "routes": [f"{r.method} {r.path} [{r.auth}] {r.owner}" for r in self.routes.routes],
            "jobs": [f"{j.name} every {j.minutes}m {j.owner}" for j in self.jobs.jobs.values()],
            "nav": [f"{i.order} {i.label} -> {i.href} {i.owner}" for i in self.nav.ordered()],
            "startup_messages": list(self.startup_messages),
        }
