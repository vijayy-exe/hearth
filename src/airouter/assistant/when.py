"""Dates and times written in plain English."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
    r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
DAY = "|".join(DAYS)
COUNT = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
DATE = re.compile(
    rf"""\b(?:(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})
    |(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m1>{MONTH})\b(?:,?\s+(?P<y1>20\d\d))?
    |(?P<m2>{MONTH})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y2>20\d\d))?
    |(?P<rel>day\s+after\s+tomorrow|today|tonight|tomorrow)
    |in\s+(?P<n>\d{{1,3}}|an?|one|two|three|four|five)\s+(?P<unit>minute|min|hour|day|week|month)s?
    |(?P<end>end\s+of\s+(?:the\s+)?(?:day|week|month)|eod|eow)
    |next\s+(?P<nextweek>week)
    |(?:(?:next|this|coming)\s+)?(?P<dow>{DAY}))\b""",
    re.IGNORECASE | re.VERBOSE,
)
TIME = re.compile(
    r"\b(?:(?P<h>\d{1,2})(?:[:.](?P<mi>[0-5]\d))?\s*(?P<ap>am|pm)|(?P<h24>[01]?\d|2[0-3]):(?P<m24>[0-5]\d)"
    r"|(?P<word>noon|midnight)|(?<=at )(?P<bare>1[0-2]|[1-9]))\b",
    re.IGNORECASE,
)
EVERY = re.compile(rf"\b(?:every\s+(?P<e>day|weekday|week|month|{DAY})|(?P<ly>daily|weekly|monthly))\b", re.IGNORECASE)
JOIN = r"(?:\b(?:on|at|by|from|before)\s*)?"


@dataclass
class Found:
    when: datetime
    timed: bool
    spans: list[tuple[int, int]]


@dataclass
class Reminder:
    text: str
    due: datetime | None
    every: str = ""


def _month_day(day: int, name: str, year: str | None, now: datetime) -> datetime | None:
    month = MONTHS.index(name[:3].lower()) + 1
    try:
        got = datetime(int(year or now.year), month, day)
        # A date without a year that is well past means next year.
        return got if year or got >= now - timedelta(days=60) else got.replace(year=now.year + 1)
    except ValueError:
        return None


def _date(m: re.Match[str], now: datetime) -> tuple[datetime | None, bool]:
    """The day, and whether the words already gave an exact time."""
    zero = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if m["iso"]:
        try:
            return datetime.fromisoformat(m["iso"]), False
        except ValueError:
            return None, False
    if m["m1"] or m["m2"]:
        return _month_day(int(m["d1"] or m["d2"]), m["m1"] or m["m2"], m["y1"] or m["y2"], now), False
    if m["rel"]:
        word = " ".join(m["rel"].lower().split())
        return zero + timedelta(days={"tomorrow": 1, "day after tomorrow": 2}.get(word, 0)), False
    if m["unit"]:
        n, unit = COUNT.get(m["n"].lower()) or int(m["n"]), m["unit"].lower()
        if unit == "month":
            return add_months(now, n), False
        step = {"minute": 1, "min": 1, "hour": 60, "day": 1440, "week": 10080}[unit]
        return now + timedelta(minutes=n * step), step < 1440
    if m["end"]:
        word = m["end"].lower()
        if "month" in word:
            return zero.replace(day=calendar.monthrange(now.year, now.month)[1]), False
        return (zero + timedelta(days=(4 - now.weekday()) % 7) if word == "eow" or "week" in word else zero), False
    if m["nextweek"]:
        return zero + timedelta(days=7 - now.weekday()), False
    ahead = (DAYS.index(m["dow"].lower()) - now.weekday()) % 7 or 7
    return zero + timedelta(days=ahead), False


def _time(m: re.Match[str]) -> tuple[int, int] | None:
    if m["word"]:
        return (12, 0) if m["word"].lower() == "noon" else (23, 59)
    if m["h24"]:
        return int(m["h24"]), int(m["m24"])
    if m["bare"]:  # "at 5" is the afternoon, "at 9" the morning
        h = int(m["bare"])
        return (h + 12 if h < 8 else h), 0
    h = int(m["h"])
    if not 1 <= h <= 12:
        return None
    return h % 12 + (12 if m["ap"].lower() == "pm" else 0), int(m["mi"] or 0)


def add_months(t: datetime, n: int) -> datetime:
    y, m = divmod(t.month - 1 + n, 12)
    year, month = t.year + y, m + 1
    return t.replace(year=year, month=month, day=min(t.day, calendar.monthrange(year, month)[1]))


def find(text: str, now: datetime) -> Found | None:
    """The first date in the text, with a time when one is given. A time alone means its next occurrence."""
    day, exact, spans = None, False, []
    for m in DATE.finditer(text):
        day, exact = _date(m, now)
        if day:
            spans.append(m.span())
            evening = (m["rel"] or "").lower() == "tonight"
            break
    if exact and day:
        return Found(day.replace(second=0, microsecond=0), True, spans)
    clock = None
    for t in TIME.finditer(text):
        inside = any(a <= t.start() < b for a, b in spans)
        if not inside and (clock := _time(t)):
            spans.append(t.span())
            break
    if day is None and clock is None:
        return None
    hour, minute = clock or ((20, 0) if day and evening else (9, 0))
    got = (day or now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day is None and got <= now:
        got += timedelta(days=1)
    return Found(got, clock is not None, spans)


def after(t: datetime, every: str) -> datetime:
    """The next time in a rhythm."""
    if every == "month":
        return add_months(t, 1)
    t += timedelta(days=7 if every == "week" else 1)
    while every == "weekday" and t.weekday() > 4:
        t += timedelta(days=1)
    return t


def reminder(text: str, now: datetime) -> Reminder:
    """Split "call Ravi tomorrow 5pm" into what and when."""
    every, spans, rest = "", [], text
    if m := EVERY.search(text):
        word = (m["e"] or m["ly"]).lower()
        every = {"daily": "day", "weekly": "week", "monthly": "month"}.get(word, "week" if word in DAYS else word)
        rest = text[: m.start()] + (m["e"] if word in DAYS else " " * len(m[0])).ljust(len(m[0])) + text[m.end() :]
        spans.append(m.span())
    found = find(rest, now)
    due = found.when if found else None
    if every and due is None:
        due = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if due:
        spans += found.spans if found else []
        while due <= now:  # already gone today, so the next one is meant
            due = after(due, every or "day")
        while every == "weekday" and due.weekday() > 4:
            due += timedelta(days=1)
    for a, b in sorted(spans, reverse=True):
        head = re.sub(JOIN + r"$", "", text[:a], flags=re.IGNORECASE)
        text = head + " " + text[b:]
    return Reminder(" ".join(text.split()).strip(" ,.-") or "Reminder", due, every)
