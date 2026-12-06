"""python -m roombook.jobs <list|status|run-once> [options]

  list                         registered jobs, owner and period
  status                       list plus last run / last error / next due (fresh process: all empty)
  preview                      what expire_unpaid and no_show would change now, changing nothing
  run-once [--job NAME ...]    run the due jobs (or the named ones, due or not) once and exit
Options: --db PATH (default config db.path), --now ISO (run on a frozen clock, for demos and
repairs), --strict (stop with exit 1 on the first failing job), --json.
Exit codes: 0 ok, 1 a job failed, 2 bad usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from roombook.core.clock import Clock, FakeClock, SystemClock
from roombook.core.config import load_config
from roombook.core.errors import RoombookError
from roombook.core.registry import App


def build_parser() -> argparse.ArgumentParser:
    def common(default: Any) -> argparse.ArgumentParser:
        """--db/--now/--json, accepted before AND after the subcommand. On the subparsers the
        default is SUPPRESS, so a value given before the subcommand is not overwritten."""
        c = argparse.ArgumentParser(add_help=False)
        c.add_argument("--db", default=default, help="database file (default: config db.path)")
        c.add_argument("--now", default=default, help="ISO datetime: run on a frozen clock instead of the real one")
        c.add_argument("--json", action="store_true", default=default, help="machine-readable output")
        return c

    p = argparse.ArgumentParser(prog="python -m roombook.jobs", description="Run roombook background jobs.", parents=[common(None)])
    p.set_defaults(json=False)
    sub = p.add_subparsers(dest="command", required=True)
    kw: dict[str, Any] = {"parents": [common(argparse.SUPPRESS)]}
    sub.add_parser("list", help="registered jobs", **kw)
    sub.add_parser("status", help="jobs with their state", **kw)
    sub.add_parser("preview", help="bookings the sweeps would change now (dry run)", **kw)
    run = sub.add_parser("run-once", help="run due jobs once", **kw)
    run.add_argument("--job", action="append", default=[], metavar="NAME", help="run this job now (repeatable)")
    run.add_argument("--strict", action="store_true", help="stop at the first failing job")
    return p


def open_app(db: str | None, now: str | None) -> App:
    from roombook.payments.gateway import FakeGateway
    from roombook.web.app import create_app

    clock: Clock = FakeClock(now) if now else SystemClock()
    path: str | Path = db or load_config().path("db.path")
    return create_app(path, clock, FakeGateway())


def _emit(rows: list[dict[str, Any]], as_json: bool, columns: Sequence[str]) -> None:
    if as_json:
        print(json.dumps(rows, indent=2))
        return
    for row in rows:
        print("  ".join(f"{c}={row.get(c)}" for c in columns))


def preview(app: App) -> list[dict[str, Any]]:
    """What the two booking sweeps would do right now; nothing is changed."""
    from roombook.jobs import expire_unpaid, no_show

    rows = [{"job": "expire_unpaid", "booking_id": b.id, "to": "expired"} for b in expire_unpaid.overdue(app)]
    rows += [{"job": "no_show", "booking_id": b.id, "to": str(to)} for b, to in no_show.due_changes(app)]
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    from roombook.jobs import scheduler

    try:
        app = open_app(args.db, args.now)
    except (ValueError, OSError) as exc:  # bad --now, unwritable db
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        if args.command == "list":
            rows = [{"name": j.name, "minutes": j.minutes, "owner": j.owner} for j in app.jobs.jobs.values()]
            _emit(rows, args.json, ("name", "minutes", "owner"))
            return 0
        if args.command == "status":
            _emit(scheduler.status(app), args.json, ("name", "runs", "last_run", "last_error", "next_due", "disabled"))
            return 0
        if args.command == "preview":
            _emit(preview(app), args.json, ("job", "booking_id", "to"))
            return 0
        try:
            names = scheduler.run_named(app, args.job, strict=args.strict) if args.job else scheduler.run_due(app, strict=args.strict)
        except RoombookError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:  # noqa: BLE001 - strict mode: report and fail
            print(f"job failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        rows = [s.as_dict() for s in map(lambda n: scheduler.get_state(app, n), names)]
        _emit(rows, args.json, ("name", "last_result", "last_error"))
        return 1 if scheduler.failed(app) else 0
    finally:
        app.close()


if __name__ == "__main__":
    sys.exit(main())
