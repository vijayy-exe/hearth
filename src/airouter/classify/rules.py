from __future__ import annotations

import re

from ..types import Request

CODE = re.compile(
    r"```|\bdef \w+\(|\bclass \w+|\bfunction\b|\bimport \w+|\bbug\b|\bstack ?trace\b|\brefactor\b|\.py\b|\.ts\b",
    re.IGNORECASE,
)
REASON = re.compile(r"\b(prove|derive|step by step|analy[sz]e|trade.?offs?|why does)\b", re.IGNORECASE)


def classify_task(req: Request) -> str:
    """Deterministic and fast. Explicit flag wins, then rules."""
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
