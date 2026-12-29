"""One search over chats, notes, reminders, mail, calendar and indexed files. No model, and nothing leaves this Mac.

Each kind stays in the file it lives in, so mail is still never backed up. Rare words count more than common ones, and
the count is made over all kinds together, so that a mail and a file can be compared.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from .assistant import desk, when
from .assistant.model import Event, Mail, Todo
from .assistant.write import message_link
from .rag import STOP, Index, place
from .store.words import ROOM, rows

if TYPE_CHECKING:
    from .session import Session

KINDS = {
    "chat": "Chats", "mail": "Mail", "calendar": "Calendar", "reminder": "Reminders", "note": "Notes", "file": "Files",
}  # fmt: skip
CHAT, NOTE, REMINDER = 0, 1, 2  # as in store/db.py
SAID = {  # words that name a kind
    "chat": "chat chats asked answer answers conversation",
    "mail": "mail mails email emails inbox wrote sent",
    "calendar": "calendar meeting meetings event events appointment appointments schedule",
    "reminder": "reminder reminders remind todo todos task tasks",
    "note": "note notes",
    "file": "file files folder document documents",
}
NAMES = {w: kind for kind, words in SAID.items() for w in words.split()}
SMALL_TOO = """about all am any been can could did does done find get give had has have he her him his if into me our said say
she should show so some something anything tell than their them then there these they us we were will would your"""
SMALL = STOP | set(SMALL_TOO.split())
MOST_WORDS = 12
SHOWN = 240  # characters of text beside a result
READ = 6_000  # characters that a model gets, since a local one reads slowly


@dataclass
class Hit:
    kind: str
    title: str
    text: str
    ts: float | None
    where: str = ""  # who a mail is from, or which folder a file is in
    link: str = ""
    line: int = 1
    score: float = 0
    words: list[str] = field(default_factory=list)

    @property
    def parts(self) -> list[tuple[str, bool]]:
        return mark(" ".join(passage(self.text, self.words, SHOWN).split()), self.words)

    @property
    def head(self) -> list[tuple[str, bool]]:
        return mark(place(self.title, self.line) if self.kind == "file" else self.title, self.words)

    @property
    def label(self) -> str:
        """How an answer names it as its source."""
        day = f", {desk.day(self.ts)}" if self.ts else ""
        name = {"chat": "earlier chat", "note": "note", "reminder": "reminder", "calendar": "calendar"}.get(self.kind)
        return ((name + day) if name else self.title if self.kind == "file" else self.where + day).replace("]", " ")


def _pattern(words: list[str]) -> re.Pattern[str]:
    """Also finds other forms of a word: budgets for budget, printing for print."""

    def stem(w: str) -> str:
        cut = re.sub(r"(?:ings?|ed|es|s|e)$", "", w) if len(w) > 4 else w
        return re.escape(cut if len(cut) > 2 else w)

    each = "|".join(stem(w) + (r"\w{0,4}" if len(w) > 2 else "") for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"\b(?:{each})\b", re.IGNORECASE) if words else re.compile(r"(?!)")


def mark(text: str, words: list[str]) -> list[tuple[str, bool]]:
    out, at = [], 0
    for m in _pattern(words).finditer(text):
        out += [(text[at : m.start()], False), (m[0], True)]
        at = m.end()
    return [(t, hit) for t, hit in [*out, (text[at:], False)] if t]


def passage(text: str, words: list[str], size: int) -> str:
    """The part of a text with the most different words of the question."""
    if len(text) <= size:
        return text
    found = [(m.start(), m[0].lower()[:4]) for m in _pattern(words).finditer(text)][:400]
    best, start = 0, 0
    for i, (a, _) in enumerate(found):
        n = len({w for b, w in found[i : i + 40] if b < a + size * 0.8})
        if n > best:
            best, start = n, a
    start = max(0, min(start - size // 5, len(text) - size))
    if start:
        start = text.find(" ", start, start + 40) + 1 or start
    end = start + size
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _day(question: str, now: datetime) -> tuple[datetime | None, str]:
    """The day a question names, and the question without it."""
    if m := re.search(r"\byesterday\b", question, re.IGNORECASE):
        return now - timedelta(days=1), question[: m.start()] + question[m.end() :]
    if when.DATE.search(question) and (f := when.find(question, now)):
        a, b = f.spans[0]
        return f.when, question[:a] + question[b:]
    return None, question


def _words(question: str) -> list[str]:
    every = list(dict.fromkeys(w for w in re.findall(r"\w+", question.lower()) if len(w) < 60))
    return [w for w in every if w not in SMALL and (len(w) > 1 or w.isdigit())][:MOST_WORDS]


def find(
    s: Session,
    question: str,
    kinds: Collection[str] = (),
    k: int = 20,
    now: datetime | None = None,
    typing: bool = False,
    chat: str = "",
) -> list[Hit]:
    """Best first. Typing means that the last word may not be finished. Chat is a conversation to leave out."""
    now = now or datetime.now()
    want = set(kinds) or set(KINDS)
    day, rest = _day(question[:4000].replace("\0", " "), now)
    words = _words(rest)
    if not words and not day:
        return []
    about = {NAMES[w] for w in words if w in NAMES}
    d = desk.Desk(s) if want & {"mail", "calendar", "reminder"} and desk.path().exists() else None
    try:
        places: list[_Place] = [_Main(s, want), _Files(s, want), *([_Desk(d, want)] if d else [])]
        total = 1 + sum(p.count() for p in places)
        score: dict[tuple[int, int], float] = {}
        matched: dict[tuple[int, int], int] = {}
        for n, w in enumerate(words):
            half = typing and n == len(words) - 1 and len(w) > 2 and not rest[-1:].isspace()
            term = f'"{w}"' + ("*" if half else "")
            got = [(i, p.rows(term), p.rows(f"title:{term}")) for i, p in enumerate(places)]
            worth = math.log(1 + total / (1 + sum(len(a) for _, a, _ in got)))
            for i, rows_, titles in got:
                for r in rows_:
                    score[i, r] = score.get((i, r), 0) + worth * (1.5 if r in titles else 1)
                    matched[i, r] = matched.get((i, r), 0) + 1
        for key in score:
            score[key] *= 0.4 + 0.6 * matched[key] / len(words)
        if day:
            a = day.replace(hour=0, minute=0, second=0, microsecond=0)
            on = [
                (i, r) for i, p in enumerate(places) for r in p.on(a.timestamp(), (a + timedelta(days=1)).timestamp())
            ]
            for key in on:
                score[key] = score.get(key, 0) + math.log(1 + total / (1 + len(on))) * (0.6 if words else 1)
        for (i, r), v in score.items():
            if places[i].kind(r) in about:
                score[i, r] = v * 1.4
        out: list[Hit] = []
        for i, r in sorted(score, key=lambda key: (-score[key], key)):
            if len(out) >= k * 2:
                break
            if (h := places[i].load(r, chat)) and h.kind in want:
                age = abs(now.timestamp() - h.ts) / 86400 if h.ts else 365
                h.score, h.words = score[i, r] * (1 + 0.2 * math.exp(-age / 30)), words
                out.append(h)
        return sorted(out, key=lambda h: -h.score)[:k]
    finally:
        if d:
            d.close()


def passages(s: Session, question: str, kinds: Collection[str] = (), **kw: Any) -> list[tuple[str, int, str]]:
    """What a model gets to answer from: the best result nearly whole, of the others the part that matters."""
    out, left = [], READ
    found = find(s, question, kinds, 7, **kw)
    for n, h in enumerate(h for h in found if h.score >= found[0].score * 0.4):  # weak ones only cost time
        head = "" if h.kind in ("file", "note") else f"{h.title}\n"
        text = head + passage(h.text, h.words, 2_200 if n == 0 else 900)
        if len(text) > left:
            break
        left -= len(text)
        out.append((h.label, h.line if h.kind == "file" else 0, text))
    return out


class _Place(Protocol):
    """Where some kinds are kept. A row is known by its number there."""

    def count(self) -> int: ...
    def rows(self, match: str) -> set[int]: ...
    def kind(self, r: int) -> str: ...
    def on(self, a: float, b: float) -> list[int]: ...  # what belongs to a day
    def load(self, r: int, chat: str) -> Hit | None: ...


class _Main:
    """Chats, notes and Hearth's own reminders."""

    def __init__(self, s: Session, want: set[str]):
        self.db = s.store.db
        self.codes = {c for c, kind in ((CHAT, "chat"), (NOTE, "note"), (REMINDER, "reminder")) if kind in want}

    def count(self) -> int:
        return sum(
            self.db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("answers", "notes", "reminders")
        )

    def rows(self, match: str) -> set[int]:
        return rows(self.db, match, self.codes) if self.codes else set()

    def kind(self, r: int) -> str:
        return ("chat", "note", "reminder")[r % ROOM]

    def on(self, a: float, b: float) -> list[int]:
        out = []
        for code, table, col in ((CHAT, "answers", "ts"), (REMINDER, "reminders", "due")):
            if code in self.codes:
                q = f"SELECT id FROM {table} WHERE {col}>=? AND {col}<? ORDER BY id DESC LIMIT 50"
                out += [i * ROOM + code for (i,) in self.db.execute(q, (a, b))]
        return out

    def load(self, r: int, chat: str) -> Hit | None:
        i, code = divmod(r, ROOM)
        if code == CHAT:
            q = "SELECT json_extract(request,'$.prompt'),answer,ts,chat FROM answers WHERE id=? AND replaced=0"
            row = self.db.execute(q, (i,)).fetchone()
            if not row or (chat and row[3] == chat):
                return None
            return Hit("chat", row[0][:300], row[1], row[2], link=f"/?c={row[3]}" if row[3] else f"/answer/{i}")
        if code == NOTE:
            row = self.db.execute("SELECT text,ts FROM notes WHERE id=?", (i,)).fetchone()
            return Hit("note", row[0][:300], row[0], row[1]) if row else None
        row = self.db.execute("SELECT text,due,done FROM reminders WHERE id=?", (i,)).fetchone()
        return Hit("reminder", row[0], "Done" if row[2] else "", row[1], link="/today") if row else None


class _Desk:
    """Mail, calendar and Apple Reminders, from their own file."""

    def __init__(self, d: desk.Desk, want: set[str]):
        self.db = d.db
        self.want = {
            t for t, kind in (("mail", "mail"), ("calendar", "calendar"), ("reminders", "reminder")) if kind in want
        }
        self.known: dict[int, str] = {r: kind for r, kind in self.db.execute("SELECT rowid,kind FROM items")}

    def count(self) -> int:
        return len(self.known)

    def rows(self, match: str) -> set[int]:
        found = {r // ROOM for r in rows(self.db, match, set(range(ROOM)))}
        return {r for r in found if self.known.get(r) in self.want}

    def kind(self, r: int) -> str:
        return {"reminders": "reminder"}.get(self.known[r], self.known[r])

    def on(self, a: float, b: float) -> list[int]:
        at = "json_extract(body,'$.{}')".format
        q = (
            f"SELECT rowid,kind FROM items WHERE (kind='calendar' AND {at('start')}<? AND {at('end')}>?) OR "
            f"(kind='mail' AND {at('ts')}<? AND {at('ts')}>=?) OR (kind='reminders' AND {at('due')}<? AND {at('due')}>=?)"
        )
        return [r for r, kind in self.db.execute(q, (b, a) * 3) if kind in self.want]

    def load(self, r: int, chat: str) -> Hit | None:
        kind, body = self.db.execute("SELECT kind,body FROM items WHERE rowid=?", (r,)).fetchone()
        x = json.loads(body)
        if kind == "mail":
            m = Mail.model_validate(x)
            who = f"mail to {', '.join(m.to)}" if m.sent else f"mail from {m.who}"
            return Hit("mail", m.subject or "No subject", m.text, m.ts, who, message_link(m))
        if kind == "calendar":
            e = Event.model_validate(x)
            people = ", ".join(str(p.get("name") or p.get("email", "")) for p in e.people)
            clock = lambda ts: time.strftime("%H:%M", time.localtime(ts))
            hours = "all day" if e.all_day else f"{clock(e.start)} to {clock(e.end)}"
            lines = [f"{desk.day(e.start)}, {hours}", f"Where: {e.where}" * bool(e.where)]
            lines += [f"With: {people}" * bool(people), e.notes]
            return Hit("calendar", e.title, "\n".join(x for x in lines if x), e.start, link="/today")
        t = Todo.model_validate(x)
        return Hit("reminder", t.title, t.list, t.due, link="/today")


class _Files:
    """The folders that a person indexed."""

    def __init__(self, s: Session, want: set[str]):
        self.want = "file" in want
        self.db = Index(s.store).db

    def count(self) -> int:
        return self.db.execute("SELECT count(*) FROM chunks").fetchone()[0] if self.want else 0

    def rows(self, match: str) -> set[int]:
        if not self.want:
            return set()
        match = match.replace("title:", "path:") if match.startswith("title:") else f"{{text path}}:{match}"
        return {r[0] for r in self.db.execute("SELECT rowid FROM chunks WHERE chunks MATCH ?", (match,))}

    def kind(self, r: int) -> str:
        return "file"

    def on(self, a: float, b: float) -> list[int]:
        return []

    def load(self, r: int, chat: str) -> Hit | None:
        path, line, text, root = self.db.execute(
            "SELECT path,line,text,root FROM chunks WHERE rowid=?", (r,)
        ).fetchone()
        return Hit("file", path, text, None, Path(root).name, line=line)
