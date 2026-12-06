from __future__ import annotations

import json

import pytest

from roombook.core.models import BookingStatus as S

from roombook.jobs.__main__ import main


@pytest.fixture
def db(tmp_path):
    return str(tmp_path / "rb.db")


def run(capsys, db, *args):
    code = main(["--db", db, *args])
    return code, capsys.readouterr()


def test_list_shows_registered_jobs(capsys, db):
    code, out = run(capsys, db, "list")
    assert code == 0
    for name in ("expire_unpaid", "no_show", "nightly_report", "retry_refunds"):
        assert f"name={name}" in out.out


def test_run_once_runs_all_due_jobs_json(capsys, db):
    code, out = run(capsys, db, "--json", "--now", "2026-03-02T07:00:00", "run-once")
    assert code == 0
    rows = json.loads(out.out)
    assert [r["name"] for r in rows] == ["retry_refunds", "expire_unpaid", "no_show", "nightly_report"]
    assert all(r["last_error"] is None for r in rows)


def test_run_once_named_job_only(capsys, db):
    code, out = run(capsys, db, "--json", "--now", "2026-03-02T07:00:00", "run-once", "--job", "no_show")
    assert code == 0
    assert [r["name"] for r in json.loads(out.out)] == ["no_show"]


def test_unknown_job_is_usage_error(capsys, db):
    code, out = run(capsys, db, "run-once", "--job", "nope")
    assert code == 2 and "nope" in out.err


def test_bad_now_is_usage_error(capsys, db):
    code, out = run(capsys, db, "--now", "yesterday", "list")
    assert code == 2 and "error" in out.err


def test_no_command_is_usage_error(capsys, db):
    code, _ = run(capsys, db)
    assert code == 2


def test_status_in_fresh_process_has_no_runs(capsys, db):
    code, out = run(capsys, db, "--json", "status")
    assert code == 0
    assert {r["runs"] for r in json.loads(out.out)} == {0}


def test_failing_job_gives_exit_code_1(capsys, db, monkeypatch):
    from roombook.jobs import expire_unpaid

    def boom(app):
        raise RuntimeError("db on fire")

    monkeypatch.setattr(expire_unpaid, "run", boom)
    code, out = run(capsys, db, "--now", "2026-03-02T07:00:00", "run-once")
    assert code == 1
    assert "db on fire" in out.out
    code, out = run(capsys, db, "--now", "2026-03-02T07:00:00", "run-once", "--strict")
    assert code == 1 and "db on fire" in out.err


def test_preview_lists_changes_without_making_them(app, make_booking, status_of, tmp_path, capsys):
    # same file as the CLI uses: build the data through a throwaway app on that db
    from roombook.jobs.__main__ import preview

    held = make_booking("09:00", "10:00")
    sure = make_booking("11:00", "12:00", status=S.CONFIRMED)
    app.clock.set("2026-03-02T11:30:00")
    rows = preview(app)
    assert {(r["job"], r["booking_id"], r["to"]) for r in rows} == {
        ("expire_unpaid", held.id, "expired"), ("no_show", sure.id, "no_show"),
    }
    assert (status_of(held.id), status_of(sure.id)) == (S.HELD, S.CONFIRMED)


def test_preview_command_on_empty_db(capsys, db):
    code, out = run(capsys, db, "--json", "preview")
    assert (code, json.loads(out.out)) == (0, [])


def test_global_flags_work_after_the_subcommand(capsys, db):
    """Audit W3b #1: `run-once --json` (the form the docstring shows) was exit 2."""
    code = main(["run-once", "--json", "--db", db, "--now", "2026-03-01T10:00:00"])
    assert code == 0
    assert isinstance(json.loads(capsys.readouterr().out), list)


def test_flags_before_the_subcommand_still_work(capsys, db):
    assert main(["--json", "--db", db, "list"]) == 0
    assert json.loads(capsys.readouterr().out)
