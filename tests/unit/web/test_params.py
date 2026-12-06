"""web.params: the public request helpers (bad input -> ValidationError -> 400 invalid)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from roombook.core.errors import ValidationError
from roombook.core.registry import App, Request
from roombook.web import params


def _req(app: App, query: dict[str, str] | None = None, body: Any = None) -> Request:
    return Request(app, "GET", "/x", {}, query or {}, body, {}, None)


def test_query_helpers(app: App) -> None:
    r = _req(app, {"n": "3", "b": "true", "d": "02/03/2026", "e": ""})
    assert params.query_int(r, "n") == 3 and params.query_int(r, "e", 7) == 7
    assert params.query_bool(r, "b") is True and params.query_bool(r, "missing") is None
    assert params.query_date(r, "d") == date(2026, 3, 2) and params.query_date(r, "e") is None
    assert params.query_required(r, "n") == "3"
    for fn, name in [(params.query_int, "b"), (params.query_bool, "n"), (params.query_date, "n"), (params.query_required, "e")]:
        with pytest.raises(ValidationError):
            fn(r, name)


def test_body_helpers(app: App) -> None:
    body = params.body_fields(_req(app, body={"a": "x", "n": 2, "f": True}), "a")
    assert params.opt_int(body, "n") == 2 and params.opt_bool(body, "f") and params.opt_str(body, "s", "d") == "d"
    with pytest.raises(ValidationError):
        params.opt_int(body, "f")  # a bool is not an int
    with pytest.raises(ValidationError):
        params.body_fields(_req(app, body={"a": ""}), "a")


def test_page_and_limits(app: App) -> None:
    resp = params.page(_req(app, {"limit": "2", "offset": "1"}), [1, 2, 3, 4], lambda i: i * 10)
    assert resp.body == [20, 30] and resp.headers["X-Total-Count"] == "4"
    with pytest.raises(ValidationError):
        params.limit_offset(_req(app, {"limit": "501"}))
