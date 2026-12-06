# Spec: waitlist with holds (package 1)

Folder `src/roombook/plugins/waitlist/`: `register(app)`, `migrations/001_*.sql` (own table, prefix `waitlist_`),
`config.json`. Add `waitlist` to `config/plugins.txt`. Use only the extension points in `docs/extension_points.md`.
The folder ships with the HTTP layer (`routes.py`, `register`). Write `logic.py` (any helper files you like); you may rename its
functions, then fix the call line in each handler of `routes.py`.
Hidden tests see only HTTP, the outbox, the gateway log and the ledger; the internals are yours.

## Line and hold
A **line** is one (room, day, start, end). A user joins when the slot is taken; entries are served first in, first out.
When a booking of that exact room and range is **cancelled or expired** (or moved away: `booking.edited`, old range),
the **first eligible** entry gets a **hold**: a held booking (`source` `waitlist`) that nobody else can take for
`hold_minutes`. Eligible = `lifecycle.create` would succeed (quota, role, policy). An ineligible entry is skipped,
keeps its place and gets no mail. If the slot is still taken, nobody gets a hold. The holder confirms with
`POST /holds/{id}/confirm`: pay, booking `confirmed`. When the hold expires (core job `expire_unpaid`, at exactly
`hold_minutes`), or is cancelled, the entry is `expired` / `left` and the next eligible entry gets a hold.
Suggested model (yours to change): hold = `lifecycle.create(source="waitlist", hold_minutes=N)`, confirm = `payments.pay.pay`.

## HTTP (all need a token; errors as in `docs/domain_rules.md` section 7)
Entry JSON: `{id, user_id, room_id, date, start, end, status, position, hold_id, hold_expires_at}`
(`DD/MM/YYYY`, `HH:MM`). `status`: `waiting`, `offered` (has a hold), `confirmed`, `expired`, `left`.
`position`: 1-based place among the `waiting`/`offered` entries of its line, else `null`. `hold_id` = id of the hold
booking (`GET /bookings/{id}` works), else `null`.

| Call | Body / query | Answer and errors |
|---|---|---|
| `POST /waitlist` | `{room_id, date, start, end}` | 201 entry (`waiting`). 400 `invalid` bad fields or start not in the future; 404 `not_found` unknown/inactive room; 409 `conflict` slot is free (book it), already in this line, or line full |
| `GET /waitlist?room=<id>&date=<DD/MM/YYYY>` | both required | 200 list of entries for that room and day, in join order, all statuses. Students see only their own; staff see all. 400 `invalid` if a query is missing |
| `DELETE /waitlist/{id}` | none | 200 entry (`left`, `position` null). Owner or staff; else 404. A hold is cancelled and passed on. 409 `invalid_transition` if the status is not `waiting`/`offered` |
| `POST /holds/{id}/confirm` | none | 200 booking JSON, `status` `confirmed`, charged once (repeat = same answer, no second charge). Owner only, else 404 `not_found` (also for an id that is no waitlist hold). 409 `invalid_transition` expired/cancelled hold. 402 `payment_declined`: hold stays, retry until it expires |

## Config (`plugin_config.waitlist`, defaults in `config.json`)
`hold_minutes` 10; `max_line` 20 (max `waiting`+`offered` entries per line).

## Events (declare; payload `{entry_id, user_id, room_id, start, end, hold_id}`, times ISO, `hold_id` may be null)
`waitlist.joined`, `waitlist.offered`, `waitlist.confirmed`, `waitlist.expired`, `waitlist.left`: one per step.

## Mail (one to the entry's user per step, `template` label, `booking_id` = hold id when there is one)
`waitlist.joined`, `waitlist.offer` (with the deadline), `waitlist.confirmed`, `waitlist.expired`, `waitlist.left`.
The core mails for the hold booking (`booking_created`, `booking_confirmed`) come on top.

## Must hold
No double booking (one slot, many waiters, one hold), no double charge, `payments.ledger.check_invariant` empty,
a failed offer never undoes the cancel that caused it, `plugins=[]` behaves as before.
