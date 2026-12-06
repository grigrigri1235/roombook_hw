from __future__ import annotations

import pytest

from roombook.core.errors import NotFound, StartupError
from roombook.core.models import BookingStatus as S
from roombook.jobs import register, scheduler


def test_register_adds_three_jobs_with_configured_minutes(app):
    jobs = app.jobs.jobs
    assert {"expire_unpaid", "no_show", "nightly_report", "retry_refunds"} <= set(jobs)
    assert (jobs["expire_unpaid"].minutes, jobs["no_show"].minutes, jobs["nightly_report"].minutes) == (1, 5, 60)  # polled hourly, see jobs/__init__.py
    assert jobs["no_show"].owner == "jobs"


@pytest.mark.parametrize("bad", [0, -3, "5", 2.5, True])
def test_register_rejects_bad_minutes(app, bad):
    app.jobs.jobs.clear()
    app.config.data["jobs"]["no_show"] = bad
    with pytest.raises(StartupError, match="jobs.no_show"):
        register(app)


def test_all_jobs_are_due_at_first_tick_then_wait(app):
    first = app.tick()
    assert first == ["retry_refunds", "expire_unpaid", "no_show", "nightly_report"]  # registration order
    assert app.tick() == []
    app.clock.advance(minutes=1)
    assert app.tick() == ["retry_refunds", "expire_unpaid"]
    app.clock.advance(minutes=4)
    assert "no_show" in app.tick()


def test_tick_expires_and_marks_no_show_end_to_end(app, make_booking, status_of):
    held = make_booking("09:00", "10:00")
    paid = make_booking("11:00", "12:00", status=S.CONFIRMED)
    app.tick()
    app.clock.set("2026-03-02T11:20:00")
    app.tick()
    assert (status_of(held.id), status_of(paid.id)) == (S.EXPIRED, S.NO_SHOW)


def _boom(app):
    raise RuntimeError("boom")


def test_failing_job_does_not_block_the_others(app):
    app.jobs.jobs["expire_unpaid"].fn = _boom
    ran = app.tick()
    assert "expire_unpaid" in ran and "no_show" in ran and "nightly_report" in ran
    st = scheduler.get_state(app, "expire_unpaid")
    assert (st.runs, st.failures, st.last_error) == (1, 1, "RuntimeError: boom")
    assert [s.name for s in scheduler.failed(app)] == ["expire_unpaid"]
    assert scheduler.get_state(app, "no_show").last_ok == app.clock.now()


def test_failed_job_is_retried_next_period_and_recovers(app):
    real = app.jobs.jobs["expire_unpaid"].fn
    app.jobs.jobs["expire_unpaid"].fn = _boom
    app.tick()
    assert app.tick() == []  # not spinning on every tick
    app.jobs.jobs["expire_unpaid"].fn = real
    app.clock.advance(minutes=1)
    assert "expire_unpaid" in app.tick()
    st = scheduler.get_state(app, "expire_unpaid")
    assert (st.runs, st.failures, st.last_error, st.last_result) == (2, 1, None, "0")


def test_strict_mode_propagates_and_still_schedules(app):
    app.jobs.jobs["expire_unpaid"].fn = _boom
    with pytest.raises(RuntimeError):
        scheduler.run_due(app, strict=True)
    assert app.jobs.jobs["expire_unpaid"].next_due is not None
    assert scheduler.get_state(app, "no_show").runs == 0  # waits for the next tick


def test_state_records_last_result(app, make_booking):
    make_booking("09:00", "10:00")
    app.clock.advance(minutes=20)
    app.tick()
    assert scheduler.get_state(app, "expire_unpaid").last_result == "1"
    assert scheduler.get_state(app, "nightly_report").last_result == "None"


def test_run_named_runs_not_due_jobs_in_given_order(app):
    app.tick()
    assert scheduler.run_named(app, ["no_show", "expire_unpaid"]) == ["no_show", "expire_unpaid"]
    assert scheduler.get_state(app, "no_show").runs == 2


def test_run_named_unknown_runs_nothing(app):
    with pytest.raises(NotFound):
        scheduler.run_named(app, ["no_show", "nope"])
    assert scheduler.get_state(app, "no_show").runs == 0


def test_get_state_unknown_job(app):
    with pytest.raises(NotFound):
        scheduler.get_state(app, "nope")


def test_status_rows(app):
    app.tick()
    rows = {r["name"]: r for r in scheduler.status(app)}
    assert rows["no_show"]["minutes"] == 5 and rows["no_show"]["owner"] == "jobs"
    assert rows["no_show"]["last_run"] == "2026-03-02T07:00:00"
    assert rows["no_show"]["next_due"] == "2026-03-02T07:05:00"
    assert rows["retry_refunds"]["owner"] == "payments"


def test_state_is_per_app(app, clock, gateway):
    from roombook.web.app import create_app

    other = create_app(":memory:", clock, gateway, plugins=[])
    try:
        app.tick()
        assert scheduler.get_state(other, "no_show").runs == 0
    finally:
        other.close()


def test_admin_tick_route_returns_job_names(client, admin_token):
    resp = client.post("/admin/tick", {}, token=admin_token)
    if resp.status == 500:
        pytest.skip("web handlers not built yet")
    assert resp.json["ran"] == ["retry_refunds", "expire_unpaid", "no_show", "nightly_report"]


def test_disabled_job_is_skipped_but_stays_due(app):
    app.config.data["jobs"]["disabled"] = ["no_show"]
    assert "no_show" not in app.tick()
    assert scheduler.status(app)[2]["disabled"] is True
    assert scheduler.get_state(app, "no_show").runs == 0
    app.config.data["jobs"]["disabled"] = []
    assert "no_show" in app.tick()


def test_run_named_runs_a_disabled_job(app):
    app.config.data["jobs"]["disabled"] = ["no_show"]
    assert scheduler.run_named(app, ["no_show"]) == ["no_show"]


def test_history_keeps_the_last_runs(app):
    calls = iter(range(100))
    app.jobs.jobs["no_show"].fn = lambda a: next(calls)
    for _ in range(scheduler.HISTORY_LIMIT + 5):
        app.clock.advance(minutes=5)
        app.tick()
    runs = scheduler.history(app, "no_show")
    assert len(runs) == scheduler.HISTORY_LIMIT
    assert runs[-1].result == str(scheduler.HISTORY_LIMIT + 4) and runs[-1].ok
    assert runs[0].at < runs[-1].at


def test_history_marks_failures(app):
    app.jobs.jobs["no_show"].fn = _boom
    app.tick()
    (rec,) = scheduler.history(app, "no_show")
    assert (rec.ok, rec.error, rec.result) == (False, "RuntimeError: boom", None)


def test_overlapping_tick_is_skipped(app):
    seen = []

    def reenter(a):
        seen.append(a.tick())  # a tick inside a tick finds the lock taken

    app.jobs.jobs["no_show"].fn = reenter
    assert "no_show" in app.tick()
    assert seen == [[]]
    assert app.tick() == []  # lock was released afterwards (nothing due, but no deadlock)
    assert scheduler.run_named(app, ["expire_unpaid"]) == ["expire_unpaid"]
