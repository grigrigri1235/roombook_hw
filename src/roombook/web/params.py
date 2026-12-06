"""Public request helpers for core and plugin handlers. Bad input raises ValidationError
(-> 400 "invalid"). Body helpers take the JSON body dict; query helpers take the Request.

- body_fields(req, *names): the body, each name a non-empty string;
- opt_str / opt_int / opt_bool(body, name, default): typed optional body fields (bool is never an int);
- query_int / query_bool / query_date / query_required(req, name): typed query values
  ("true"/"false" only for booleans, DD/MM/YYYY for dates); empty = missing;
- limit_offset(req) and page(req, items, render): limit/offset paging (default limit 100,
  max 500); page() puts the full count in the X-Total-Count header.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from roombook.bookings import dates
from roombook.core.errors import ValidationError
from roombook.core.registry import Request, Response

DEFAULT_LIMIT, MAX_LIMIT = 100, 500


def body_fields(req: Request, *names: str) -> dict[str, Any]:
    """The JSON body, with each name present as a non-empty string."""
    body = req.body or {}
    for n in names:
        if not isinstance(body.get(n), str) or not body[n]:
            raise ValidationError(f"field {n!r} is required (string)")
    return body


def opt_str(body: dict[str, Any], name: str, default: str = "") -> str:
    value = body.get(name, default)
    if not isinstance(value, str):
        raise ValidationError(f"{name} must be a string")
    return value


def opt_int(body: dict[str, Any], name: str, default: int | None = None) -> int | None:
    value = body.get(name, default)
    if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
        raise ValidationError(f"{name} must be an integer")
    return value


def opt_bool(body: dict[str, Any], name: str, default: bool = False) -> bool:
    value = body.get(name, default)
    if not isinstance(value, bool):
        raise ValidationError(f"{name} must be true or false")
    return value


def query_int(req: Request, name: str, default: int | None = None) -> int | None:
    text = req.query.get(name)
    if text is None or text == "":
        return default
    try:
        return int(text)
    except ValueError:
        raise ValidationError(f"{name} must be an integer") from None


def query_bool(req: Request, name: str) -> bool | None:
    text = req.query.get(name)
    if text is None or text == "":
        return None
    if text not in ("true", "false"):
        raise ValidationError(f'{name} must be "true" or "false"')
    return text == "true"


def query_date(req: Request, name: str, default: date | None = None) -> date | None:
    text = req.query.get(name)
    return dates.parse_api_date(text) if text else default


def query_required(req: Request, name: str) -> str:
    text = req.query.get(name, "")
    if not text:
        raise ValidationError(f"query {name!r} is required")
    return text


def limit_offset(req: Request) -> tuple[int, int]:
    limit, offset = query_int(req, "limit", DEFAULT_LIMIT), query_int(req, "offset", 0)
    assert limit is not None and offset is not None
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise ValidationError(f"limit must be 1..{MAX_LIMIT} and offset >= 0")
    return limit, offset


def page(req: Request, items: list[Any], render: Callable[[Any], Any]) -> Response:
    """A page of `items` (limit/offset from the query), rendered one by one."""
    limit, offset = limit_offset(req)
    body = [render(i) for i in items[offset : offset + limit]]
    return Response(200, body, {"X-Total-Count": str(len(items))})
