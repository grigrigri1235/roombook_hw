"""Plugin loading. A plugin is a package roombook.plugins.<name> with:
- register(app) (required): add routes, event handlers, hooks, nav items, jobs;
- demo(app) (optional): seed data and show the feature (python -m roombook.demo <name>);
- migrations/NNN_name.sql (optional): applied with namespace <name> before register();
- config.json (optional): defaults for app.config.plugin(<name>).
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

from roombook.core.errors import PluginError
from roombook.core.registry import App
from roombook.storage.migrate import migrate

PLUGINS_DIR = Path(__file__).parent


def read_plugins_txt(path: Path) -> list[str]:
    """Names in file order. Blank lines and '#' comments are ignored; duplicates kept once."""
    names: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        name = line.split("#", 1)[0].strip()
        if name and name not in names:
            names.append(name)
    return names


def available() -> list[str]:
    """Plugin folders on disk (folders with an __init__.py)."""
    return sorted(p.name for p in PLUGINS_DIR.iterdir() if (p / "__init__.py").is_file())


def load_plugins(app: App, names: list[str] | None) -> list[str]:
    """names None = read_plugins_txt(app.config.path("plugins_file")). For each name in
    order: import, migrate(namespace=name), `with app.owner_scope(name): register(app)`,
    append to app.plugins. A listed name with no folder = PluginError. Every folder on
    disk that is not loaded adds a line to app.startup_messages ("plugin folder 'x' is
    not listed in config/plugins.txt; not loaded") when names is None. Returns app.plugins."""
    from_file = names is None
    wanted = read_plugins_txt(app.config.path("plugins_file")) if names is None else list(names)
    on_disk = available()
    for name in wanted:
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", name) or name not in on_disk:
            raise PluginError(f"plugin {name!r} has no folder src/roombook/plugins/{name}/")
        if name in app.plugins:
            raise PluginError(f"plugin {name!r} loaded twice")
        module = importlib.import_module(f"roombook.plugins.{name}")
        register = getattr(module, "register", None)
        if not callable(register):
            raise PluginError(f"plugin {name!r} has no register(app)")
        migrate(app.db, name, PLUGINS_DIR / name / "migrations")
        with app.owner_scope(name):
            register(app)
        app.plugins.append(name)
    if from_file:
        for name in on_disk:
            if name not in app.plugins:
                app.startup_messages.append(f"plugin folder {name!r} is not listed in config/plugins.txt; not loaded")
    return app.plugins
