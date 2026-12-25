"""Thumbs, flags, and turning a reviewed bad answer into an eval case."""

from __future__ import annotations

import json

from .evals import Case
from .store.db import Store
from .types import Request, Tier


class NothingToMark(Exception):
    pass


def last_id(store: Store) -> int:
    r = store.db.execute("SELECT max(id) FROM answers WHERE source != 'job'").fetchone()
    if not r[0]:
        raise NothingToMark("there is no saved answer yet")
    return r[0]


def mark(store: Store, how: str, reason: str = "", answer: int | None = None) -> str:
    """how is up, down or flag. A flag also counts as a thumbs down."""
    aid = answer or last_id(store)
    row = store.db.execute("SELECT model FROM answers WHERE id=?", (aid,)).fetchone()
    if not row:
        raise NothingToMark(f"no answer {aid}")
    if how == "flag":
        if not reason.strip():
            raise NothingToMark("say what was wrong, for example: ask flag wrong date")
        store.db.execute("UPDATE answers SET rating=-1, state='flagged', reason=? WHERE id=?", (reason.strip(), aid))
    else:
        store.db.execute("UPDATE answers SET rating=? WHERE id=?", (1 if how == "up" else -1, aid))
    store.db.commit()
    done = {"up": "thumbs up", "down": "thumbs down", "flag": "flagged, review it with: ask flags"}[how]
    return f"answer {aid} from {row[0]}: {done}"


def _flagged(store: Store, aid: int) -> tuple[str, str]:
    row = store.db.execute("SELECT request,tier FROM answers WHERE id=? AND state='flagged'", (aid,)).fetchone()
    if not row:
        raise NothingToMark(f"answer {aid} is not waiting for review")
    return row


def accept(store: Store, aid: int, contains: list[str], avoids: list[str]) -> str:
    """Make an eval case. It keeps the original tier, so a private case only ever runs locally."""
    if not contains and not avoids:
        raise NothingToMark("say what a good answer contains or avoids")
    raw, tier = _flagged(store, aid)
    req = Request.model_validate(json.loads(raw))
    case = Case(
        id=f"flagged-{aid}",
        suite="flagged",
        prompt=req.prompt,
        context=req.context,
        history=req.history,
        tier=Tier(tier),
        task=req.task,
        synthetic=False,
        contains=contains,
        avoids=avoids,
    )
    store.db.execute("INSERT OR REPLACE INTO eval_cases VALUES(?,?)", (case.id, case.model_dump_json()))
    store.db.execute("UPDATE answers SET state='accepted' WHERE id=?", (aid,))
    store.db.commit()
    return case.id


def reject(store: Store, aid: int) -> None:
    """The answer was fine after all, so its thumbs down goes too."""
    _flagged(store, aid)
    store.db.execute("UPDATE answers SET state='rejected', rating=0 WHERE id=?", (aid,))
    store.db.commit()
