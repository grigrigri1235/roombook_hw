"""The core HTTP API. FROZEN table: (method, path, auth, handler in web/handlers.py).
Requests carry API dates: {"room_id", "date": "DD/MM/YYYY", "start": "HH:MM", "end": "HH:MM"}.
Status 200 unless the row says 201. Shapes: web/serializers.py. Bad or missing field,
bad date/time, non-int seats, whiteboard not "true"/"false" -> 400 "invalid".

Bodies and queries not shown in the rows:
- POST /rooms {id, name, building, seats, whiteboard?=false, cleaning_minutes?=config
  rooms.default_cleaning_minutes} (id is client-given; duplicate = 409) -> 201 room
- GET /rooms ?seats (minimum) &building &whiteboard=true|false; date+start+end together =
  only rooms free for that range -> [room]
- GET /closures ?date, or ?from&to (DD/MM/YYYY, both days included; rooms.closures.
  closures_between) -> [closure]; one of the two forms is required. POST /closures -> 201 closure
- GET /rooms/{room_id}/next-free ?date&start (search from) &minutes -> {room_id, start: "HH:MM"
  | null} (rooms.availability.next_free_start, same day only)
- POST /quotes {room_id, date, start, end} -> quote. Checks room (404) and formats only:
  no availability or policy check.
- POST /bookings {room_id, date, start, end} -> 201 booking
- GET /bookings ?status=<one status>; students always see only their own (user_id ignored)
- approve / pay / cancel / checkin / reject -> the booking after the change
- POST /bookings/{booking_id}/reject {reason} (required, non-empty) -> lifecycle.reject
- PATCH /bookings/{booking_id} {room_id?, date?, start?, end?} (at least one; date+start+end
  give the new range) -> lifecycle.edit_booking -> the booking (owner or staff)
- GET /me/quota ?date (default today) -> bookings.quotas.usage_report for the caller
- GET /me/tokens -> [token info] (users.tokens.list_tokens, never the secret);
  POST /me/tokens/rotate -> {token} (the caller's token, old one revoked);
  DELETE /tokens/{prefix} -> {revoked: prefix} (owner of the token or admin)
- GET /users ?role &limit&offset (paged like the other lists) -> [user];
  GET /users/role-counts -> {role: count}
"""

from __future__ import annotations

from roombook.core.registry import App, Auth

CORE_ROUTES: list[tuple[str, str, Auth, str]] = [
    ("GET", "/health", "none", "health"),  # {"ok": true}
    ("POST", "/users", "none", "create_user"),  # {email, name, role?} -> 201 {user, token}
    ("GET", "/me", "user", "me"),
    ("GET", "/me/tokens", "user", "list_tokens"),  # -> [token info]
    ("POST", "/me/tokens/rotate", "user", "rotate_token"),  # -> {token}
    ("DELETE", "/tokens/{prefix}", "user", "revoke_token"),  # owner or admin
    ("GET", "/me/quota", "user", "quota_usage"),  # ?date -> usage report
    ("GET", "/users", "staff", "list_users"),  # ?role&limit&offset -> [user]
    ("GET", "/users/role-counts", "staff", "role_counts"),  # -> {role: count}
    ("GET", "/rooms", "none", "list_rooms"),  # ?seats&building&whiteboard&date&start&end
    ("GET", "/rooms/{room_id}", "none", "get_room"),
    ("GET", "/rooms/{room_id}/availability", "none", "availability"),  # ?date -> {room_id, date, free: [{start, end}]}
    ("GET", "/rooms/{room_id}/next-free", "none", "next_free"),  # ?date&start&minutes -> {room_id, start|null}
    ("POST", "/rooms", "admin", "add_room"),  # -> 201 room
    ("GET", "/closures", "none", "list_closures"),  # ?date | ?from&to
    ("POST", "/closures", "staff", "add_closure"),  # {room_id|null, date, start, end, reason} -> 201
    ("POST", "/quotes", "user", "quote"),
    ("POST", "/bookings", "user", "create_booking"),  # -> 201 booking (pending | held)
    ("GET", "/bookings", "user", "list_bookings"),  # own; staff: ?user_id / ?room_id / ?status
    ("GET", "/bookings/{booking_id}", "user", "get_booking"),  # owner or staff
    ("PATCH", "/bookings/{booking_id}", "user", "edit_booking"),  # {room_id?, date?, start?, end?}; owner or staff
    ("POST", "/bookings/{booking_id}/approve", "staff", "approve_booking"),
    ("POST", "/bookings/{booking_id}/reject", "staff", "reject_booking"),  # {reason}
    ("POST", "/bookings/{booking_id}/pay", "user", "pay_booking"),  # safe to repeat
    ("POST", "/bookings/{booking_id}/cancel", "user", "cancel_booking"),  # {reason?}
    ("POST", "/bookings/{booking_id}/checkin", "user", "checkin_booking"),
    ("GET", "/ledger", "staff", "ledger"),  # ?booking_id -> {entries, total, total_text}
    ("GET", "/outbox", "staff", "outbox"),  # ?to&template&booking_id -> [mail]
    ("POST", "/admin/tick", "admin", "tick"),  # -> {ran: [job names]}
    ("GET", "/admin/report", "admin", "report"),  # App.report()
    ("GET", "/nav", "none", "nav"),  # [{label, href}]
    ("GET", "/", "none", "index"),  # static/index.html
    ("GET", "/static/{name}", "none", "static_file"),
    ("GET", "/plugins/{plugin}/static/{name}", "none", "plugin_static"),  # plugins/<plugin>/static/<name>
]


def register_core_routes(app: App) -> None:
    """app.routes.add() every CORE_ROUTES row, resolving the handler name in web.handlers."""
    from roombook.web import handlers

    for method, path, auth, name in CORE_ROUTES:
        app.routes.add(method, path, getattr(handlers, name), auth=auth)
