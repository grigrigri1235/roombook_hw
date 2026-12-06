# Extension points

A plugin is a folder `src/roombook/plugins/<name>/` with tests in `tests/plugins/<name>/`.
See `plugins/_example/` for a working one.
To start your own: copy `plugins/_skeleton/` (HTTP done, you write `logic.py`) and its test.

## Loading

- `config/plugins.txt` lists enabled plugins, one per line (`#` comments). A folder not listed
  is not loaded; when `plugins=None`, startup says so (`app.startup_messages`).
- `create_app(db_path, clock, gateway, plugins=None, *, config=None)`: `plugins=None` reads
  `plugins.txt`; a list loads exactly those plugins (`[]` = none).
- For each plugin, in order: its `migrations/NNN_name.sql` files are applied (numbers are per
  plugin), then `register(app)` runs. Optional `demo(app)` is used by `python -m roombook.demo <name>`.
- `app.config.plugin("<name>")`: defaults from `plugins/<name>/config.json`, overridden by
  `config["plugin_config"]["<name>"]` (from `config/default.json` or `create_app(config=...)`).
  The override is deep-merged: a dict merges key by key (`{"rooms": {"A101": {...}}}` changes only
  A101's entry), a list or a plain value replaces the default whole. Keep per-room settings in a
  dict keyed by room id, not a list. In a test: `@pytest.mark.plugin_config(<name>={...})` on the
  test gives its `app` (and `client`, `make_user`) that override.

## What `register(app)` can use

| API | Notes |
|---|---|
| `app.routes.add(method, path, handler, auth="user")` | `auth`: `none`, `user`, `staff`, `admin`. `{name}` path params. The same method + path shape twice is a startup error. Handler: `fn(req) -> Response \| dict \| list` |
| `app.events.on(name, handler, order=100)` | `handler(event)`; `event.payload` shapes are in `core/events.py`. Core handlers use order 10-90 |
| `app.events.declare(name)`, `app.events.emit(name, payload)` | own events, named `<plugin>.<what>` |
| `app.hooks.add(chain, fn, order=N)` | `fn(value, ctx) -> value`. Chains: `pricing.lines`, `policy.checks`, `search.results` (see `CORE_CHAINS` in `core/registry.py`). `order` is required |
| `app.hooks.declare(chain)` | own hook chain |
| `app.nav.add(label, href, order=100, role=None)` | link in the web page menu; `role` `user`/`staff`/`admin` hides it from callers below that role (`GET /nav` filters by token) |
| static files | `src/roombook/plugins/<name>/static/<file>` is served at `/plugins/<name>/static/<file>` (no auth; plain file names, known suffixes: html js css json svg png ico txt) |
| client JS | a plugin page loads `/static/roombook.js`: `rb.token()` (saved token or null), `rb.api(method, path, body)` (sends the token, returns parsed JSON, throws `Error("<message> (<code>)")`) |
| own UI page | a route that returns `Response(raw=<bytes>, headers={"Content-Type": "text/html; charset=utf-8"})`, plus `app.nav.add` |
| `app.plugin_state("<name>")` | a dict kept for this App only (two apps never share it); in memory and not undone by a rollback, so use a table for anything that must survive a restart or a failed operation |
| `app.jobs.every(name, minutes, fn)` | `fn(app)`, run by `app.tick()`; must be idempotent |
| `roombook.web.params` | request parsing for handlers: `body_fields`, `opt_str/opt_int/opt_bool`, `query_int/query_bool/query_date/query_required`, `limit_offset`, `page(req, items, render)`. Bad input -> 400 `invalid` |

Core events: `booking.created`, `booking.held`, `booking.pending`, `booking.confirmed`, `booking.cancelled`,
`booking.expired`, `booking.no_show`, `booking.completed`, `booking.checked_in`, `booking.edited`,
`booking.create_failed`, `payment.captured`, `payment.failed`, `payment.refunded`, `room.closed`, `user.created`.

`booking.create_failed` (`CreateFailedPayload`: user_id, room_id, start, end, code, source) fires when
`lifecycle.create()` raises (code `slot_taken`, `policy_denied`, `quota_exceeded`, `invalid`, `not_found`),
after create's transaction (or savepoint) rolled back; the error is still raised and a handler error is only logged.

`booking.created` fires for every new booking, also one created straight into `held`;
`booking.held` fires only for `pending -> held` (staff approval, or an edit into a room without approval); `booking.pending` only for `held -> pending` (an edit into a room that needs approval). Mail once per step.
`booking.edited` fires when `lifecycle.edit_booking()` moves or re-prices a live booking (not a
status change); its payload is the booking after the move plus `old_room_id`, `old_start`,
`old_end`, `old_price` (`BookingEditedPayload`).
`BookingPayload.source` tells a plugin's own bookings apart (`create(source="<plugin>")`).

To change bookings, call `bookings.lifecycle.create()` / `transition()`; to take money, call
`payments.pay.pay()`. Never write those tables directly.

## Public functions a plugin may call

Any function in these modules (not `storage/repos/`): `bookings.lifecycle` (create, transition,
approve, reject, edit_booking, check_in, get_booking, list_bookings, get_price_lines, history), `bookings.pricing.quote`,
`rooms.catalog`, `rooms.availability`, `rooms.closures.closures_on`, `users.accounts`,
`payments.pay.pay` (never inside a transaction), `payments.ledger` (read functions),
`notify.mailer.send`, `notify.outbox.list_mail`, `core.clock.now`, `core.money`, `core.ids`, and:

- `bookings.policy.check(app, PolicyContext(app, "create", user, room, start, end))`: create's
  role/quota/hook rules as a dry run (raises `PolicyDenied` / `QuotaExceeded`, else returns).
  It does not check the slot: add `rooms.availability.assert_bookable(app, room_id, start, end)`
  (`SlotTaken`, `ValidationError`) for a full "would create succeed?". `policy.needs_approval(app, user, room)`.
- `bookings.quotas`: `usage_report(app, user, on=None) -> QuotaUsage`, `quota_reasons(app, user,
  start, end, *, exclude=None) -> list[str]`, `limits_for(app, role)`, `minutes_used(app, user_id, week_of, *, exclude=None)`.
- `rooms.search.search(app, SearchQuery(seats=1, building=None, whiteboard=None, start=None,
  end=None, user=None)) -> list[Room]` (runs the `search.results` chain).
- `bookings.dates`: `parse_api_date`, `parse_api_time`, `parse_api_range(day, start, end)`,
  `format_api_date/time/datetime`, `to_db`/`from_db` (ISO, as in event payloads), `day_bounds`, `week_bounds`.

- `users.roles`: `is_staff(user)`, `is_admin(user)`, `at_least(user, role)`, `require_staff(user)`,
  `require_self_or_staff(viewer, user_id)` (raise `AuthRequired` if no user, `Forbidden` if the role is too low).
- `web.serializers`: `booking_json(b, lines)` (lines from `lifecycle.get_price_lines`), `room_json`,
  `user_json`: answer with the same JSON shapes as the core API.

Other functions (e.g. `payments.pay.reconcile_unknown`, `payments.refunds`) are internal: jobs call them.

## Shapes a plugin meets

- Handler input `Request` (`core/registry.py`): `app`, `method`, `path`, `params` (from `{name}` path
  segments), `query` (last value wins), `body` (parsed JSON or None), `headers` (lower-case), `user`
  (from `Authorization: Bearer <token>`, or None).
- `pricing.lines` hook: value `list[PriceLine]` (`core/models.py`: `code`, `label`, `amount` in agorot,
  negative = discount); ctx `bookings.pricing.PriceContext` (`app`, `room`, `user`, `start`, `end`, `minutes`).
- HTTP bodies and answers: the route table is `web/api.py`; each handler in `web/handlers.py` shows
  its fields (via `web.params`), and `web/serializers.py` the answer shapes. API dates `DD/MM/YYYY`, times `HH:MM` (`bookings.dates`).
- Own tables: `plugins/<name>/migrations/NNN_<what>.sql`, numbered per plugin, each run once
  (tracked in `schema_migrations` by plugin name). Prefix tables with the plugin name
  (`_example/migrations/001_audit.sql` makes `example_audit`).

## Testing a plugin

Copy `tests/plugins/_example/test_example.py`. Fixtures (`tests/conftest.py`): `app` (in-memory DB,
`FakeClock` via `clock`, `FakeGateway` via `gateway`), `client` (HTTP test client), `make_user(role=...)`
-> (user, token), `admin_token`, `book`, `outbox`. Choose loaded plugins by overriding the `app_plugins`
fixture; override plugin config with `@pytest.mark.plugin_config(<name>={...})`.

## Recipes

- **Own mail:** `notify.mailer.send(app, to=..., template="<plugin>.<what>", subject=...,
  body=..., booking_id=..., **fields)`. Core template names are a closed table; a plugin
  passes its own subject and body.
- **React to a freed slot (waitlist):** subscribe to `booking.cancelled` / `booking.expired`
  (and `booking.edited`: the freed slot is `old_room_id` `old_start`-`old_end`) and call
  `lifecycle.create(..., source="<plugin>", hold_minutes=N)` inside the handler.
  An exception that escapes a handler undoes the cancel itself, so wrap the create in
  `try/except RoombookError` (the nested `db.tx()` is a savepoint, so a failed create rolls
  back alone). Roles and quotas still apply to the held booking.
- **Call the gateway from a handler:** don't; queue it with `app.db.after_commit(fn)`, and
  `fn` must catch its own errors.

## Seeing who runs what

`python -m roombook.plugins --list` (or `GET /admin/report`, or `app.report()`) shows the loaded
plugins and, per event and hook chain, the handlers in run order with their owner.
Two plugins on one event or chain run in `order`, then load order.

## Seam patches

A small edit to core code is allowed when a plugin truly needs it. Name it in the tag message.
