"""A second model checks an answer, only when a person asks. The answer stays as it is, and no rating changes."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import context
from .policy.engine import find_model
from .providers.base import ProviderError
from .router.router import decide, refusal
from .router.router import run as route
from .types import Request

if TYPE_CHECKING:
    from .session import Session

TRIES = 3  # models asked one after the other, when one cannot begin
AFTER = 200  # characters that may follow an agreement. More is a second thought, so it does not count
LINE = re.compile(r"verdict\W{0,8}(?P<tail>[^\n]*)", re.IGNORECASE)
WORD = re.compile(r"(?P<no>not (right|correct)|incorrect|wrong|false)\b|(?P<yes>right|correct|true)\b", re.IGNORECASE)
SAYS = {"right": "agrees", "wrong": "disagrees", "not sure": "is not sure"}


@dataclass(frozen=True)
class Check:
    model: str
    verdict: str  # right, wrong or not sure
    text: str

    @property
    def title(self) -> str:
        return f"{self.model.split('/', 1)[-1]} {SAYS[self.verdict]}"


def verdict(text: str) -> str:
    """What the last verdict line says. Anything unclear is not sure, and never an agreement."""
    lines = list(LINE.finditer(text))
    if not lines or not (word := WORD.match(tail := lines[-1]["tail"])):
        return "not sure"
    if word["no"]:
        return "wrong"
    more = tail[word.end() :] + text[lines[-1].end() :]
    return "not sure" if len(more) > AFTER or re.search(r"\b(wrong|not)\b", more, re.IGNORECASE) else "right"


def reasons(text: str) -> str:
    """The text without its verdict line, except for a reason that stands in it."""
    if not (lines := list(LINE.finditer(text))):
        return text.strip()
    last = lines[-1]
    tail = re.sub(r"^(not sure|" + WORD.pattern + r")?[\W_]*", "", last["tail"], flags=re.IGNORECASE)
    return "\n".join(
        x for x in (text[: last.start()].rstrip().rstrip("*#").rstrip(), tail, text[last.end() :].strip()) if x
    )


def weights(model: str) -> str:
    """The same model at another vendor is no second opinion."""
    return model.rsplit("/", 1)[-1].lower()


async def run(
    s: Session, saved: dict[str, Any], model: str | None = None, say: Callable[[str], None] = lambda _: None
) -> Check:
    """Ask another model about a saved answer, in the privacy tier that the answer has."""
    if saved["task"] == "instant":
        raise ProviderError("no model wrote this, Hearth worked it out itself", retryable=False)
    old: Request = saved["request"]
    if model and weights(find_model(model, s.allow)) == weights(saved["model"]):
        raise ProviderError(f"{saved['model']} gave this answer, name another model to check it", retryable=False)
    req = Request(
        prompt=old.prompt, context=old.context or context.source(s.store, saved), history=old.history, notes=old.notes, untrusted=old.untrusted,
        tier=old.tier, model=model, check=saved["answer"],
    )  # fmt: skip
    others = [m for m in s.allow if weights(m.id) != weights(saved["model"])]
    d = decide(req, others, s.max_age, s.store, s.default, s.cloud_first)
    if not d.candidates:
        if any(v.startswith("input too long") for v in d.refused.values()):
            raise ProviderError(
                "this question and its text are too long for a second model to read at once", retryable=False
            )
        raise refusal(req, d)
    tries = d.candidates[:TRIES]
    for i, mid in enumerate(tries, 1):
        say(f"{mid.split('/', 1)[-1]} is checking")
        one = [m for m in others if m.id == mid]
        try:
            text = "".join([c async for c in route(req, one, s.providers, s.store, s.max_age, 0, s.default)])
        except ProviderError as e:
            if e.partial_model or not e.retryable or i == len(tries):
                raise
            continue
        return Check(mid, verdict(text), reasons(text))
    raise ProviderError("no model could check it")
