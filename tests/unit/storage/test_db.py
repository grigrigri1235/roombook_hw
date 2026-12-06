"""storage.db: after_commit callbacks run after the outer commit and die with their level."""

from __future__ import annotations

import pytest

from roombook.storage.db import Database


def test_after_commit_runs_after_outer_commit_and_drops_on_rollback() -> None:
    db, ran = Database(":memory:"), []
    db.after_commit(lambda: ran.append("now"))  # outside a tx: runs at once
    with db.tx():
        db.after_commit(lambda: ran.append("outer"))
        with pytest.raises(RuntimeError), db.tx():
            db.after_commit(lambda: ran.append("savepoint"))
            raise RuntimeError("inner fails")
        with db.tx():
            db.after_commit(lambda: ran.append("inner ok"))
        assert ran == ["now"]  # nothing before the outer commit
    assert ran == ["now", "outer", "inner ok"]
    with pytest.raises(RuntimeError), db.tx():
        db.after_commit(lambda: ran.append("rolled back"))
        raise RuntimeError("outer fails")
    assert ran == ["now", "outer", "inner ok"] and not db.in_tx
    db.close()
