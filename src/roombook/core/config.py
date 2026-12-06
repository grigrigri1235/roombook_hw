"""Configuration: config/default.json deep-merged with overrides.

Plugin settings: defaults in src/roombook/plugins/<name>/config.json, overridden by
config["plugin_config"][<name>]. Read them with `app.config.plugin(name)`.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = Path(os.environ.get("ROOMBOOK_CONFIG_DIR", REPO_ROOT / "config"))
PLUGINS_DIR = Path(__file__).resolve().parents[1] / "plugins"
_MISSING = object()


def deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


class Config:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def get(self, dotted: str, default: Any = _MISSING) -> Any:
        """config.get("bookings.pay_within_minutes"). Missing key without default = KeyError."""
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                if default is _MISSING:
                    raise KeyError(f"config key missing: {dotted}")
                return default
            node = node[part]
        return node

    def plugin(self, name: str) -> dict[str, Any]:
        path = PLUGINS_DIR / name / "config.json"
        base = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return deep_merge(base, self.data.get("plugin_config", {}).get(name, {}))

    def path(self, dotted: str) -> Path:
        """A config value that is a path, resolved against the repo root."""
        p = Path(self.get(dotted))
        return p if p.is_absolute() else REPO_ROOT / p


def load_config(overrides: dict[str, Any] | None = None, config_dir: Path | None = None) -> Config:
    data = json.loads(((config_dir or CONFIG_DIR) / "default.json").read_text(encoding="utf-8"))
    return Config(deep_merge(data, overrides or {}))
