"""Apply NNN_name.sql files once each, per namespace ("core" or a plugin name).

Numbers are per namespace (no global numbering). Applied files are recorded in
schema_migrations(namespace, version). Each file runs in its own transaction.
Core files: storage/migrations/core/. Plugin files: plugins/<name>/migrations/.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from roombook.core import clock
from roombook.storage.db import Database

CORE_DIR = Path(__file__).parent / "migrations" / "core"
_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


def statements(script: str) -> list[str]:
    out, buf = [], ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip() and not all(ln.strip().startswith("--") or not ln.strip() for ln in buf.splitlines()):
        raise ValueError(f"unterminated SQL statement: {buf[:60]!r}")
    return out


def migrate(db: Database, namespace: str, directory: Path) -> list[str]:
    """Apply pending files from `directory`. Returns the file names applied."""
    db.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (namespace TEXT NOT NULL, version INTEGER NOT NULL, "
        "name TEXT NOT NULL, applied_at TEXT NOT NULL, PRIMARY KEY (namespace, version))"
    )
    done = {r["version"] for r in db.query("SELECT version FROM schema_migrations WHERE namespace = ?", (namespace,))}
    applied = []
    files = sorted(p for p in directory.glob("*.sql") if _NAME.match(p.name)) if directory.is_dir() else []
    for path in files:
        version = int(path.name[:3])
        if version in done:
            continue
        with db.tx():
            for stmt in statements(path.read_text(encoding="utf-8")):
                db.execute(stmt)
            db.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
                (namespace, version, path.name, clock.now().isoformat()),
            )
        applied.append(path.name)
    return applied
