"""Works out what matters today. Plain rules, no model, so every result can say why."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import when
from .model import Event, Mail

ROBOT = re.compile(
    r"^(?:no.?reply|do.?not.?reply|notifications?|mailer-daemon|postmaster|bounces?|alerts?|news)\b", re.IGNORECASE
)
QUOTED = re.compile(
    r"^(?:On .{5,200}wrote:|-{2,}\s*(?:Original|Forwarded) Message|_{10,}|From: .+|Begin forwarded)",
    re.IGNORECASE | re.MULTILINE,
)
PROMISE = re.compile(r"\b(?:I['’]ll|I will|we['’]ll|we will|I['’]m going to|I am going to|I promise)\b", re.IGNORECASE)
REQUEST = re.compile(
    r"\b(?:please|can you|could you|would you|need(?:s|ed)?|due|deadline|submit|send|must|required)\b", re.IGNORECASE
)
URGENT = re.compile(r"\b(?:urgent|asap|as soon as possible|time.sensitive)\b", re.IGNORECASE)
SMALL = {"meeting", "call", "sync", "with", "from", "about", "this", "that", "your", "week", "update", "team", "chat"}
WAIT_DAYS = 3
WORK = (9, 18)


@dataclass
class Need:
    mail: Mail
    why: list[str]
    score: float
    careful: str = ""


@dataclass
class Deadline:
    quote: str
    due: datetime
    timed: bool
    mail: Mail
    mine: bool  # the account holder's own promise


@dataclass
class Day:
    all_day: list[Event]
    events: list[Event]
    clashes: list[tuple[str, str]]
    free: list[tuple[datetime, datetime]]
    read_first: dict[str, list[Mail]] = field(default_factory=dict)


def own_text(text: str) -> str:
    """Only what this writer wrote, without the messages quoted under it."""
    if m := QUOTED.search(text):
        text = text[: m.start()]
    return "\n".join(x for x in text.splitlines() if not x.lstrip().startswith(">"))


def sentences(text: str) -> list[str]:
    parts = (" ".join(x.split()) for x in re.split(r"(?<=[.!?])\s+|\n\s*\n|\n(?=[-*•])", own_text(text)))
    return [p for p in parts if 3 < len(p) < 400]


def thread(m: Mail) -> str:
    return re.sub(r"^(?:\s*(?:re|fwd?|aw|sv)\s*:)+", "", m.subject, flags=re.IGNORECASE).strip().lower()


def from_person(m: Mail) -> bool:
    return bool(m.address) and not m.bulk and not ROBOT.match(m.address)


def _domain(address: str) -> str:
    return ".".join(address.lower().rsplit("@", 1)[-1].split(".")[-2:])


def careful(m: Mail) -> str:
    """A warning when the sender may not be who it seems."""
    if m.reply_to and _domain(m.reply_to) != _domain(m.address):
        return f"Replies would go to a different address, {m.reply_to}"
    shown = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", m.name)
    if shown and _domain(shown[0]) != _domain(m.address):
        return f"The name shows {shown[0]}, but it came from {m.address}"
    return ""


def answer_to(m: Mail) -> str:
    """Where a reply goes. A reply address at another domain is not used by itself."""
    return m.reply_to if m.reply_to and _domain(m.reply_to) == _domain(m.address) else m.address


def _dates(m: Mail) -> list[tuple[str, when.Found]]:
    written = datetime.fromtimestamp(m.ts)
    return [(s, f) for s in sentences(m.text) if (f := when.find(s, written))]


def needs(mails: list[Mail], sent: list[Mail], now: datetime) -> list[Need]:
    """Mail from a person that seems to wait for an answer, most pressing first."""
    known = {a.lower() for m in sent for a in m.to}
    answered = {(thread(m), a.lower()): m.ts for m in sorted(sent, key=lambda m: m.ts) for a in m.to}
    newest: dict[tuple[str, str], Mail] = {}
    for m in sorted(mails, key=lambda m: m.ts):
        if from_person(m):
            newest[(thread(m), m.address.lower())] = m
    out = []
    for key, m in newest.items():
        if m.replied or answered.get(key, 0) > m.ts:
            continue
        why, score, own = [], 0.0, own_text(m.text)
        if "?" in own:
            why.append("asks a question")
            score += 3
        ahead = [f.when for s, f in _dates(m) if f.when.date() >= now.date() and (REQUEST.search(s) or "?" in s)]
        if ahead:
            why.append("names a date")
            score += 3 if min(ahead) - now < timedelta(days=2) else 2
        if m.flagged:
            why.append("you flagged it")
            score += 3
        if URGENT.search(m.subject + " " + own):
            why.append("says it is urgent")
            score += 1
        if score < 3:
            continue
        if m.address.lower() in known:
            why.append("you have written to them")
            score += 2
        if (days := int((now.timestamp() - m.ts) // 86400)) >= 2:
            why.append(f"waiting {days} days")
            score += 1
        if not m.read:
            why.append("unread")
            score += 0.5
        out.append(Need(m, why, score, careful(m)))
    return sorted(out, key=lambda n: (bool(n.careful), -n.score, -n.mail.ts))  # a suspicious one never leads


def deadlines(mails: list[Mail], sent: list[Mail], now: datetime) -> list[Deadline]:
    """Dates other people asked for and dates you promised, each with the sentence it comes from."""
    out: dict[tuple[str, str], Deadline] = {}
    for m, mine, pattern in [
        *((m, False, REQUEST) for m in mails if from_person(m) and not careful(m)),
        *((m, True, PROMISE) for m in sent),
    ]:
        for s, f in _dates(m):
            if pattern.search(s) and f.when.date() >= now.date():
                out.setdefault((thread(m), s), Deadline(s, f.when, f.timed, m, mine))
    return sorted(out.values(), key=lambda d: d.due)


def waiting(mails: list[Mail], sent: list[Mail], now: datetime) -> list[Mail]:
    """Questions you sent some days ago that nobody has answered."""
    back: dict[tuple[str, str], float] = {}
    for m in mails:
        key = (thread(m), m.address.lower())
        back[key] = max(back.get(key, 0), m.ts)
    last = {thread(m): m for m in sorted(sent, key=lambda m: m.ts)}
    old = now.timestamp() - WAIT_DAYS * 86400
    out = [
        m
        for key, m in last.items()
        if m.ts < old
        and 0 < len(m.to) <= 3
        and ("?" in own_text(m.text) or REQUEST.search(own_text(m.text)))
        and not any(back.get((key, a.lower()), 0) > m.ts for a in m.to)
    ]
    return sorted(out, key=lambda m: m.ts)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w{4,}", text.lower()) if w not in SMALL and not w.isdigit()}


def day(events: list[Event], mails: list[Mail], now: datetime) -> Day:
    """Today's events, the clashes and free time between them, and the mail that belongs to each."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    a, b = start.timestamp(), (start + timedelta(days=1)).timestamp()
    today = sorted((e for e in events if e.start < b and e.end > a), key=lambda e: (e.start, e.end))
    timed = [e for e in today if not e.all_day]
    clashes = [(x.title, y.title) for i, x in enumerate(timed) for y in timed[i + 1 :] if y.start < x.end]
    free, at = [], max(now.replace(second=0, microsecond=0), start.replace(hour=WORK[0]))
    close = start.replace(hour=WORK[1])
    for e in timed:
        begin, end = datetime.fromtimestamp(e.start), datetime.fromtimestamp(e.end)
        if min(begin, close) - at >= timedelta(minutes=30):
            free.append((at, min(begin, close)))
        at = max(at, end)
    if close - at >= timedelta(minutes=30):
        free.append((at, close))
    first = {}
    for e in timed:
        people = {str(p.get("email", "")).lower() for p in e.people} - {""}
        title = _words(e.title)
        hits = [
            m
            for m in sorted(mails, key=lambda m: -m.ts)
            if not m.bulk and (m.address.lower() in people or len(title & _words(m.subject)) >= min(2, len(title) or 9))
        ]
        if hits:
            first[e.id] = hits[:3]
    return Day([e for e in today if e.all_day], timed, clashes, free, first)


NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def count(n: int, word: str) -> str:
    return f"{NUMBERS[n] if n < 10 else n} {word}{'' if n == 1 else 's'}"


def brief(v: dict) -> str:
    """The day in a few sentences. Written by rules, so that it can never say something that is not true."""
    now, today = v["now"], v["day"]
    left = [e for e in today.events if e.end > now.timestamp()]
    clock = lambda ts: f"{datetime.fromtimestamp(ts):%H:%M}"
    out = []
    if not today.events:
        out.append("You have no meetings today.")
    elif not left:
        out.append("Your meetings for today are over.")
    elif left[0].start <= now.timestamp():
        more = (
            f", with {count(len(left) - 1, 'more meeting')} after it" if len(left) > 1 else ", your last meeting today"
        )
        out.append(f"You are in {left[0].title} until {clock(left[0].end)}{more}.")
    else:
        lead = (
            "You have one meeting left,"
            if len(left) == 1
            else f"You have {count(len(left), 'meeting')} left, starting with"
        )
        out.append(f"{lead} {left[0].title} at {clock(left[0].start)}.")
    titles = {e.title for e in left}
    if clash := next((c for c in today.clashes if set(c) <= titles), None):
        out.append(f"{clash[0]} and {clash[1]} overlap.")
    people = list(dict.fromkeys(n.mail.who for n in v["needs"] if not n.careful))
    if len(people) > 2:
        out.append(f"{people[0]}, {people[1]} and {count(len(people) - 2, 'other')} are waiting for your answer.")
    elif people:
        out.append(f"{' and '.join(people)} {'is' if len(people) == 1 else 'are'} waiting for your answer.")
    else:
        out.append("Nobody is waiting for an answer.")
    if own := next((d for d in v["deadlines"] if d.mine), None):
        days = (own.due.date() - now.date()).days
        if days < 2:
            out.append(
                f"You promised {own.mail.to[0] if own.mail.to else 'someone'} something for {'tomorrow' if days else 'today'}."
            )
    if left and today.free:
        a, b = max(today.free, key=lambda x: x[1] - x[0])
        out.append(f"Your longest free stretch is {a:%H:%M} to {b:%H:%M}.")
    if late := sum(1 for r in v["reminders"] if r["due"] and r["due"] <= now.timestamp()):
        out.append(f"{count(late, 'reminder')} {'is' if late == 1 else 'are'} due.".capitalize())
    if odd := sum(bool(n.careful) for n in v["needs"]):
        out.append(
            "One mail looks suspicious, so read it with care."
            if odd == 1
            else f"{odd} mails look suspicious, so read them with care."
        )
    return " ".join(out)
