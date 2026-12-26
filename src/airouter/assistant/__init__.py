"""A personal assistant that reads Mail, Calendar and Reminders on this Mac.

Rules find what matters and write the brief, a local model only writes drafts, and nothing here can send, change or delete
mail or events. See docs/ASSISTANT.md.
"""

from __future__ import annotations

import time
from datetime import datetime

from .. import jobs
from ..session import Session
from . import desk, reminders


def tick(now: datetime) -> bool:
    """Regular work of the background process. True while something is due within the hour, so it stays awake."""
    s = Session()
    try:
        store = s.store
        new = [r for r in reminders.due(store, now) if not r["told"]]
        if new:
            store.db.executemany("UPDATE reminders SET told=? WHERE id=?", [(now.timestamp(), r["id"]) for r in new])
            store.db.commit()
            jobs.say("A reminder is due." if len(new) == 1 else f"{len(new)} reminders are due.")
        soon = now.timestamp() + 3900
        awake = any(r["due"] and now.timestamp() < r["due"] < soon for r in reminders.open_(store))
        cfg = desk.settings(s)
        if not cfg["enabled"]:
            return awake
        d = desk.Desk(s)
        try:
            minutes = 2 if d.waiting() else max(5, int(cfg["refresh_minutes"]))
            stale = time.time() - max(d.get("refreshed") or 0, d.get("tried") or 0) > minutes * 60
            told = d.get("told") == f"{now:%Y-%m-%d}"
        finally:
            d.close()
        if stale:
            desk.refresh(s)
        at = str(cfg["brief_at"])
        if at and not told:
            begin = now.replace(hour=int(at[:2]), minute=int(at[3:]), second=0, microsecond=0)
            if now >= begin:
                d = desk.Desk(s)
                d.put("told", f"{now:%Y-%m-%d}")
                d.close()
                jobs.say("Your brief for today is ready.")
            awake = awake or now.timestamp() < begin.timestamp() < soon
        return awake
    finally:
        s.close()
