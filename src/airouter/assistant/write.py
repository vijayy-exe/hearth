"""What the Today page shows, and draft replies. A model on this Mac writes the drafts and only returns text."""

from __future__ import annotations

import re
import time
from datetime import datetime
from urllib.parse import quote

from ..session import Session
from ..types import Request, Tier
from . import reminders, think
from .desk import Desk, day, settings
from .model import Mail

HOW = {
    "yes": ("Agree", "Agree to what is asked."),
    "no": ("Decline", "Decline politely, without inventing a reason."),
    "time": ("Ask for time", "Say that a full answer will follow soon, without naming a date."),
    "ask": ("Ask a question", "Ask for the one detail that is most needed before answering."),
}


def tidy(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = re.sub(r"[*_`#]{1,3}", "", text)
    text = re.sub(
        r"[ \t]*\[(?:your|my|name|sender)[^\]\n]{0,30}\]", "", text, flags=re.IGNORECASE
    )  # such as [Your Name]
    return re.sub(r"\A\s*(?:subject:.*\n+|(?:here is|here's) .{0,60}:\s*\n)", "", text, flags=re.IGNORECASE).strip()


def desk_reading(d: Desk) -> dict | None:
    """How far a read that a person started has come. One that never ended does not count."""
    r = d.get("reading")
    return r if r and time.time() - r["since"] < 420 else None


def view(s: Session, d: Desk, now: datetime) -> dict:
    """Everything the Today page shows. Rules only, no model."""
    mails, sent, hidden = d.mails(), d.sent(), set(d.get("hidden", []))
    kept = [m for m in mails if m.id not in hidden]
    todos = [t for t in d.todos() if t.due and t.due < now.replace(hour=23, minute=59).timestamp()]
    events = d.events()
    v = {
        "now": now,
        "connected": settings(s)["enabled"],
        "sample": d.get("sample", False),
        "refreshed": d.get("refreshed"),
        "problems": d.get("problems", {}),
        "reading": desk_reading(d),
        "needs": think.needs(kept, sent, now),
        "deadlines": think.deadlines(kept, [m for m in sent if m.id not in hidden], now)[:8],
        "waiting": [m for m in think.waiting(mails, sent, now) if m.id not in hidden][:5],
        "quiet": sum(not think.from_person(m) and not m.read for m in mails),
        "unread": sum(not m.read for m in mails),
        "day": think.day(events, mails, now),
        "next": sorted(
            (e for e in events if e.start > now.replace(hour=23, minute=59).timestamp()), key=lambda e: e.start
        )[:4],
        "reminders": reminders.open_(s.store),
        "todos": sorted(todos, key=lambda t: t.due or 0),
    }
    return v | {"brief": think.brief(v)}


def facts(v: dict) -> str:
    """The day as plain lines, for the terminal."""
    out = [f"Today is {v['now']:%A %d %B}, {v['now']:%H:%M}."]
    out += [f"All day: {e.title}" for e in v["day"].all_day]
    out += [
        f"{datetime.fromtimestamp(e.start):%H:%M} to {datetime.fromtimestamp(e.end):%H:%M} {e.title}"
        + (f", {e.where}" if e.where else "")
        for e in v["day"].events
    ] or ["No meetings today."]
    out += [f"Clash: {a} and {b} overlap." for a, b in v["day"].clashes]
    out += [f"Free from {a:%H:%M} to {b:%H:%M}." for a, b in v["day"].free]
    out += [f"Needs an answer: {n.mail.who}, {n.mail.subject} ({', '.join(n.why)})" for n in v["needs"][:5]]
    out += [
        f"{'You promised' if x.mine else x.mail.who + ' asked'}, for {day(x.due.timestamp())}: {x.quote}"
        for x in v["deadlines"][:5]
    ]
    out += [f"No answer yet from {', '.join(m.to)} about {m.subject}" for m in v["waiting"]]
    end = v["now"].replace(hour=23, minute=59).timestamp()
    out += [
        f"Reminder: {r['text']}" + (f" at {datetime.fromtimestamp(r['due']):%H:%M}" if r["due"] else "")
        for r in v["reminders"]
        if (r["due"] or 0) <= end
    ]
    out += [f"Reminder: {t.title}" for t in v["todos"]]
    return "\n".join(out)


async def draft(s: Session, m: Mail, how: str, words: str) -> str:
    """Text for a reply. The person edits it and sends it from their own mail app."""
    what = f"Say this: {words.strip()[:500]}" if words.strip() else HOW[how][1]
    prompt = (
        f"Write a short, polite and natural reply to this mail from {m.name or 'the sender'}. {what} "
        "Write only the body, without a subject line, a signature or placeholders. Promise nothing else."
    )
    context = f"Subject: {m.subject}\n\n{think.own_text(m.text)}"
    req = Request(prompt=prompt, context=context, tier=Tier.private, untrusted=True)
    return tidy(await s.collect(req, use_cache=False))


def mailto(m: Mail, body: str) -> str:
    subject = m.subject if m.subject.lower().startswith("re:") else f"Re: {m.subject}"
    return f"mailto:{quote(think.answer_to(m), safe='@')}?subject={quote(subject)}&body={quote(body)}"


def message_link(m: Mail) -> str:
    """Opens the original in Apple Mail, or in Gmail if it came from there."""
    if m.box == "gmail":
        number = m.id.lstrip("gs")
        return f"https://mail.google.com/mail/#all/{int(number):x}" if number.isdecimal() else ""
    return (
        f"message:{quote('<' + m.mid.strip('<>') + '>', safe='') if not m.mid.startswith('<') else quote(m.mid, safe='')}"
        if m.mid
        else ""
    )
