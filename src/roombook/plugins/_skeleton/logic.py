"""Plain Python, no HTTP. Replace these placeholders with your own functions."""

from __future__ import annotations

from typing import Any

from roombook.core.errors import ValidationError
from roombook.core.models import User
from roombook.core.registry import App


def greet(app: App, user: User, name: str) -> str:
    return f"Hello {name}, from {user.name}"


def add_note(app: App, user: User, text: str) -> dict[str, Any]:
    if not text.strip():
        raise ValidationError("text must not be empty")  # becomes HTTP 400 {"error": {"code": "invalid", ...}}
    notes = app.plugin_state("_skeleton").setdefault("notes", [])  # in memory; use a table to keep data
    notes.append(text)
    return {"id": len(notes), "user_id": user.id, "text": text}
