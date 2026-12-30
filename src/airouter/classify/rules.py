from __future__ import annotations

import re

from ..types import Request

CODE = re.compile(
    r"```|\bdef \w+\(|\bclass \w+|\bfunction\b|\bimport \w+|\bbug\b|\bstack ?trace\b|\brefactor\b|\.py\b|\.ts\b",
    re.IGNORECASE,
)
REASON = re.compile(r"\b(prove|derive|step by step|analy[sz]e|trade.?offs?|why does)\b", re.IGNORECASE)


SUMMARY = re.compile(r"^\W*(please |can you |could you )?(summari[sz]e|tl;?dr|condense|shorten)\b", re.IGNORECASE)


def only_summarizes(req: Request) -> bool:
    """True for a short, plain summary request. Anything with a second step does not count."""
    if req.check:
        return False
    if req.task == "summary":
        return True
    p = req.prompt
    return len(p) < 120 and bool(SUMMARY.search(p)) and not re.search(r"\b(and|then|decide|should)\b", p, re.IGNORECASE)


def classify_task(req: Request) -> str:
    """Deterministic and fast. Explicit flag wins, then rules."""
    if req.check:
        return "check"
    if req.task:
        return req.task
    text = req.prompt + "\n" + req.context
    if len(text) > 40_000:
        return "long"
    if CODE.search(text):
        return "code"
    if REASON.search(req.prompt):
        return "reasoning"
    return "chat"
