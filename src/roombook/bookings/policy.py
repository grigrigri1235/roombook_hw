"""Who may do what. Roles and quotas are checked here, never in web/.

check() runs the core checks, then app.hooks.run("policy.checks", reasons, ctx).
Any reason left = PolicyDenied(reasons) (QuotaExceeded if a quota check failed).
Core checks by action:
- create:  start > now; start <= now + bookings.max_days_ahead days; length between
           bookings.min_minutes and max_minutes_student/staff; quotas (students, staff).
- cancel:  owner or staff; a student cannot cancel a confirmed booking less than
           policy.cancel_cutoff_minutes before start (see cancel_cutoff()).
- approve: staff or admin only.
- reject:  staff or admin only (a staff "no" to a pending booking, see lifecycle.reject).
- edit:    owner or staff; not after the booking started; the new range passes the create checks (quotas ignore the
           booking being edited); a student cannot edit a confirmed booking inside the
           cancel cutoff of its CURRENT start.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from roombook.bookings import dates, quotas
from roombook.core import clock
from roombook.core.errors import PolicyDenied, QuotaExceeded
from roombook.core.models import Booking, BookingStatus, Room, User
from roombook.core.registry import App
from roombook.users import roles

Action = Literal["create", "approve", "reject", "cancel", "edit"]


@dataclass(frozen=True)
class PolicyContext:
    app: App
    action: Action
    user: User
    room: Room
    start: datetime
    end: datetime
    booking: Booking | None = None  # None for create


def check(app: App, ctx: PolicyContext) -> None:
    """Raise PolicyDenied (QuotaExceeded when any reason is a quota reason) or return."""
    reasons = _core_reasons(app, ctx)
    reasons = app.hooks.run("policy.checks", reasons, ctx)
    if reasons:
        denied = QuotaExceeded if any(quotas.is_quota_reason(r) for r in reasons) else PolicyDenied
        raise denied(list(reasons))


def is_staffish(user: User) -> bool:
    """Staff or admin (the one role rule lives in users.roles)."""
    return roles.is_staff(user)


def cancel_cutoff(app: App, user: User) -> timedelta | None:
    """How long before start the user may no longer cancel a CONFIRMED booking; None = never.
    Students: policy.cancel_cutoff_minutes. Staff and admins may cancel any time, unless
    policy.staff_cancel_cutoff_minutes is > 0 (default 0; then it applies to a staff
    member cancelling their own booking, see _cancel_reasons)."""
    if not roles.is_staff(user):
        return timedelta(minutes=int(app.config.get("policy.cancel_cutoff_minutes")))
    minutes = int(app.config.get("policy.staff_cancel_cutoff_minutes", 0))
    return timedelta(minutes=minutes) if minutes > 0 else None


def _create_reasons(app: App, user: User, start: datetime, end: datetime, exclude: str | None) -> list[str]:
    cfg, now = app.config, clock.now()
    reasons: list[str] = []
    if start <= now:
        reasons.append("start is in the past")
    if start > now + timedelta(days=int(cfg.get("bookings.max_days_ahead"))):
        reasons.append("too far ahead")
    minutes = dates.minutes_between(start, end)
    longest = int(cfg.get("bookings.max_minutes_staff" if is_staffish(user) else "bookings.max_minutes_student"))
    if not int(cfg.get("bookings.min_minutes")) <= minutes <= longest:
        reasons.append("booking length out of range")
    return reasons + quotas.quota_reasons(app, user, start, end, exclude=exclude)


def _cancel_reasons(app: App, user: User, b: Booking | None) -> list[str]:
    if b is None or (b.user_id != user.id and not is_staffish(user)):
        return ["only the owner or staff may cancel"]
    if b.status != BookingStatus.CONFIRMED:
        return []  # nothing was paid: always allowed to the owner and staff
    if is_staffish(user) and b.user_id != user.id:
        return []  # staff cancelling for someone else (room closed, ...) is never blocked
    cutoff = cancel_cutoff(app, user)
    if cutoff is not None and clock.now() > b.start - cutoff:
        return ["too late to cancel"]
    return []


def _core_reasons(app: App, ctx: PolicyContext) -> list[str]:
    user, b = ctx.user, ctx.booking
    if ctx.action == "create":
        return _create_reasons(app, user, ctx.start, ctx.end, None)
    if ctx.action == "cancel":
        return _cancel_reasons(app, user, b)
    if ctx.action in ("approve", "reject"):
        return [] if is_staffish(user) else [f"only staff may {ctx.action}"]
    if ctx.action == "edit":
        if b is None or (b.user_id != user.id and not is_staffish(user)):
            return ["only the owner or staff may edit"]
        reasons = _create_reasons(app, _owner_of(app, b, user), ctx.start, ctx.end, b.id)
        if b.start <= clock.now():
            reasons.append("booking already started")
        if b.status == BookingStatus.CONFIRMED and not is_staffish(user):
            cutoff = cancel_cutoff(app, user)
            if cutoff is not None and clock.now() > b.start - cutoff:
                reasons.append("too late to edit")
        return reasons
    return []


def _owner_of(app: App, b: Booking, actor: User) -> User:
    """Length limits and quotas follow the booking's owner, also when staff edits it."""
    if b.user_id == actor.id:
        return actor
    from roombook.users import accounts

    return accounts.get_user(app, b.user_id)


def needs_approval(app: App, user: User, room: Room) -> bool:
    """Students need staff approval for rooms with seats >= policy.approval_seats."""
    return not roles.is_staff(user) and room.seats >= int(app.config.get("policy.approval_seats"))
