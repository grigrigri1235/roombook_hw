"""The _skeleton plugin, loaded via the app_plugins fixture. Copy this file."""

from __future__ import annotations

import pytest


@pytest.fixture
def app_plugins():
    return ["_skeleton"]


def test_hello_route(client, make_user):
    user, token = make_user()
    r = client.get("/_skeleton/hello", token=token, name="Dana")
    assert (r.status, r.json) == (200, {"greeting": f"Hello Dana, from {user['name']}"})
    assert client.get("/_skeleton/hello", token=token).status == 400  # name missing


def test_notes_route(client, make_user):
    _, token = make_user()
    r = client.post("/_skeleton/notes", {"text": "hi"}, token=token)
    assert (r.status, r.json["text"]) == (201, "hi")
    assert client.post("/_skeleton/notes", {"text": " "}, token=token).status == 400
    assert client.post("/_skeleton/notes", {"text": "hi"}).status == 401  # no token


def test_demo_runs(capsys):
    from roombook.demo import main

    assert main(["_skeleton"]) == 0
    assert "demo" in capsys.readouterr().out
