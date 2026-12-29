"""A word index that SQLite keeps in step with its tables by itself. It holds words, not a second copy of the text."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Any

from . import crypto

ROOM = 8  # kinds that fit into one index


@dataclass(frozen=True)
class Source:
    table: str
    code: int  # its place in the index: a row is kept as rowid * ROOM + code
    title: str  # SQL, with {r} for the row
    body: str
    changes: str  # columns that matter


def setup(db: Any, sources: tuple[Source, ...]) -> None:
    """Make the index, and fill it once from what is already there."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='recall'").fetchone():
        return
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    try:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='recall'").fetchone():
            return  # another process was faster
        db.execute(
            "CREATE VIRTUAL TABLE recall USING fts5(title, body, content='', tokenize='porter unicode61 remove_diacritics 2')"
        )
        with contextlib.suppress(*crypto.ERRORS):  # SQLite before 3.42 does not have it
            db.execute("INSERT INTO recall(recall,rank) VALUES('secure-delete',1)")
        for s in sources:

            def add(r: str, s: Source = s) -> str:
                return f"{r}.rowid*{ROOM}+{s.code}, {s.title.format(r=r)}, {s.body.format(r=r)}"

            put = f"INSERT INTO recall(rowid,title,body) VALUES({add('new')});"
            drop = f"INSERT INTO recall(recall,rowid,title,body) VALUES('delete',{add('old')});"
            on = f"CREATE TRIGGER recall_{s.table}"
            db.execute(f"{on}_new AFTER INSERT ON {s.table} BEGIN {put} END")
            db.execute(f"{on}_gone AFTER DELETE ON {s.table} BEGIN {drop} END")
            db.execute(f"{on}_changed AFTER UPDATE OF {s.changes} ON {s.table} BEGIN {drop} {put} END")
            db.execute(f"INSERT INTO recall(rowid,title,body) SELECT {add(s.table)} FROM {s.table}")
    finally:
        db.commit()


def rows(db: Any, match: str, codes: set[int]) -> set[int]:
    found = {r[0] for r in db.execute("SELECT rowid FROM recall WHERE recall MATCH ?", (match,))}
    return found if len(codes) == ROOM else {r for r in found if r % ROOM in codes}
