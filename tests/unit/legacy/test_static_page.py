"""The static page: files exist, ids and API paths used by app.js match the page and the
frozen route table, nothing builds HTML from strings. (Serving is web's job; checked if built.)"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from roombook.web import api
from roombook.web.testclient import Client

STATIC = Path(api.__file__).parent / "static"
JS = (STATIC / "app.js").read_text()
HTML = (STATIC / "index.html").read_text()


def _route_shapes() -> set[tuple[str, re.Pattern[str]]]:
    return {(m, re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", p) + "$")) for m, p, _a, _h in api.CORE_ROUTES}


def test_page_links_script_and_style() -> None:
    assert 'src="/static/app.js"' in HTML and 'href="/static/style.css"' in HTML
    assert (STATIC / "style.css").is_file()


def test_every_id_used_by_js_exists_in_html() -> None:
    used = set(re.findall(r'\$\("([\w-]+)"\)', JS))
    present = set(re.findall(r'id="([\w-]+)"', HTML))
    assert used and used <= present, used - present


def test_js_never_uses_innerhtml() -> None:
    assert "innerHTML" not in JS and "document.write" not in JS


def test_js_only_calls_frozen_routes() -> None:
    calls = re.findall(r'api\("(GET|POST)", "(/[\w/]*)', JS)
    assert len(calls) >= 8
    shapes = _route_shapes()
    for method, path in calls:
        # a trailing "/" means an id (and maybe an action) is appended in the JS
        probes = [path] if not path.endswith("/") else [path + s for s in ("x", "x/pay", "x/cancel", "x/checkin", "x/availability")]
        assert any(m == method and rx.match(p) for m, rx in shapes for p in probes), (method, path)


def test_page_covers_the_required_features() -> None:
    for needle in ("/rooms", "/availability", "/quotes", "/bookings", "/nav", "/users", "/me"):
        assert needle in JS, needle
    for action in ("pay", "cancel", "checkin"):
        assert action in JS
    for section in ("rooms", "bookings", "login", "nav"):
        assert f'id="{section}"' in HTML


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_parses() -> None:
    subprocess.run(["node", "--check", str(STATIC / "app.js")], check=True)


def test_served_by_web_when_built(client: Client) -> None:
    resp = client.get("/")
    if resp.status == 500:
        pytest.skip("web handlers not built yet")
    assert resp.status == 200 and b"<title>roombook</title>" in resp.body
    assert client.get("/static/app.js").body == (STATIC / "app.js").read_bytes()


def test_my_bookings_asks_only_for_own_bookings() -> None:
    """Audit #2: staff GET /bookings has no implicit user filter, so the page must send its own id."""
    assert 'api("GET", "/bookings?user_id=" + encodeURIComponent(state.user.id))' in JS


def test_session_survives_non_auth_errors() -> None:
    """Audit #24: only an auth_required reply drops the saved token."""
    assert "auth_required" in JS.split("async function loadSession")[1].split("setToken")[0]


def test_shared_client_js_loads_first_and_is_used(client: Client) -> None:
    shared = (STATIC / "roombook.js").read_text()
    assert HTML.index('src="/static/roombook.js"') < HTML.index('src="/static/app.js"')
    assert "token: () => localStorage.getItem(" in shared and "async api(method, path, body)" in shared
    assert "const api = rb.api;" in JS and "fetch(" not in JS  # the page uses the shared client
    assert client.get("/static/roombook.js").status == 200
    if shutil.which("node"):
        subprocess.run(["node", "--check", str(STATIC / "roombook.js")], check=True)
