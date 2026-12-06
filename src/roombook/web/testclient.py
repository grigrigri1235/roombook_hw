"""In-process HTTP client over the WSGI app (no sockets). Used by tests and hidden tests."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from roombook.core.registry import App


@dataclass
class TestResponse:
    __test__ = False  # not a pytest class

    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body) if self.body else None


class Client:
    __test__ = False  # not a pytest class

    def __init__(self, app: App, token: str | None = None) -> None:
        self.app, self.token = app, token

    def as_user(self, token: str | None) -> Client:
        return Client(self.app, token)

    def request(self, method: str, path: str, *, json_body: Any = None, query: dict[str, Any] | None = None,
                headers: dict[str, str] | None = None, token: str | None = None) -> TestResponse:
        data = b"" if json_body is None else json.dumps(json_body).encode()
        environ: dict[str, Any] = {
            "REQUEST_METHOD": method.upper(), "PATH_INFO": path,
            "QUERY_STRING": urlencode(query or {}), "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(data)), "wsgi.input": io.BytesIO(data),
            "SERVER_NAME": "test", "SERVER_PORT": "80", "wsgi.url_scheme": "http",
        }
        if token or self.token:
            environ["HTTP_AUTHORIZATION"] = f"Bearer {token or self.token}"
        for k, v in (headers or {}).items():
            environ["HTTP_" + k.upper().replace("-", "_")] = v
        seen: dict[str, Any] = {}

        def start_response(status: str, hdrs: list[tuple[str, str]], exc_info: Any = None) -> None:
            seen["status"], seen["headers"] = int(status.split()[0]), dict(hdrs)

        body = b"".join(self.app(environ, start_response))
        return TestResponse(seen["status"], seen["headers"], body)

    def get(self, path: str, *, token: str | None = None, **query: Any) -> TestResponse:
        """GET with **query as the query string; `token` (keyword-only) authenticates, never goes in the query."""
        return self.request("GET", path, query=query, token=token)

    def post(self, path: str, json_body: Any = None, **kw: Any) -> TestResponse:
        return self.request("POST", path, json_body=json_body, **kw)

    def delete(self, path: str, **kw: Any) -> TestResponse:
        return self.request("DELETE", path, **kw)
