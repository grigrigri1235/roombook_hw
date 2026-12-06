# Domain rules

These rules span modules. Breaking one breaks tests far from the code you changed.

## 1. Booking state machine

| From | To | Who | When |
|---|---|---|---|
| (new) | `pending` | user | room needs approval (student, seats >= `policy.approval_seats`); expires after `bookings.approval_within_hours` |
| (new) | `held` | user or plugin | no approval needed; must be paid within `bookings.pay_within_minutes` |
| `pending` | `held` | staff, admin | approve (`POST /bookings/{id}/approve`); pay deadline restarts |
| `held` | `pending` | system (inside an edit) | owner/staff moved the booking into a room that needs approval; expires after `bookings.approval_within_hours` |
| `pending`, `held` | `cancelled` | owner, staff | any time |
| `pending`, `held` | `expired` | system | `expires_at` passed (job `expire_unpaid`) |
| `held` | `confirmed` | system | payment captured, or price 0 (by rule only `payments/pay.py` asks for it; not enforced by code) |
| `confirmed` | `cancelled` | owner, staff | students not later than `policy.cancel_cutoff_minutes` before start; staff any time, except their own booking when `policy.staff_cancel_cutoff_minutes` > 0 (default 0); full refund |
| `confirmed` | `no_show` | system | not checked in by start + `bookings.no_show_grace_minutes` |
| `confirmed` | `completed` | system | checked in and end passed |

- Live states (block the slot): `pending`, `held`, `confirmed`. Paid states: `confirmed`, `completed`, `no_show`.
- Every change goes through `bookings.lifecycle.transition()`. It writes the status, bumps
  `version`, adds a `booking_history` row and emits `booking.<new status>`, in one transaction.
  Writing `bookings.status` anywhere else skips mail, refunds and the audit log.
- Event handlers run inside that transaction. A handler that raises undoes the change.
- Editing (moving) a live booking is not a transition: `bookings.lifecycle.edit_booking()`
  re-checks policy and `rooms.availability.assert_bookable(..., exclude_booking_id=)`, keeps
  the status, version and `expires_at`, adds a history row with from == to and emits
  `booking.edited` (the old range is in the payload; notify mails the owner from it).
  If the edit changes the room and so the approval need, it then calls `transition()`: a `pending`
  booking moved into a room without approval becomes `held` (normal pay deadline); a `held` one
  moved into a room that needs approval becomes `pending`. A `confirmed` one cannot move into such a room.

## 2. No overlap, cleaning buffer included

A room's live bookings may not clash, where each booking is extended by the room's
`cleaning_minutes` (`rooms/buffers.py`; a non-negative multiple of 15, the slot grid, else `ValidationError`). Bookings also stay inside opening hours
(`hours.open`-`hours.close`), on the `hours.slot_minutes` grid, on one day, and outside closures.
The check and the insert run in one transaction (`rooms.availability.assert_bookable`).
A new closure cancels the live (pending, held, confirmed) bookings it overlaps that have not
ended (closures use no cleaning buffer), refunds the paid ones and mails their owners.
A closure that ends in the past is rejected (`ValidationError`).

## 3. Ledger invariant

For every booking: charges - refunds == price if its status is paid, else 0.
While a refund for it is still open: charges - refunds - open refund == 0.
`payments.ledger.check_invariant(app)` lists violations. The price is fixed when the booking
is created (`price_lines`); only an edit recomputes it, and only while no money has moved:
a `pending` or `held` booking that is moved takes the new price and lines; a `confirmed`
booking can only be moved at the same price (else `ValidationError`: cancel and book again).
There is no delta charge or partial refund (declined), so the invariant never needs one.
Money is int agorot (`core/money.py`), never float.
A booking with price 0 is confirmed by `pay()` with no gateway call and no ledger row.
A charge captured after the booking stopped being held is recorded and its refund opened
in the same transaction (`refunds.open_refund`), so the invariant holds at every commit.

## 4. Idempotent payments

- One charge key per booking (`charge-<booking_id>`), one refund key (`refund-<booking_id>`).
- After a gateway timeout, ask `gateway.lookup(key)` before charging again. Paying twice
  (double click, retry after timeout, repeated request) charges once.
- The gateway is never called inside a DB transaction (a rollback cannot undo a charge).
  Refunds are queued in the cancel transaction and sent after commit (`db.after_commit`);
  a refund that fails stays open (never "declined") and the `retry_refunds` job retries it.
  The same job settles charges whose outcome stayed unknown (`pay.reconcile_unknown`).
  Gateway helpers raise `RuntimeError` when called inside a transaction.

## 5. One clock

Read time only with `roombook.core.clock.now()`. `create_app` installs the clock it is given;
tests pass a `FakeClock` and move it with `app.clock.advance(...)`, then run due jobs with
`app.tick()` (or `POST /admin/tick`). Reading the wall clock elsewhere breaks job and e2e tests.
Datetimes are naive local time.
`app.tick()` runs `jobs.scheduler.run_due()`, which isolates failures: a job that raises is
logged, recorded in its `JobState` and rescheduled, and the jobs after it still run (it
propagates only with `run_due(app, strict=True)`). Jobs named in `jobs.disabled` are skipped (they stay due).

## 6. Roles and quotas

- Roles: `student`, `staff`, `admin`. Staff approve bookings, add closures and see all bookings,
  the ledger and the outbox. Admins can also do that, and create staff/admin users, rooms and `/admin/*` calls.
- Booking rules (who may create, approve or cancel, limits, quotas) are in `bookings/policy.py`
  and `bookings/quotas.py`, extended by the `policy.checks` hook chain. Other role checks sit
  with their action: creating staff/admin users (`users/accounts.py`), closures
  (`rooms/closures.py`), seeing a booking (owner or staff, `web/handlers.py`).
  `web/router.py` only checks that a route's auth level is met.
- Quotas: students `quotas.student_minutes_per_week` per ISO week and at most
  `quotas.student_live_bookings` live bookings that have not ended; staff
  `quotas.staff_minutes_per_week`; admins none.

## 7. Which error, which HTTP status

| Situation | Error (`core/errors.py`) | HTTP, `code` |
|---|---|---|
| No or bad token on a `user`/`staff`/`admin` route | `AuthRequired` | 401 `auth_required` |
| Route needs staff/admin; staff on someone else's booking (pay, check-in) | `Forbidden` | 403 `forbidden` |
| A policy check says no (cancel not owner or past cutoff, limits) | `PolicyDenied` | 403 `policy_denied` |
| Any quota reason among them | `QuotaExceeded` | 403 `quota_exceeded` |
| Bad body or format, off grid, outside hours, check-in window | `ValidationError` | 400 `invalid` |
| Unknown room or booking, or someone else's booking for a non-staff user (any lookup: get, pay, cancel, check-in, edit; ids cannot be probed); an inactive room when booking | `NotFound` | 404 `not_found` |
| Path exists, but not for this HTTP method | `MethodNotAllowed` | 405 `method_not_allowed` |
| Slot clashes (buffer included) | `SlotTaken` | 409 `slot_taken` |
| Move not allowed from the current status (incl. paying a non-held booking) | `InvalidTransition` | 409 `invalid_transition` |
| Card declined | `PaymentDeclined` | 402 `payment_declined` |
| Gateway outcome still unknown | `PaymentPending` | 504 `payment_pending` |
