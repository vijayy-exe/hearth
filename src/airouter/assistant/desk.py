"""A private copy of recent mail and events, in its own file. It is never backed up, since it can be read again."""

from __future__ import annotations

import fcntl
import json
import math
import os
import re
import time
from collections import Counter
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from ..config import data_dir
from ..session import Session
from ..store import crypto
from . import connect, gmail
from .model import Event, Mail, Todo

KINDS: dict[str, type[BaseModel]] = {"mail": Mail, "calendar": Event, "reminders": Todo}
DEFAULTS = {"enabled": False, "mail": True, "calendar": True, "reminders": True, "brief_at": "08:00"}
DEFAULTS |= {"mail_days": 14, "refresh_minutes": 15, "gmail": False}
AHEAD = 14
MOST = 80
TRIES = 3
STATES = {
    "closed": "Mail is not open, so new mail is not seen yet.",
    "denied": "macOS has not allowed this. Open System Settings, Privacy & Security, and allow Hearth Assistant.",
    "unasked": "Hearth was updated, so macOS has to ask you again. Press Read again and allow it.",
    "slow": "It took too long to answer.",
    "failed": "It could not be read.",
    "signin": "Google did not accept the app password. Make a new one and run in a terminal: ask gmail on",
    "offline": "Gmail could not be reached. What was read before is still here.",
    "unset": "No Gmail password is saved. In a terminal, run: ask gmail on",
}


def path():
    return data_dir() / "desk.db"


def forget() -> None:
    for end in ("", "-wal", "-shm", "-journal"):
        path().with_name(path().name + end).unlink(missing_ok=True)


def settings(s: Session) -> dict[str, Any]:
    return {**DEFAULTS, **s.policy.get("assistant", {})}


class Desk:
    def __init__(self, s: Session):
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if p.exists() and p.stat().st_size and crypto.is_encrypted(p) != bool(s.db_key):
            forget()  # the main database was encrypted or decrypted since
        try:
            self._open(p, s.db_key)
        except (crypto.CryptoError, *crypto.ERRORS) as e:
            if isinstance(e, crypto.LOCKED):
                raise
            forget()
            self._open(p, s.db_key)

    def _open(self, p, key: str | None) -> None:
        old = os.umask(0o077)
        try:
            self.db = crypto.connect(p, key)
            self.db.execute("PRAGMA secure_delete=ON")
            self.db.execute("CREATE TABLE IF NOT EXISTS items(kind TEXT, id TEXT, body TEXT, PRIMARY KEY(kind,id))")
            self.db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            self.db.commit()
        finally:
            os.umask(old)

    def close(self) -> None:
        self.db.close()

    def get(self, key: str, other: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else other

    def put(self, key: str, value: Any) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, json.dumps(value)))
        self.db.commit()

    def _items(self, kind: str) -> list[dict]:
        return [json.loads(r[0]) for r in self.db.execute("SELECT body FROM items WHERE kind=?", (kind,))]

    def every_mail(self) -> list[Mail]:
        return [Mail.model_validate(x) for x in self._items("mail")]

    def mails(self) -> list[Mail]:
        return [m for m in self.every_mail() if not m.sent]

    def sent(self) -> list[Mail]:
        return [m for m in self.every_mail() if m.sent]

    def events(self) -> list[Event]:
        return [Event.model_validate(x) for x in self._items("calendar")]

    def todos(self) -> list[Todo]:
        return [Todo.model_validate(x) for x in self._items("reminders")]

    def fill(self, got: dict, days: int = 14, live: bool = False, also: dict | None = None) -> None:
        """Take in what the helper read. A part that could not be read keeps its last good copy.

        Live means that the helper is still reading. Also is what went wrong elsewhere."""
        problems = dict(also or {})
        for kind, shape in KINDS.items():
            part = got.get(kind)
            if not isinstance(part, dict):
                continue
            if part.get("state") != "ok":
                problems[kind] = STATES.get(str(part.get("state")), STATES["failed"])
                continue
            if part.get("took"):
                self.put("took", part["took"])  # how many mails and seconds, to see where a slow read got stuck
            old = {x["id"]: x for x in self._items(kind)}
            whole = not live and part.get(
                "whole", True
            )  # a read that stopped early says nothing about what it did not reach
            first = time.time() - days * 86400
            rows = {} if whole else {i: json.dumps(x) for i, x in old.items() if x.get("ts", first) >= first}
            for i in part.get("gone", []):
                rows.pop(i, None)
            if kind == "mail" and not live:
                self.put("partial", not whole)
            for raw in part.get("items", []):
                if isinstance(raw, dict) and raw.get("known"):
                    if not (was := old.get(str(raw.get("id")))):
                        continue
                    raw = {**was, **raw, "bulk": raw.get("bulk") or was.get("bulk", False)}
                if isinstance(raw, dict) and raw.get("text", "") is None:
                    was = old.get(str(raw.get("id")), {})
                    raw = {**raw, "text": was.get("text", ""), "bulk": raw.get("bulk") or was.get("bulk", False)}
                try:
                    item = shape.model_validate(raw)
                except ValidationError:
                    continue
                if isinstance(item, Mail) and not item.text:
                    item.tries = old.get(item.id, {}).get("tries", 0) + bool(raw.get("tried") and not live)
                rows[item.id] = item.model_dump_json()  # type: ignore[attr-defined]
            self.db.execute("DELETE FROM items WHERE kind=?", (kind,))
            self.db.executemany("INSERT INTO items VALUES(?,?,?)", [(kind, i, b) for i, b in rows.items()])
        self.db.commit()
        if live:
            return
        self.put("problems", problems)
        self.put("refreshed", time.time())

    def waiting(self) -> bool:
        """True while there are mails or texts that there was no time for, and Mail did answer last time."""
        if "mail" in self.get("problems", {}):
            return False
        return self.get("partial", False) or any(not m.text and not m.tries for m in self.every_mail())

    def search(self, question: str, k: int = 6) -> list[tuple[str, int, str]]:
        """Mail and events that share the rarest words with the question, as (label, line, text)."""
        docs = [
            (
                f"{'mail to ' + ', '.join(m.to) if m.sent else 'mail from ' + m.who}, {day(m.ts)}",
                f"Subject: {m.subject}\nFrom: {m.name} {m.address}\n{m.text}",
                m.ts,
            )
            for m in self.every_mail()
        ]
        for e in self.events():
            people = ", ".join(str(p.get("name") or p.get("email", "")) for p in e.people)
            hour = (
                "all day"
                if e.all_day
                else f"{datetime.fromtimestamp(e.start):%H:%M} to {datetime.fromtimestamp(e.end):%H:%M}"
            )
            text = f"Event: {e.title}\nWhen: {day(e.start)}, {hour}\nWhere: {e.where}\nWith: {people}\n{e.notes}"
            docs.append((f"calendar, {day(e.start)}", text, e.start))
        words = {w for w in re.findall(r"\w{2,}", question.lower())}
        bags = [set(re.findall(r"\w{2,}", (a + " " + b).lower())) for a, b, _ in docs]
        seen = Counter(w for bag in bags for w in bag)
        scored = [
            (sum(math.log(1 + len(docs) / seen[w]) for w in words & bag), ts, label, text)
            for bag, (label, text, ts) in zip(bags, docs, strict=True)
        ]
        best = sorted((x for x in scored if x[0] > 0), reverse=True)[:k]
        return [(label.replace("]", " "), 1, text[:2500]) for _, _, label, text in best]


def day(ts: float) -> str:
    return f"{datetime.fromtimestamp(ts):%a %d %b}"


def refresh(s: Session, ask: bool = False) -> str:
    """Read Mail, Calendar and Reminders again. Returns a problem in plain words, or nothing."""
    cfg = settings(s)
    if not cfg["enabled"]:
        return "not connected"
    data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    with (data_dir() / "desk.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return "already reading, try again in a moment"
        d, bad = Desk(s), {}
        direct = bool(cfg["gmail"] and cfg["mail"])
        try:
            if d.get("sample"):
                clear(d)
            job: dict[str, Any] = {k: bool(cfg[k]) for k in KINDS}
            job |= {
                "days": int(cfg["mail_days"]),
                "ahead": AHEAD,
                "most": MOST,
                "ask": ask,
                "seconds": 150 if ask else 40,
            }
            began = time.time()
            here: dict[str, Any] = {"since": began, "found": 0, "texts": False, "gmail": direct}
            if direct:
                job["mail"] = False
                here["found"] = from_gmail(d, job["days"], ask, here)
                bad = d.get("problems", {})
                if not job["calendar"] and not job["reminders"]:
                    return ""
                here["texts"] = True  # the page can show the mails while the calendar is read
            else:
                d.db.execute("DELETE FROM items WHERE kind='mail' AND json_extract(body,'$.box')='gmail'")
                d.db.commit()
            mails = d.every_mail()
            job["known"] = [m.id for m in mails if m.text or m.tries >= TRIES]
            first = time.time() - job["days"] * 86400
            job["have"] = [{"id": m.id, "box": m.box, "ts": m.ts} for m in mails if m.box and m.ts > first]
            job["again"] = [m.id for m in mails if m.tries]
            if not ask:
                d.fill(connect.run(job, 90), job["days"], also=bad)
                return ""

            def live(got: dict) -> None:
                d.fill(got, job["days"], live=True)
                part = got.get("mail", {})
                new = [x for x in part.get("items", []) if not x.get("known")]
                texts = "all" in part.get("took", {})  # the mails are found, their texts are being read
                d.put("reading", here if direct else here | {"found": len(new), "texts": texts})

            live({})
            d.fill(connect.run(job, 300, live), job["days"], also=bad)
            return ""
        except connect.HelperError as e:
            d.put("tried", time.time())  # so the background process waits before it tries again
            d.put("problems", bad | {"calendar and reminders" if direct else "mail and calendar": str(e)})
            return str(e)
        finally:
            if ask:
                d.put("reading", None)
            d.close()


def from_gmail(d: Desk, days: int, ask: bool, here: dict) -> int:
    """Read Gmail into the desk. Returns how many mails were new."""
    login, new = gmail.saved(), 0

    def live(part: dict) -> None:
        nonlocal new
        new = sum(not x.get("known") for x in part["items"])
        d.fill({"mail": part}, days, live=True)
        if ask:
            d.put("reading", here | {"found": new})

    state = "" if login else "unset"
    if d.get("refused") and not ask:
        state = "signin"  # many wrong tries can lock an account, so only a person tries again
    if ask:
        d.put("reading", here)
    part: dict[str, Any] = {"state": state}
    if login and not state:
        known = {m.id for m in d.every_mail() if m.text or m.tries}
        try:
            part = gmail.read(login, days, known, live)
        except gmail.GmailError as e:
            part = {"state": str(e)}
        d.put("refused", part["state"] == "signin")
    d.fill({"mail": part}, days)
    return new


def clear(d: Desk) -> None:
    d.db.execute("DELETE FROM items")
    d.db.execute("DELETE FROM meta")
    d.db.commit()
