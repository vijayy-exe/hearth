"""Exact answers without a model: sums, units, dates and times. Anything it is not certain about returns nothing."""

from __future__ import annotations

import ast
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from functools import cache
from zoneinfo import ZoneInfo, available_timezones

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
    r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
ID = "hearth/instant"
LONGEST = 120  # characters
BITS = 4000  # of the largest whole number
NUM = r"[+-]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)"
GROUPED = re.compile(r"\d{1,3}(?:,\d{2,3})*,\d{3}")

# One of each unit in the base unit of its kind
UNITS: dict[str, tuple[str, Fraction, str]] = {}
for kind, base, names, shown in [
    ("length", "1", "m metre metres meter meters", "m"),
    ("length", "1000", "km kilometre kilometres kilometer kilometers kms", "km"),
    ("length", "0.01", "cm centimetre centimetres centimeter centimeters", "cm"),
    ("length", "0.001", "mm millimetre millimetres millimeter millimeters", "mm"),
    ("length", "1609.344", "mile miles mi", "miles"),
    ("length", "0.9144", "yard yards yd", "yards"),
    ("length", "0.3048", "ft foot feet", "ft"),
    ("length", "0.0254", "in inch inches", "in"),
    ("mass", "1", "g gram grams", "g"),
    ("mass", "1000", "kg kilo kilos kilogram kilograms kgs", "kg"),
    ("mass", "0.001", "mg milligram milligrams", "mg"),
    ("mass", "1000000", "tonne tonnes", "tonnes"),
    ("mass", "453.59237", "lb lbs pound pounds", "lb"),
    ("mass", "28.349523125", "oz ounce ounces", "oz"),
    ("volume", "1", "l litre litres liter liters", "l"),
    ("volume", "0.001", "ml millilitre millilitres milliliter milliliters", "ml"),
    ("time", "1", "s sec second seconds", "seconds"),
    ("time", "60", "min mins minute minutes", "minutes"),
    ("time", "3600", "h hr hrs hour hours", "hours"),
    ("time", "86400", "day days", "days"),
    ("time", "604800", "week weeks", "weeks"),
    ("area", "1", "sqm|square metre|square metres|square meter|square meters", "square metres"),
    ("area", "0.09290304", "sqft|sq ft|square foot|square feet", "square feet"),
    ("area", "10000", "hectare hectares", "hectares"),
    ("area", "4046.8564224", "acre acres", "acres"),
    ("count", "1000", "thousand", "thousand"),
    ("count", "100000", "lakh lakhs", "lakh"),
    ("count", "1000000", "million", "million"),
    ("count", "10000000", "crore crores", "crore"),
    ("count", "1000000000", "billion", "billion"),
]:
    for n in names.split("|" if "|" in names else " "):
        UNITS[n] = (kind, Fraction(base), shown)
HEAT = {"c": "C", "°c": "C", "celsius": "C", "f": "F", "°f": "F", "fahrenheit": "F"}
UNIT = "|".join(sorted(map(re.escape, [*UNITS, *HEAT]), key=len, reverse=True))

# Names people use that are not in the list of zones. Countries with several zones are left out.
PLACES = {
    "Asia/Kolkata": "india|mumbai|delhi|new delhi|bangalore|bengaluru|chennai|hyderabad|pune|coimbatore",
    "America/Los_Angeles": "san francisco|seattle|california|san diego|las vegas",
    "America/New_York": "boston|washington|washington dc|miami|atlanta|philadelphia",
    "America/Chicago": "houston|dallas|austin|texas",
    "Europe/London": "uk|england|scotland|manchester|edinburgh",
    "Europe/Berlin": "germany|munich|frankfurt|hamburg",
    "Europe/Paris": "france",
    "Europe/Madrid": "barcelona",
    "Europe/Rome": "italy|milan",
    "Europe/Zurich": "switzerland|geneva",
    "Europe/Amsterdam": "netherlands",
    "Asia/Tokyo": "japan|osaka",
    "Asia/Seoul": "south korea",
    "Asia/Shanghai": "china|beijing|shenzhen",
    "Asia/Dubai": "uae|abu dhabi",
    "UTC": "utc|gmt",
}

ASK = re.compile(r"^(?:please )?(?:what(?: is|'s|s)|calculate|compute|how much is|convert|work out)\s+")
CLOCK = r"(?P<h>\d{1,2})(?::(?P<m>[0-5]\d))?\s*(?P<ap>am|pm)"


def here() -> ZoneInfo | None:
    """The zone of this Mac. None means the plain local time."""
    return None


def answer(prompt: str, now: datetime) -> str | None:
    q = " ".join(prompt.lower().replace("’", "'").split())
    if not q or len(q) > LONGEST or not re.fullmatch(r"[a-z0-9 .,:'°×÷√^%*/()+=?!-]+", q):
        return None
    q = q.rstrip("?!=. ")
    bare = ASK.sub("", q)
    try:
        return clock(q, now) or dates(q, now) or convert(bare) or total(bare)
    except (ArithmeticError, ValueError, SyntaxError, RecursionError, MemoryError):
        return None


# Numbers


def number(text: str) -> Fraction:
    if "," in text:
        whole = text.lstrip("+-").split(".")[0]
        if not GROUPED.fullmatch(whole):
            raise ValueError("not a number")
        text = text.replace(",", "")
    if len(text) > 60:
        raise ValueError("too long")
    return Fraction(text)


def show(x: Fraction) -> tuple[str, bool]:
    """The number, and whether that is all of it."""
    if x.denominator == 1:
        return f"{x.numerator:,}", True
    with localcontext() as c:
        c.prec = 10
        short = Decimal(x.numerator) / Decimal(x.denominator)
    text = f"{short:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text, Fraction(short) == x


def equals(left: str, x: Fraction, unit: str = "") -> str:
    text, whole = show(x)
    return f"{left} {'=' if whole else '≈'} {text}{unit}"


def total(q: str) -> str | None:
    if m := re.fullmatch(rf"({NUM})\s?% of ({NUM})", q):
        return equals(f"{m[1]}% of {m[2]}", number(m[1]) * number(m[2]) / 100)
    if m := re.fullmatch(rf"({NUM})\s?% off ({NUM})", q):
        return equals(f"{m[1]}% off {m[2]}", number(m[2]) * (1 - number(m[1]) / 100))
    if m := re.fullmatch(rf"({NUM}) ?([+-]) ?({NUM})\s?%", q):
        share = number(m[3]) / 100
        return equals(f"{m[1]} {m[2]} {m[3]}%", number(m[1]) * (1 + share if m[2] == "+" else 1 - share))
    if m := re.fullmatch(rf"(?:(?:the )?square root of |sqrt ?\(? ?|√ ?)({NUM}) ?\)?", q):
        x = number(m[1])
        if x < 0:
            return None
        with localcontext() as c:
            c.prec = 60
            root = Fraction((Decimal(x.numerator) / Decimal(x.denominator)).sqrt())
        exact = Fraction(root).limit_denominator(10**12)
        return equals(f"√{m[1]}", exact if exact * exact == x else root)
    for word, sign in (("divided by", "/"), ("multiplied by", "*"), ("times", "*"), ("plus", "+"), ("minus", "-")):
        q = re.sub(rf"(?<=[\d)]) {word} (?=[\d(+-])", f" {sign} ", q)
    # A bare x is a sum in 17x6 and 4 x 3, but not in 2x + 3 or 1920x1080
    if re.search(r"\d{3}x\d{3}", q):
        return None
    q = re.sub(r"(?<=[\d)])(?: x (?=[\d(.-])|x(?=\d)| ?× ?(?=[\d(.-]))", " * ", q).replace("÷", "/").replace("^", "**")
    if not re.fullmatch(r"[\d.,+*/() -]+", q) or not re.search(r"\d", q):
        return None
    if not re.search(r"[*]|(?<=[\d)]) ?\+|\s[-/]\s|\)[-/]|[-/]\(", q):
        return None  # 24/7 or a phone number
    if re.fullmatch(r"\d{1,4} ?([/-]) ?\d{1,2} ?\1 ?\d{1,4}", q):
        return None  # a date
    plain = re.sub(r"\d[\d,]*(?:\.\d+)?", lambda m: m[0] if "," not in m[0] else str(whole(m[0])), q)
    if "," in plain or not isinstance(tree := ast.parse(plain.strip(), mode="eval").body, ast.BinOp):
        return None
    left = re.sub(r" ?\*\* ?", "^", q)
    left = re.sub(r" ?\* ?", " × ", left)
    left = re.sub(r" ?/ ?", " ÷ ", left)
    try:
        return equals(left.strip(), work(tree))
    except ZeroDivisionError:
        return "That divides by zero, so it has no answer."


def whole(text: str) -> str:
    number(text)  # refuses wrong grouping
    return text.replace(",", "")


def work(x: ast.AST) -> Fraction:
    if isinstance(x, ast.Constant) and isinstance(x.value, int | float):
        return Fraction(repr(x.value))
    if isinstance(x, ast.UnaryOp) and isinstance(x.op, (ast.USub, ast.UAdd)):
        return -work(x.operand) if isinstance(x.op, ast.USub) else work(x.operand)
    if not isinstance(x, ast.BinOp):
        raise ValueError("not a sum")  # noqa: TRY004  every doubt is a ValueError
    a, b = work(x.left), work(x.right)
    size = max(a.numerator.bit_length(), a.denominator.bit_length())
    if isinstance(x.op, ast.Pow):
        if b.denominator != 1 or abs(b) * max(size, 1) > BITS:
            raise ValueError("too large")
        return a ** int(b)
    if size > BITS:
        raise ValueError("too large")
    if isinstance(x.op, ast.Add):
        return a + b
    if isinstance(x.op, ast.Sub):
        return a - b
    if isinstance(x.op, ast.Mult):
        return a * b
    if isinstance(x.op, ast.Div):
        return a / b
    raise ValueError("not a sum")


def convert(q: str) -> str | None:
    if m := re.fullmatch(rf"({NUM}) ?(?:ft|feet|foot|') ?({NUM}) ?(?:in|inch|inches)? (?:in|to|into) ({UNIT})", q):
        kind, size, name = UNITS.get(m[3], ("", Fraction(1), ""))
        x = number(m[1]) * UNITS["ft"][1] + number(m[2]) * UNITS["in"][1]
        return equals(f"{m[1]} ft {m[2]} in", x / size, f" {name}") if kind == "length" else None
    if m := re.fullmatch(rf"({NUM}) ?({UNIT}) (?:in|to|into|as) ({UNIT})", q):
        n, a, b = m.groups()
    elif m := re.fullmatch(rf"how many ({UNIT}) (?:are )?(?:there )?in ({NUM}|an?|one) ?({UNIT})", q):
        b, n, a = m.groups()
        n = "1" if n in ("a", "an", "one") else n
    else:
        return None
    x = number(n)
    if a in HEAT and b in HEAT:
        a, b = HEAT[a], HEAT[b]
        got = x if a == b else (x - 32) * 5 / 9 if a == "F" else x * 9 / 5 + 32
        return equals(f"{n} °{a}", got, f" °{b}")
    if a not in UNITS or b not in UNITS or UNITS[a][0] != UNITS[b][0]:
        return None
    return equals(f"{n} {UNITS[a][2]}", x * UNITS[a][1] / UNITS[b][1], f" {UNITS[b][2]}")


# Dates


def long(d: date, day: bool = True) -> str:
    return f"{d:%A}, {d.day} {d:%B %Y}" if day else f"{d.day} {d:%B %Y}"


DAY = (
    rf"(?:\d{{4}}-\d\d-\d\d|\d{{1,2}}(?:st|nd|rd|th)? (?:of )?{MONTH}(?:,? \d{{4}})?"
    rf"|{MONTH} \d{{1,2}}(?:st|nd|rd|th)?(?:,? \d{{4}})?|today|tomorrow|yesterday|christmas|new year(?:'s day)?)"
)


def read(text: str, today: date, way: int = 0) -> date:
    """A date. Without a year it is this year's, or the next or last one when way is 1 or -1."""
    near = {"today": 0, "tomorrow": 1, "yesterday": -1}
    if text in near:
        return today + timedelta(days=near[text])
    if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        return date.fromisoformat(text)
    text = {"christmas": "25 december", "new year": "1 january", "new year's day": "1 january"}.get(text, text)
    name, day, year = re.search(MONTH, text), re.search(r"\b\d{1,2}(?!\d)", text), re.search(r"\b\d{4}\b", text)
    if not name or not day:
        raise ValueError("no date")
    month = MONTHS.index(name[0][:3]) + 1
    if year:
        return date(int(year[0]), month, int(day[0]))
    d = date(today.year, month, int(day[0]))
    if way and (d - today).days * way < 0:
        d = date(today.year + way, month, int(day[0]))
    return d


def days(n: int) -> str:
    return f"{n:,} day{'' if n == 1 else 's'}"


def dates(q: str, now: datetime) -> str | None:
    today = now.date()
    what = r"(?:what(?: is|'s|s| was| will be)? (?:the )?(?:date|day)(?: is| was| will)?(?: it| the date)?(?: be)?)"
    if re.fullmatch(
        rf"{what}(?: today)?|(?:what(?: is|'s) )(?:today's date|today)|today's date|(?:the )?date today", q
    ):
        return f"Today is {long(today)}."
    if m := re.fullmatch(rf"what day(?: of the week)? (?:is|was|will be|does) (?:it on )?({DAY})(?: fall on| be)?", q):
        d = read(m[1], today)
        return f"{long(d, False)} {'was' if d < today else 'is'} a {d:%A}."
    if m := re.fullmatch(rf"(?:how many )?days (?:are )?(?:there )?(?:left )?(until|till|to|since) ({DAY})", q):
        since = m[1] == "since"
        d = read(m[2], today, -1 if since else 1)
        gap = (today - d).days if since else (d - today).days
        return f"{days(gap)} {'since' if since else 'until'} {long(d)}." if gap >= 0 else None
    if m := re.fullmatch(rf"(?:how many )?days (?:are )?(?:there )?(?:between|from) ({DAY}) (?:and|to) ({DAY})", q):
        a, b = read(m[1], today), read(m[2], today)
        if b < a and not re.search(r"\d{4}", m[2]):
            b = read(m[2], a, 1)  # from December to January goes into the next year
        return f"{days(abs((b - a).days))} between {long(a)} and {long(b)}."
    n = r"(\d{1,5}) (day|week)s?"
    if m := re.fullmatch(rf"(?:{what} )?(?:in {n}|{n} (from now|from today|ago))", q):
        size = int(m[1] or m[3]) * (7 if (m[2] or m[4]) == "week" else 1)
        return f"{long(today + timedelta(days=-size if m[5] == 'ago' else size))}."
    if m := re.fullmatch(rf"(?:{what} )?{n} (after|before|from) ({DAY})", q):
        size = int(m[1]) * (7 if m[2] == "week" else 1)
        return f"{long(read(m[4], today) + timedelta(days=-size if m[3] == 'before' else size))}."
    return None


# Times


@cache
def places() -> dict[str, str]:
    found: dict[str, str] = {}
    twice = set()
    for zone in available_timezones():
        area, _, city = zone.partition("/")
        if area not in ("Africa", "America", "Asia", "Atlantic", "Australia", "Europe", "Pacific") or "/" in city:
            continue
        name = city.replace("_", " ").lower()
        twice |= {name} & found.keys()
        found[name] = zone
    for name in twice:
        del found[name]
    for zone, names in PLACES.items():
        found |= dict.fromkeys(names.split("|"), zone)
    return found


def clock(q: str, now: datetime) -> str | None:
    if re.fullmatch(
        r"(?:what(?: is|'s|s)? (?:the )?(?:current )?time(?: is it)?(?: now| right now)?|(?:the )?time now)", q
    ):
        return f"It is {now:%H:%M}."
    if m := re.fullmatch(
        r"(?:what(?: is|'s|s)? )?(?:the )?(?:current )?time (?:is it )?(?:now )?in ([a-z ]+?)(?: now| right now)?", q
    ):
        zone = places().get(m[1])
        there = now.replace(tzinfo=here()).astimezone(ZoneInfo(zone)) if zone else None
        return f"{moment(there)} in {title(m[1])}" if there else None
    if m := re.fullmatch(
        rf"(?:what(?: is|'s|s)? )?{CLOCK} (?:in )?([a-z ]+?)(?: time)? (?:in|to) ([a-z ]+?)(?: time)?", q
    ):
        a, b = places().get(m[4]), places().get(m[5])
        if not a or not b or not 1 <= int(m["h"]) <= 12:
            return None
        there = now.replace(tzinfo=here()).astimezone(ZoneInfo(a))
        start = time(int(m["h"]) % 12 + 12 * (m["ap"] == "pm"), int(m["m"] or 0))
        first = datetime.combine(there.date(), start, ZoneInfo(a))
        if first < there:  # that time is over there today, so the next one is meant
            first = datetime.combine(there.date() + timedelta(days=1), start, ZoneInfo(a))
        then = first.astimezone(ZoneInfo(b))
        return f"{moment(then)} in {title(m[5])}, when it is {start:%H:%M} in {title(m[4])}"
    return None


def moment(t: datetime) -> str:
    return f"{t:%H:%M} on {t:%A}, {t.day} {t:%B}"


def title(name: str) -> str:
    return name.upper() if name in ("uk", "uae", "utc", "gmt") else name.title().replace(" Dc", " DC")
