"""One sqlite3 connection per app, with nested transactions.

- `with db.tx():` opens BEGIN IMMEDIATE at the outer level and a SAVEPOINT inside.
  An exception rolls back that level and propagates.
- Every write happens inside tx(). Checks that guard a write (overlap, quota, state)
  run in the same tx() as the write.
- `db.after_commit(fn)`: fn() runs after the outer transaction commits (dropped when
  its level rolls back). Use it for calls that leave the process, such as the payment gateway.
  Callbacks must not raise: tx() does not catch them, so the error would reach a caller
  whose change already committed (e.g. a cancel would answer 500). Catch inside fn.
- Times are stored as ISO text "YYYY-MM-DDTHH:MM:SS"; text order = time order.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

Params = Sequence[Any] | dict[str, Any]


class Database:
    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.RLock()
        self._depth = 0
        self._after: list[Callable[[], None]] = []

    @property
    def in_tx(self) -> bool:
        return self._depth > 0

    @contextmanager
    def tx(self) -> Iterator[Database]:
        with self._lock:
            depth = self._depth
            queued = len(self._after)
            self.conn.execute("BEGIN IMMEDIATE" if depth == 0 else f"SAVEPOINT sp{depth}")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if depth == 0:
                    self.conn.execute("ROLLBACK")
                    self._after.clear()
                else:
                    del self._after[queued:]
                    self.conn.execute(f"ROLLBACK TO sp{depth}")
                    self.conn.execute(f"RELEASE sp{depth}")
                raise
            self._depth -= 1
            if depth > 0:
                self.conn.execute(f"RELEASE sp{depth}")
                return
            self.conn.execute("COMMIT")
            pending, self._after = self._after, []
        for fn in pending:
            fn()

    def after_commit(self, fn: Callable[[], None]) -> None:
        """Run fn after the outer commit; outside a transaction, run it now."""
        if self.in_tx:
            self._after.append(fn)
        else:
            fn()

    def execute(self, sql: str, params: Params = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, params)

    def query(self, sql: str, params: Params = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: Params = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    def close(self) -> None:
        self.conn.close()
