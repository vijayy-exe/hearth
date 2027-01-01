"""Facts from Wikipedia for a public question. Off until a person turns it on.

Only the words of the question go out, to one address. No key, cookie, file, note or earlier turn goes with them.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx

from .providers.base import ProviderError
from .router.router import secret_in
from .session import BIDI, CONTROL
from .store.db import sha
from .types import Request, Tier

if TYPE_CHECKING:
    from .session import Session

WEB = "@web"  # the choice in the chat's Sources menu
LONGEST = 300  # characters of a question. More is a text, and a text is not a search
MOST = 4_000_000  # bytes of one reply
PAUSE = 1  # seconds before the one more try, when Wikipedia reports a passing error
PAGES, FIRST, OTHER = 3, 2200, 800  # pages used, and characters of the introductions
PART, MORE = 600, 2000  # characters of a passage from the first page, and of all of them
NOW = re.compile(r"\b(is|are|now|today|current|currently|latest)\b", re.IGNORECASE)
AGENT = "local-assistant/1.0 (personal use, few requests)"  # the same for everybody, so it names no person
COMMON = re.compile(
    "an?|and|are|at|be|been|by|can|did|do|does|for|from|had|has|have|how|in|is|its?|many|much|of|on|or|that|the|their|"
    "there|they|this|to|was|were|what|when|where|which|who|whom|whose|why|will|with|you"
)
# What a page writes for a word that people ask with
SAYS = {
    "tall": "height", "high": "height", "deep": "depth", "far": "distance", "long": "length", "people": "population",
    "old": "born", "die": "death", "wrote": "author", "big": "area", "fast": "speed", "heavy": "weight",
}  # fmt: skip


@dataclass(frozen=True)
class Page:
    name: str
    url: str


@dataclass(frozen=True)
class _Found:
    id: int
    title: str
    lead: str
    edited: str


def settings(s: Session) -> dict:
    return {"enabled": False, "language": "en", **s.policy.get("web", {})}


def enabled(s: Session) -> bool:
    return settings(s)["enabled"] is True


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(8, connect=3))


def plain(text: str) -> str:
    """Square brackets name a source, so a page may not write any itself."""
    return BIDI.sub("", CONTROL.sub("", text)).translate({91: "(", 93: ")"}).strip()


def stem(word: str) -> str:
    """Die, dies and died as one."""
    short = re.sub(r"(ing|ed|es|e|s)$", "", word)
    return short if len(short) > 1 else word


def words(text: str) -> set[str]:
    return {stem(w) for w in re.findall(r"\w+", text.lower()) if len(w) > 1 and not COMMON.fullmatch(w)}


def query(prompt: str) -> str:
    """Plain words. Signs that the search would take as a command are left out."""
    return " ".join(re.sub(r"(?<!\w)-|[^\w\s'.,?-]", " ", prompt).split())


class Busy(ProviderError):
    pass


async def _get(web: httpx.AsyncClient, host: str, **params: str | int) -> list[dict[str, Any]]:
    params = {"action": "query", "format": "json", "formatversion": 2, "prop": "extracts", "explaintext": 1, **params}
    got = b""
    try:
        async with web.stream("GET", f"https://{host}/w/api.php", params=params, headers={"User-Agent": AGENT}) as r:
            if r.status_code == 429:
                raise ProviderError("Wikipedia asks to wait a minute before the next question")
            if r.status_code != 200:
                raise ProviderError(f"Wikipedia could not answer (status {r.status_code})")
            async for part in r.aiter_bytes():
                got += part
                if len(got) > MOST:
                    raise ProviderError("Wikipedia's reply could not be used, it is too large")
        d = json.loads(got)
        if not isinstance(d, dict):
            raise ProviderError("Wikipedia's reply could not be read")
        if "error" in d:
            code = str(d["error"].get("code")) if isinstance(d["error"], dict) else ""
            code = code if re.fullmatch(r"[\w-]{1,60}", code) else "unknown"
            raise Busy(f"Wikipedia is busy ({code}). Try again in a moment")
        pages = d.get("query", {}).get("pages", [])
        if not all(isinstance(p, dict) and isinstance(p.get("title"), str) for p in pages):
            raise ValueError
        return pages
    except httpx.HTTPError as e:
        raise ProviderError("Wikipedia could not be reached. Is this Mac online?") from e
    except (ValueError, AttributeError, TypeError) as e:
        raise ProviderError("Wikipedia's reply could not be read") from e


def _found(p: dict[str, Any]) -> _Found:
    try:
        edited = str(p["revisions"][0]["timestamp"])[:10]
    except (KeyError, IndexError, TypeError):
        edited = ""
    number, lead = p.get("pageid"), p.get("extract")
    return _Found(
        number if isinstance(number, int) else 0,
        p["title"],
        lead if isinstance(lead, str) else "",
        edited if re.fullmatch(r"\d{4}-\d\d-\d\d", edited) else "",
    )


def best(asked: set[str], parts: list[str], size: int, always: int = 0) -> list[int]:
    """Which parts to keep: the first ones when told so, then those that share the rarest words with the question."""
    has = [words(p) & asked for p in parts]
    rare = {w: math.log((len(parts) + 1) / (sum(w in h for h in has) + 0.5)) for w in asked}
    score = [sum(rare[w] for w in h) for h in has]
    keep, left = [], size
    for i in sorted(range(len(parts)), key=lambda i: (i >= always, -score[i], i)):
        if (i < always or score[i] > 0) and len(parts[i]) <= left:
            keep.append(i)
            left -= len(parts[i]) + 1
    return sorted(keep)


def split(text: str, size: int) -> list[str]:
    """Sentences, and pieces of any that are longer than the size."""
    found = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [s[i : i + size] for s in found for i in range(0, len(s), size) if s.strip()]


def gist(asked: set[str], lead: str, size: int) -> str:
    """A long introduction without the sentences that say least about the question."""
    if len(lead) <= size:
        return lead
    parts = split(lead, size // 2)
    keep = best(asked, parts, size, always=1)
    left = size - sum(len(parts[k]) + 1 for k in keep)
    for i, part in enumerate(parts):  # room that is left goes to the beginning
        if i not in keep and len(part) < left:
            keep.append(i)
            left -= len(part) + 1
    return " ".join(parts[i] for i in sorted(keep))


def passages(asked: set[str], text: str) -> str:
    """The parts of a long page that fit the question, in the order of the page, each under its heading."""
    parts, head = [], ""
    for para in text.split("\n"):
        if m := re.fullmatch(r"=+ (.+?) =+", para.strip()):
            head = m[1]
            continue
        piece = ""
        for sentence in [*split(para, PART), ""]:
            if piece and (not sentence or len(piece) + len(sentence) > PART):
                parts.append(f"{head}: {piece}" if head else piece)
                piece = ""
            piece = f"{piece} {sentence}".strip()
    return "\n".join(parts[i] for i in best(asked, parts, MORE))


async def add(s: Session, req: Request) -> tuple[Request, list[Page]]:
    """The question with what Wikipedia says about it, and the pages used. Everything is checked before anything goes out."""
    if not enabled(s):
        raise ProviderError("facts from the web are off. To turn them on: ask web on", retryable=False)
    if req.tier != Tier.public:
        raise ProviderError(
            "only public questions can use the web. Add --public, or choose the public tier in Chat", retryable=False
        )
    if kind := secret_in(req):
        raise ProviderError(f"this looks like it holds {kind}, so nothing was looked up", retryable=False)
    if s.exact(req):
        return req, []
    if len(req.prompt) > LONGEST:
        raise ProviderError(f"a question for the web can have {LONGEST} characters at most", retryable=False)
    if not (search := query(req.prompt)):
        raise ProviderError("there are no words to look up", retryable=False)
    host = f"{settings(s)['language']}.wikipedia.org"
    s.store.audit(f"external_call {host} public {sha(req.prompt)}")
    core = words(req.prompt)
    also = {stem(k): stem(v) for k, v in SAYS.items()}
    asked = core | {also[w] for w in core if w in also}
    if NOW.search(req.prompt):
        asked |= {stem(w) for w in ("incumbent", "current", "currently")}
    async with client() as web:
        ask: dict[str, str | int] = {
            "generator": "search", "gsrsearch": search, "gsrlimit": 5, "gsrnamespace": 0, "exintro": 1, "exlimit": "max",
            "prop": "extracts|revisions", "rvprop": "timestamp",
        }  # fmt: skip
        try:
            got = await _get(web, host, **ask)
        except Busy:
            await asyncio.sleep(PAUSE)
            got = await _get(web, host, **ask)
        got.sort(key=lambda p: p["index"] if isinstance(p.get("index"), int) else 99)
        pages = [p for p in map(_found, got) if p.lead]
        if not pages:
            raise ProviderError("Wikipedia has nothing on that. Try other words, or ask without the web")
        # A page called what the question asks about comes before one that only mentions it.
        pages.sort(key=lambda p: len(words(p.title) - core) - len(words(p.title) & core))
        first, more = pages[0], ""
        said = words(f"{first.title} {first.lead}")
        if first.id and any(w not in said and also.get(w) not in said for w in core):
            try:
                whole = await _get(web, host, pageids=first.id)
                text = whole[0].get("extract") if whole else ""
                more = passages(asked, text[len(first.lead) :]) if isinstance(text, str) else ""
            except ProviderError:
                pass  # the beginning is there, and often enough
    out, used = [], []
    for p in pages[:PAGES]:
        name = f"Wikipedia: {plain(p.title)}"
        body = gist(asked, p.lead, FIRST if p is first else OTHER)
        when = f"(page last edited {p.edited})\n" if p.edited else ""
        out.append(f"[{name}]\n{when}{plain(body)}" + (f"\n{plain(more)}" if p is first and more else ""))
        used.append(Page(name, f"https://{host}/wiki/{quote(p.title.replace(' ', '_'), safe='/:(),')}"))
    context = "\n\n".join([*([req.context] if req.context else []), *out])
    return req.model_copy(
        update={"context": context, "cite": True, "used": [*req.used, *(f"page:{p.url}" for p in used)]}
    ), used
