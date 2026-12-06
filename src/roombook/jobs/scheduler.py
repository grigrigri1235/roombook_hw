"""run_due(): run each due job once, in registration order, then set its next due time.

Every job is isolated: one that raises is logged, remembered in its JobState and does not
stop the jobs after it. It is retried when its next period is due (next_due is advanced
either way, so a broken job cannot spin on every tick).

Per-job state (last run, last error, counters, a short run history) lives here, keyed by
app, because the frozen `Job` in core/registry.py only knows `next_due`.

Two ticks never overlap: the server's ticker thread and POST /admin/tick may fire together,
so run_due/run_named take a per-app lock without waiting and return [] when a run is under
way (jobs must be idempotent, but running one twice at once is pointless). Config
`jobs.disabled` (a list of job names, default none) makes run_due skip those jobs;
run_named still runs them, because naming a job is explicit.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast
from weakref import WeakKeyDictionary

from roombook.core import clock
from roombook.core.errors import NotFound
from roombook.core.registry import App, Job

log = logging.getLogger("roombook.jobs")


HISTORY_LIMIT = 20


@dataclass(frozen=True)
class RunRecord:
    """One run of one job."""

    at: datetime
    ok: bool
    error: str | None
    result: str | None


@dataclass
class JobState:
    """What the scheduler remembers about one job."""

    name: str
    runs: int = 0
    failures: int = 0
    last_run: datetime | None = None
    last_ok: datetime | None = None
    last_error: str | None = None  # "ExcType: message" of the latest failure, cleared by a success
    last_result: str | None = None  # repr of what the job function returned (a count, None)
    history: deque[RunRecord] = field(default_factory=lambda: deque(maxlen=HISTORY_LIMIT))

    def as_dict(self) -> dict[str, Any]:
        """JSON-friendly copy without the history: datetimes become ISO strings."""
        return {
            "name": self.name, "runs": self.runs, "failures": self.failures,
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "last_ok": self.last_ok.isoformat() if self.last_ok else None,
            "last_error": self.last_error, "last_result": self.last_result,
        }


_states: WeakKeyDictionary[App, dict[str, JobState]] = WeakKeyDictionary()
_locks: WeakKeyDictionary[App, threading.Lock] = WeakKeyDictionary()
_locks_guard = threading.Lock()


def states(app: App) -> dict[str, JobState]:
    """All job states of `app`, by job name (created lazily, one per registered job)."""
    table = _states.setdefault(app, {})
    for name in app.jobs.jobs:
        table.setdefault(name, JobState(name))
    return table


def get_state(app: App, name: str) -> JobState:
    """State of one job. NotFound if no job is registered under `name`."""
    if name not in app.jobs.jobs:
        raise NotFound(f"no job {name!r}")
    return states(app)[name]


def history(app: App, name: str) -> list[RunRecord]:
    """The last HISTORY_LIMIT runs of a job, oldest first. NotFound for an unknown job."""
    return list(get_state(app, name).history)


def is_disabled(app: App, name: str) -> bool:
    """True if config jobs.disabled lists the job."""
    return name in (app.config.get("jobs.disabled", []) or [])


def _lock(app: App) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(app, threading.Lock())


def run_job(app: App, job: Job, *, strict: bool = False) -> JobState:
    """Run `job` now, whether due or not, and schedule its next run.
    A job that raises is recorded in its state and logged; with strict=True the exception
    is re-raised after that (tests and the CLI's --strict use it)."""
    now = clock.now()
    state = get_state(app, job.name)
    state.runs += 1
    state.last_run = now
    try:
        result = cast(Any, job.fn)(app)
    except Exception as exc:  # noqa: BLE001 - a failing job must not block the others
        state.failures += 1
        state.last_error = f"{type(exc).__name__}: {exc}"
        state.history.append(RunRecord(now, False, state.last_error, None))
        log.exception("job %s failed", job.name)
        if strict:
            raise
    else:
        state.last_ok = now
        state.last_error = None
        state.last_result = repr(result)
        state.history.append(RunRecord(now, True, None, state.last_result))
    finally:
        app.jobs.mark_ran(job, now)
    return state


def run_due(app: App, *, strict: bool = False) -> list[str]:
    """For job in app.jobs.due(now): run_job. Returns the names of the jobs that ran, failed
    ones included (see states() / failed() for what went wrong). With strict=True the first
    failure propagates and the jobs after it wait for the next tick. [] if another run is
    under way; disabled jobs are skipped (and stay due)."""
    lock = _lock(app)
    if not lock.acquire(blocking=False):
        return []
    try:
        ran = []
        for job in app.jobs.due(clock.now()):
            if is_disabled(app, job.name):
                continue
            run_job(app, job, strict=strict)
            ran.append(job.name)
        return ran
    finally:
        lock.release()


def run_named(app: App, names: list[str], *, strict: bool = False) -> list[str]:
    """Run the named jobs now, in the order given, due or not. NotFound for an unknown name
    (checked before anything runs). [] if another run is under way."""
    jobs = []
    for name in names:
        if name not in app.jobs.jobs:
            raise NotFound(f"no job {name!r}")
        jobs.append(app.jobs.jobs[name])
    lock = _lock(app)
    if not lock.acquire(blocking=False):
        return []
    try:
        for job in jobs:
            run_job(app, job, strict=strict)
    finally:
        lock.release()
    return [j.name for j in jobs]


def failed(app: App) -> list[JobState]:
    """Jobs whose latest run failed, in registration order."""
    return [s for s in states(app).values() if s.last_error is not None]


def status(app: App) -> list[dict[str, Any]]:
    """One row per job in registration order: name, owner, every-minutes, next_due and the
    JobState fields. Used by `python -m roombook.jobs status`."""
    rows = []
    for job in app.jobs.jobs.values():
        row = get_state(app, job.name).as_dict()
        row.update(owner=job.owner, disabled=is_disabled(app, job.name), minutes=job.minutes, next_due=job.next_due.isoformat() if job.next_due else None)
        rows.append(row)
    return rows
