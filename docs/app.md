# roombook

roombook books campus study rooms in 15-minute steps. Students book, pay (fake gateway), check in;
staff approve big rooms; jobs expire unpaid bookings and mark no-shows; every step sends a mail
(into an outbox). Python 3.12+, standard library only (plus `pytest` and `pre-commit` for development). HTTP API on
`wsgiref`, SQLite, one static page.

You will extend it with plugins (`src/roombook/plugins/<name>/`) on separate git branches.

## Install

You need Python 3.12+ and git, on Linux or macOS (on Windows: inside WSL). From the repo root:

```
# Ubuntu / WSL, once: sudo apt install python3-venv
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Then, once per clone: `pre-commit install`.

## Run

| What | Command |
|---|---|
| All tests (under 30 s) | `pytest` |
| Server on http://127.0.0.1:8080 | `python -m roombook.web` |
| Server with demo data (rooms, users, 3 weeks of bookings; prints a login token per user) | `python -m roombook.web --seed` |
| Demo of one plugin: fresh in-memory app + seed data + the plugin's `demo(app)` | `python -m roombook.demo <plugin>` (try `_example`) |
| Who handles what, in run order, per event and hook chain | `python -m roombook.plugins --list` |
| Jobs by hand | `python -m roombook.jobs --help` |
| Check your git checkpoints (HW3) | `python tools/check_tags.py` |

The admin token in a fresh database is `dev-admin` (see `config/default.json`). Teaching app: do not deploy.

## Where to read first

1. `docs/architecture.md`: layers, and a table "to work on X, read these files".
2. `docs/domain_rules.md`: the rules (states, overlap, money, one clock, errors).
3. `docs/extension_points.md` and `src/roombook/plugins/_example/`: how a plugin plugs in.
4. For the git checkpoints: `docs/packages_map.md` and `PACKAGES.template.md`.

Do not read everything. `docs/` + `core/` + one domain is enough for most tasks.

## Layout

```
src/roombook/  core/ storage/ rooms/ bookings/ payments/ users/ notify/ jobs/ web/ legacy/ plugins/
config/        default.json, plugins.txt (which plugins load)
seed/          seed.json (demo data)        tools/  check_tags.py
tests/         unit/, invariants/, e2e/, plugins/<name>/
```
