"""Hearth's own reminders. They live in the main database, so they are backed up with it."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from ..store.db import Store
from . import when

COLS = ("id", "ts", "text", "due", "every", "done", "told")


def add(store: Store, text: str, now: datetime, due: datetime | None = None) -> int:
    r = when.Reminder(" ".join(text.split()), due) if due else when.reminder(text, now)
    q = "INSERT INTO reminders(ts,text,due,every) VALUES(?,?,?,?)"
    cur = store.db.execute(q, (time.time(), r.text[:300], r.due.timestamp() if r.due else None, r.every))
    store.db.commit()
    return int(cur.lastrowid or 0)


def open_(store: Store) -> list[dict]:
    q = f"SELECT {','.join(COLS)} FROM reminders WHERE done IS NULL ORDER BY due IS NULL, due, id"
    return [dict(zip(COLS, r, strict=True)) for r in store.db.execute(q)]


def due(store: Store, now: datetime) -> list[dict]:
    return [r for r in open_(store) if r["due"] and r["due"] <= now.timestamp()]


def done(store: Store, rid: int, now: datetime) -> None:
    """Finish it, or move a repeating one to its next time."""
    r = next((x for x in open_(store) if x["id"] == rid), None)
    if not r:
        return
    if r["every"] and r["due"]:
        t = when.after(datetime.fromtimestamp(r["due"]), r["every"])
        while t <= now:
            t = when.after(t, r["every"])
        store.db.execute("UPDATE reminders SET due=?, told=NULL WHERE id=?", (t.timestamp(), rid))
    else:
        store.db.execute("UPDATE reminders SET done=? WHERE id=?", (now.timestamp(), rid))
    store.db.commit()


def undo(store: Store, rid: int) -> None:
    store.db.execute("UPDATE reminders SET done=NULL WHERE id=?", (rid,))
    store.db.commit()


def snooze(store: Store, rid: int, now: datetime) -> None:
    """Tomorrow at nine."""
    t = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    store.db.execute("UPDATE reminders SET due=?, told=NULL WHERE id=? AND done IS NULL", (t.timestamp(), rid))
    store.db.commit()


def ics(r: dict) -> str:
    """One calendar event, to open in any calendar app."""

    def esc(t: str) -> str:
        t = t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
        return "\\n".join("".join(c for c in line if c.isprintable()) for line in t.splitlines())

    def stamp(ts: float) -> str:
        return f"{datetime.fromtimestamp(ts, UTC):%Y%m%dT%H%M%SZ}"

    start = r["due"] or time.time()
    rule = {"day": "DAILY", "week": "WEEKLY", "month": "MONTHLY", "weekday": "WEEKLY;BYDAY=MO,TU,WE,TH,FR"}
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Hearth//EN", "BEGIN:VEVENT"]
    lines += [f"UID:hearth-{r['id']}-{int(start)}", f"DTSTAMP:{stamp(time.time())}", f"DTSTART:{stamp(start)}"]
    lines += [f"DTEND:{stamp(start + 1800)}", f"SUMMARY:{esc(r['text'])}"]
    lines += [f"RRULE:FREQ={rule[r['every']]}"] if r["every"] in rule else []
    return "\r\n".join([*lines, "END:VEVENT", "END:VCALENDAR", ""])
