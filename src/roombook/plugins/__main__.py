"""python -m roombook.plugins --list : the App.report() of an app built with plugins=None,
printed per event and hook chain with handlers in run order."""

from __future__ import annotations

import argparse
import json
import re
from typing import Any


_PARTIAL = re.compile(r"functools\.partial\(<function ([\w.<>]+) at 0x[0-9a-f]+>.*\)$")


def _short(handler: str) -> str:
    """'50 notify:functools.partial(<function f at 0x..>, <App ..>)' -> '50 notify:f'."""
    return _PARTIAL.sub(r"\1", handler)


def render(report: dict[str, Any]) -> str:
    """Text for a report: plugins, then one block per event and per hook chain.
    A handler line is `<order> <owner>:<function>`; lines run top to bottom."""
    out = ["plugins: " + (", ".join(report["plugins"]) or "(none)")]
    for title, key in (("EVENTS", "events"), ("HOOK CHAINS", "hooks")):
        out += ["", f"{title} (handlers in run order: order owner:function)"]
        for name, handlers in report[key].items():
            out.append(f"  {name}" + ("" if handlers else "  (no handlers)"))
            out += [f"      {_short(h)}" for h in handlers]
    for title, key in (("JOBS", "jobs"), ("NAV", "nav"), ("ROUTES", "routes")):
        out += ["", title] + [f"  {line}" for line in report[key]]
    if report["startup_messages"]:
        out += ["", "STARTUP MESSAGES"] + [f"  {m}" for m in report["startup_messages"]]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m roombook.plugins", description=__doc__)
    parser.add_argument("--list", action="store_true", help="show who runs what")
    parser.add_argument("--json", action="store_true", help="with --list: raw report as JSON")
    args = parser.parse_args(argv)
    if not args.list:
        parser.print_help()
        return 2
    from roombook.core.clock import FakeClock
    from roombook.payments.gateway import FakeGateway
    from roombook.web.app import create_app

    app = create_app(":memory:", FakeClock("2026-03-02T07:00:00"), FakeGateway(), plugins=None)
    try:
        report = app.report()
    finally:
        app.close()
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
