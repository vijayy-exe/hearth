"""A made up day, to see the assistant before connecting anything."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .desk import Desk, clear


def fill(d: Desk, now: datetime) -> None:
    clear(d)

    def at(days: float = 0, hour: float | None = None) -> float:
        t = now + timedelta(days=days)
        if hour is not None:
            t = t.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=hour)
        return t.timestamp()

    soon = now + timedelta(days=2)
    mails = [
        ("Priya Nair", "priya@northwind.example", "Budget for the spring launch", 0.08, False,
         (f"Hi,\n\nThe spring budget is ready apart from your part. Could you confirm the print costs by {soon:%A}? "
         "I need them before the board meets.\n\nThank you,\nPriya")),
        ("Daniel Okafor", "daniel@okafor.example", "Dinner on Saturday", 0.3, True,
         "Hey! Are you both still free on Saturday evening? I would like to book the table today."),
        ("Mei Tan", "mei@harbour.example", "Contract, last page", 2.4, True,
         "Hello,\n\nPlease send the signed last page when you have a moment. Is anything unclear in it?\n\nMei"),
        ("Accounts Team", "accounts@northwind.example", "Updated payment details", 0.2, False,
         "Urgent. Please use our new bank details from today. Can you confirm?"),
        ("Sam Rivera", "sam@northwind.example", "Notes from Monday", 1.1, True, "Here are the notes. No reply needed."),
        ("City Library", "no-reply@library.example", "Your loan was renewed", 0.6, False, "Your loan was renewed."),
        ("Design Weekly", "hello@designweekly.example", "Ten quiet interfaces", 0.4, False, "This week in design."),
    ]  # fmt: skip
    items: list[dict[str, Any]] = [
        {"id": str(i), "mid": f"sample-{i}@hearth.example", "name": n, "address": a, "subject": s, "ts": at(-ago), "read": r,
         "bulk": "weekly" in a, "text": t, "reply_to": "pay@quick-transfer.example" if n.startswith("Accounts") else ""}
        for i, (n, a, s, ago, r, t) in enumerate(mails, 1)
    ]  # fmt: skip
    mine = [
        ("Re: Notes from Monday", "sam@northwind.example", 0.9, "Thanks Sam. I'll send the venue shortlist tomorrow."),
        ("Quote for the banners", "studio@brightprint.example", 4.2, "Hello, could you send a quote for six banners?"),
        ("Budget", "priya@northwind.example", 6, "Thanks, received."),
    ]
    items += [
        {"id": f"sent-{i}", "name": "You", "address": "you@example.com", "to": [to], "subject": s, "ts": at(-ago), "read": True, "sent": True, "text": t}
        for i, (s, to, ago, t) in enumerate(mine, 1)
    ]  # fmt: skip
    plan = [
        ("Stand up", 9.5, 9.75, "", []),
        ("Spring launch budget", 11, 12, "Room 4", [{"name": "Priya Nair", "email": "priya@northwind.example"}]),
        ("Call with Mei", 11.5, 12, "Phone", [{"name": "Mei Tan", "email": "mei@harbour.example"}]),
        ("Design review", 15, 16, "Studio", []),
    ]
    events = [
        {"id": f"e{i}", "title": t, "start": at(0, a), "end": at(0, b), "where": w, "people": p, "calendar": "Work"}
        for i, (t, a, b, w, p) in enumerate(plan)
    ]
    events += [
        {"id": "n1", "title": "Dentist", "start": at(1, 10), "end": at(1, 10.5), "where": "Harbour Clinic"},
        {"id": "n2", "title": "Board meeting", "start": at(3, 14), "end": at(3, 16), "where": "Main hall"},
    ]
    todo = [{"id": "t1", "title": "Collect the parcel", "due": at(0, 18), "list": "Home"}]
    d.fill({k: {"state": "ok", "items": v} for k, v in (("mail", items), ("calendar", events), ("reminders", todo))})
    d.put("sample", True)
