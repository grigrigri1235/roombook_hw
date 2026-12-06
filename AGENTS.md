# AGENTS.md

roombook: campus study-room booking app (Python 3.12+, stdlib + pytest, SQLite, `wsgiref` HTTP API).

## Read first
- `docs/architecture.md`: "to work on X, read these files". Start here.
- `docs/domain_rules.md`: booking states, transitions, money, clock, errors.
- `docs/extension_points.md`: how plugins hook in.
- Do not read the whole repo. Open only the files the docs name for your task.

## Plugins
- Code in `src/roombook/plugins/<name>/`, tests in `tests/plugins/<name>/`.
- Enable a plugin by adding its name to `config/plugins.txt`.
- Copy `src/roombook/plugins/_skeleton/` and `tests/plugins/_skeleton/` to start.

## Rules that break blind edits
- Every booking status change goes through `bookings.lifecycle.transition()`. Never write `bookings.status` elsewhere.
- Read time only with `roombook.core.clock.now()`. Tests move a `FakeClock`.
- Money is integer agorot (`core/money.py`), never float.
- Booking rules live in `bookings/policy.py` / `bookings/quotas.py` (plus the `policy.checks` hook), not in `web/`.

## Tests
- Run `pytest` from the repo root (venv, after `pip install -e ".[dev]"`). Takes under 30 s.
- Run it before you say a change is done.

## Git
- You may only read git: `status`, `diff`, `log`, `show`.
- The student types every git command that writes (add, commit, branch, tag, merge, push).
