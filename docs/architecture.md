# Architecture

roombook books campus study rooms in 15-minute steps. Python 3.12+, stdlib + pytest.
HTTP API on `wsgiref`, SQLite (`:memory:` in tests), one static page (HTML + vanilla JS).

Setup, once, from the repo root (in a venv): `pip install -e ".[dev]"` (see `docs/app.md`). Then
`import roombook`, `pytest` and `python -m roombook.web [--seed]`, `python -m roombook.demo <plugin>`,
`python -m roombook.plugins --list` work from the repo root.

## Layers

```
web/ (routes, JSON)  legacy/ (v1 shim)  plugins/<name>/
        |                  |                 |
        v                  v                 v
bookings/  rooms/  payments/  users/  notify/  jobs/      <- domain rules
        |                                               
        v
storage/ (db, migrate, repos/)        core/ (clock, ids, money, errors, models, events, registry, config)
```

- `create_app(db_path, clock, gateway, plugins=None, *, config=None)` in `web/app.py` builds the `App`
  (`core/registry.py`): config, clock, gateway, db, events, routes, hooks, nav, jobs.
- Core domains wire themselves like plugins: each has `register(app)` that subscribes to events,
  adds hooks or jobs.
- Stateful domain functions take `app` first (pure helpers such as `bookings/dates.py`, `core/money.py` do not). A domain calls another domain's public functions, never its repo.
- Every write runs in `app.db.tx()`. The payment gateway is called outside transactions.
- Time comes only from `roombook.core.clock.now()`. Money is int agorot.

## To work on X, read these files

| To work on | Read |
|---|---|
| Anything | `docs/domain_rules.md`, `core/models.py`, `core/errors.py` |
| A plugin | `docs/extension_points.md`, `core/registry.py`, `core/events.py`, `plugins/_example/`, `plugins/loader.py` |
| Booking states | `bookings/lifecycle.py`, `bookings/policy.py`, `core/events.py` |
| Edit / move a booking | `bookings/lifecycle.py` (`edit_booking`), `rooms/availability.py`, `notify/listeners.py` |
| Prices | `bookings/pricing.py`, `bookings/price_rules.py`, `core/money.py` |
| Roles, quotas | `bookings/policy.py`, `bookings/quotas.py`, `users/roles.py` |
| Users, tokens | `users/accounts.py`, `users/tokens.py`, `users/roles.py` |
| Free slots, overlap, search | `rooms/availability.py`, `rooms/buffers.py`, `rooms/closures.py`, `rooms/search.py`, `rooms/catalog.py` |
| Payments, refunds | `payments/pay.py`, `payments/retry.py`, `payments/idempotency.py`, `payments/ledger.py`, `payments/refunds.py`, `payments/gateway.py` |
| Mail | `notify/listeners.py` (which event sends what), `notify/mailer.py`, `notify/templates.py`, `notify/outbox.py`, `notify/digest.py` |
| Timed work | `jobs/scheduler.py`, `jobs/expire_unpaid.py`, `jobs/no_show.py`, `jobs/nightly_report.py`, `core/clock.py` |
| HTTP API | `web/api.py` (route table), `web/handlers.py` (the logic), `web/serializers.py`, `web/router.py`, `web/errors.py`, `web/app.py` (`create_app`) |
| Old v1 clients | `legacy/v1.py`, `legacy/hours.py`, `bookings/dates.py` |
| Tables | `storage/migrations/core/001_schema.sql`, `storage/db.py`, `storage/migrate.py` |
| Tests | `tests/conftest.py`, `web/testclient.py`, `tests/invariants/` (random-operation checks), `tests/e2e/` |
| Demo data | `seed/seed.json`, `seed.py`, `demo.py`, `plugins/__main__.py` (`--list`) |
| Git checkpoints | `docs/packages_map.md`, `PACKAGES.template.md`, `tools/check_tags.py` |

## Known debt (on purpose, documented)

- Two date formats: the API uses `DD/MM/YYYY` + `HH:MM`, the DB and event payloads use ISO.
  Convert only in `bookings/dates.py`.
- `legacy/v1.py` keeps two old routes alive (whole hours, old paths).
- Tokens are stored in clear text and `config/default.json` ships the admin token `dev-admin`
  (`ensure_admin` recreates it at every start). Fine for a teaching app, never for production.
- `POST /quotes` prices any slot, also one that cannot be booked (no availability or policy check).
