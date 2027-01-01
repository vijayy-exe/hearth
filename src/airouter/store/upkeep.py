"""Retention, export and wipe."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .db import Store, today

DEFAULTS = {"answers_days": 90, "cache_days": 30, "jobs_days": 30, "ledger_days": 0}
WHERE = {
    # Kept: what waits for a review, and what a person pinned.
    "answers": "state != 'flagged' AND 'answer:'||id NOT IN (SELECT dst FROM edge WHERE kind='pinned')",
    "cache": "1",
    "jobs": "status IN ('done','failed')",
    "ledger": "1",
}
EXPORTED = [
    "answers",
    "edge",
    "notes",
    "projects",
    "reminders",
    "jobs",
    "ledger",
    "spend",
    "eval_cases",
    "eval_results",
    "audit",
]


def prune(store: Store, limits: dict, force: bool = False) -> dict[str, int]:
    """Delete rows past their limit, at most once a day. Zero keeps a table for ever. Audit is never pruned."""
    row = store.db.execute("SELECT value FROM meta WHERE key='pruned'").fetchone()
    if row and row[0] == today() and not force:
        return {}
    gone = {}
    store.db.execute("PRAGMA secure_delete=ON")
    for table, where in WHERE.items():
        days = int({**DEFAULTS, **limits}[f"{table}_days"])
        if days < 0:
            raise ValueError(f"{table}_days cannot be negative")
        if days:
            cur = store.db.execute(f"DELETE FROM {table} WHERE ts < ? AND {where}", (time.time() - days * 86400,))
            gone[table] = cur.rowcount
    store.db.execute("INSERT OR REPLACE INTO meta VALUES('pruned',?)", (today(),))
    store.db.commit()
    return gone


def export(store: Store, path: Path) -> dict[str, int]:
    """Write everything a person would want to keep as JSON. Refuses to replace a file."""
    data = {}
    for table in EXPORTED:
        cur = store.db.execute(f"SELECT * FROM {table}")
        cols = [c[0] for c in cur.description]
        data[table] = [dict(zip(cols, r, strict=True)) for r in cur]
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"exported": time.time(), **data}, f, indent=1)
    return {k: len(v) for k, v in data.items()}


def wipe(folder: Path) -> list[str]:
    """Delete the database files. Anything else in the folder is left alone."""
    gone = []
    for name in (f"{n}.db{end}" for n in ("hearth", "ai-router", "desk") for end in ("", "-wal", "-shm", "-journal")):
        p = folder / name
        if p.exists():
            p.unlink()
            gone.append(name)
    return gone
