"""Skeleton plugin: copy this folder to plugins/<your_name>/, rename the paths in register,
replace the bodies in logic.py, replace demo() below, add <your_name> to config/plugins.txt.
routes.py does all the HTTP.
Copy tests/plugins/_skeleton/ the same way. Loaded only in tests (via the app_plugins fixture)."""

from __future__ import annotations

from roombook.core.registry import App
from roombook.plugins._skeleton import routes


def register(app: App) -> None:
    app.routes.add("GET", "/_skeleton/hello", routes.hello)
    app.routes.add("POST", "/_skeleton/notes", routes.add_note)
    # add your event handlers / jobs here (app.events.on, app.jobs.every)


def demo(app: App) -> None:
    """Optional: `python -m roombook.demo <your_name>` calls this. Replace it with a real demo."""
    print("_skeleton demo: replace demo(app) in this plugin's __init__.py with a short walk-through.")
