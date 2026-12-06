"""App.tick() -> jobs.scheduler.run_due: due jobs run once per interval of clock time."""

from __future__ import annotations

from roombook.core.clock import FakeClock
from roombook.core.registry import App


def test_tick_runs_due_jobs_once_per_interval(app: App, clock: FakeClock) -> None:
    runs: list[str] = []
    app.jobs.every("probe", 5, lambda a: runs.append(str(a.clock.now())))
    assert "probe" in app.tick()
    assert "probe" not in app.tick()  # not due again yet
    clock.advance(minutes=5)
    assert "probe" in app.tick()
    assert len(runs) == 2
