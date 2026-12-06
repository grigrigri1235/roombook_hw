"""HTTP layer: read the request, call one logic function, shape the JSON. A RoombookError raised in logic becomes its HTTP status."""

from __future__ import annotations

from roombook.core.registry import Request, Response
from roombook.plugins._skeleton import logic
from roombook.web import params


def hello(req: Request) -> Response:
    assert req.user is not None  # routes default to auth="user": a token is required
    name = params.query_required(req, "name")  # GET /_skeleton/hello?name=Dana ; 400 if missing
    text = logic.greet(req.app, req.user, name)  # insert your function here
    return Response(200, {"greeting": text})


def add_note(req: Request) -> Response:
    assert req.user is not None
    body = params.body_fields(req, "text")  # POST body {"text": "..."} ; 400 if missing
    note = logic.add_note(req.app, req.user, body["text"])  # insert your function here
    return Response(201, note)
