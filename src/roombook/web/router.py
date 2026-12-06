"""WSGI dispatch: environ -> Request -> route -> Response.

- Auth: "Authorization: Bearer <token>" -> users.tokens.resolve. Route auth "none" |
  "user" (any user, else 401) | "staff" (staff/admin, else 403) | "admin".
  Request.user is set on EVERY route when a valid token is sent ("none" routes too, e.g.
  POST /users by an admin). A missing/bad/revoked token: user None; on a "none" route
  that is not an error, elsewhere 401.
- Body: JSON object or empty. Bad JSON = 400 "invalid".
- Handler result: Response as is; dict/list/None -> 200 JSON.
- JSON responses: Content-Type "application/json; charset=utf-8".
- RoombookError -> web.errors.to_response. Unknown path 404, wrong method 405 (both with
  the error body). Any other exception -> 500 {"error": {"code": "internal", "message": "internal error"}}.
- Bearer scheme is case-insensitive. A body over MAX_BODY bytes = 400 "invalid" (never read).
- Every response carries X-Content-Type-Options: nosniff. Unhandled errors are logged with
  method and path, never sent to the client.
- No business rules here: handlers call domain functions.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qsl

from roombook.core.errors import AuthRequired, Forbidden, MethodNotAllowed, NotFound, RoombookError, ValidationError
from roombook.core.registry import App, Request, Response
from roombook.users import roles
from roombook.web.errors import to_response

log = logging.getLogger(__name__)
JSON = "application/json; charset=utf-8"
MAX_BODY = 1 << 20  # 1 MiB


def dispatch(app: App, environ: dict[str, Any], start_response: Callable[..., Any]) -> list[bytes]:
    try:
        resp = _handle(app, environ)
    except RoombookError as exc:
        resp = to_response(exc)
    except Exception:
        log.exception("internal error on %s %s", environ.get("REQUEST_METHOD"), environ.get("PATH_INFO"))
        resp = Response(500, {"error": {"code": "internal", "message": "internal error"}})
    headers = dict(resp.headers)
    headers.setdefault("X-Content-Type-Options", "nosniff")
    if resp.raw is None:
        headers.setdefault("Content-Type", JSON)
    body = resp.encode()
    headers["Content-Length"] = str(len(body))
    start_response(f"{resp.status} {HTTPStatus(resp.status).phrase}", list(headers.items()))
    return [body]


def _handle(app: App, environ: dict[str, Any]) -> Response:
    from roombook.users import tokens

    method, path = environ.get("REQUEST_METHOD", "GET").upper(), environ.get("PATH_INFO", "/") or "/"
    hit = app.routes.match(method, path)
    if hit is None:
        if app.routes.allowed_methods(path):
            raise MethodNotAllowed(f"{method} not allowed on {path}")
        raise NotFound(f"no route {path}")
    route, params = hit
    headers = {k[5:].lower().replace("_", "-"): v for k, v in environ.items() if k.startswith("HTTP_")}
    scheme, _, credentials = headers.get("authorization", "").partition(" ")
    user = tokens.resolve(app, credentials.strip()) if scheme.lower() == "bearer" else None
    if route.auth != "none":
        if user is None:
            raise AuthRequired("login required")
        if route.auth == "staff" and not roles.is_staff(user):
            raise Forbidden("staff only")
        if route.auth == "admin" and not roles.is_admin(user):
            raise Forbidden("admin only")
    query = dict(parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True))
    req = Request(app, method, path, params, query, _body(environ), headers, user)
    result = route.handler(req)
    return result if isinstance(result, Response) else Response(200, result)


def _body(environ: dict[str, Any]) -> Any:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length > MAX_BODY:
        raise ValidationError(f"body larger than {MAX_BODY} bytes")
    raw = environ["wsgi.input"].read(length) if length > 0 else b""
    if not raw.strip():
        return None
    try:
        body = json.loads(raw)
    except ValueError:
        raise ValidationError("body is not valid JSON") from None
    if not isinstance(body, dict):
        raise ValidationError("body must be a JSON object")
    return body
