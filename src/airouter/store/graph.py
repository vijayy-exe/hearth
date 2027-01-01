"""Links between saved things: which file an answer used, which earlier answers it was given, what replaced what.

The saved questions and answers stay the only copy of any text. A link holds two names and never words of a
conversation. Privacy tier, project and origin are never copied here either, so they cannot go out of date:
`context.py` reads them from the answer itself, each time. Links that come from answers can be built again.
"""

from __future__ import annotations

import json
import time
from typing import Any

# used: an answer and a file or page it read. recalled: an answer and an earlier one it was given.
# replaces: a person said that the first is the newer truth. pinned: a person wants it kept and found first.
SCHEMA = """
CREATE TABLE IF NOT EXISTS edge(src TEXT NOT NULL, kind TEXT NOT NULL, dst TEXT NOT NULL, ts REAL,
  PRIMARY KEY(src, kind, dst)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS edge_back ON edge(dst, kind);
CREATE INDEX IF NOT EXISTS answers_chat ON answers(chat, id);
CREATE TRIGGER IF NOT EXISTS edge_answer_gone AFTER DELETE ON answers BEGIN
  DELETE FROM edge WHERE src='answer:'||old.id; DELETE FROM edge WHERE dst='answer:'||old.id; END;
CREATE TRIGGER IF NOT EXISTS edge_note_gone AFTER DELETE ON notes BEGIN
  DELETE FROM edge WHERE src='note:'||old.id; DELETE FROM edge WHERE dst='note:'||old.id; END;
"""
ME = "me"  # the source of what a person decided


def join(db: Any, src: str, kind: str, dst: str, ts: float | None = None) -> None:
    db.execute("INSERT OR IGNORE INTO edge VALUES(?,?,?,?)", (src, kind, dst, ts or time.time()))


def cut(db: Any, src: str, kind: str, dst: str) -> bool:
    return bool(db.execute("DELETE FROM edge WHERE src=? AND kind=? AND dst=?", (src, kind, dst)).rowcount)


def add_answer(db: Any, aid: int, used: list[str], receipt: dict, ts: float) -> None:
    for ref in used:
        join(db, f"answer:{aid}", "used", ref, ts)
    for x in receipt.get("used", []):
        join(db, f"answer:{aid}", "recalled", x["ref"], ts)


def rebuild(db: Any) -> int:
    """Make every link again that comes from answers. What a person decided is left alone."""
    db.execute("DELETE FROM edge WHERE kind IN ('used','recalled')")
    have = {f"answer:{r[0]}" for r in db.execute("SELECT id FROM answers")}
    have |= {f"note:{r[0]}" for r in db.execute("SELECT id FROM notes")}
    q = "SELECT id,ts,json_extract(request,'$.used'),receipt FROM answers"
    for aid, ts, used, receipt in db.execute(q).fetchall():
        got = json.loads(receipt or "{}")
        got["used"] = [x for x in got.get("used", []) if x["ref"] in have]
        add_answer(db, aid, json.loads(used or "[]"), got, ts)
    db.commit()
    return db.execute("SELECT count(*) FROM edge").fetchone()[0]


def replaced(db: Any) -> dict[str, str]:
    """Old to new, as a person decided it."""
    return {old: new for new, old in db.execute("SELECT src,dst FROM edge WHERE kind='replaces'")}


def pinned(db: Any) -> set[str]:
    return {r[0] for r in db.execute("SELECT dst FROM edge WHERE src=? AND kind='pinned'", (ME,))}


def files(db: Any) -> list[tuple[int, str]]:
    """Answers and the names of the files they read."""
    q = "SELECT src,dst FROM edge WHERE kind='used' AND src LIKE 'answer:%' AND dst LIKE 'file:%'"
    return [(int(src[7:]), dst[5:]) for src, dst in db.execute(q)]
