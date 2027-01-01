"""The words of a question that say what it is about, and how to find them again in a text."""

from __future__ import annotations

import re

from .rag import STOP

SMALL_TOO = """about all am any been can could did does done find get give had has have he her him his if into me our said say
she should show so some something anything tell than their them then there these they us we were will would your"""
SMALL = STOP | set(SMALL_TOO.split())
MOST_WORDS = 12


def words(question: str) -> list[str]:
    every = list(dict.fromkeys(w for w in re.findall(r"\w+", question.lower()) if len(w) < 60))
    return [w for w in every if w not in SMALL and (len(w) > 1 or w.isdigit())][:MOST_WORDS]


def pattern(words: list[str]) -> re.Pattern[str]:
    """Also finds other forms of a word: budgets for budget, printing for print."""

    def stem(w: str) -> str:
        cut = re.sub(r"(?:ings?|ed|es|s|e)$", "", w) if len(w) > 4 else w
        return re.escape(cut if len(cut) > 2 else w)

    each = "|".join(stem(w) + (r"\w{0,4}" if len(w) > 2 else "") for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"\b(?:{each})\b", re.IGNORECASE) if words else re.compile(r"(?!)")


def excerpt(text: str, terms: list[str], size: int, whole: bool = False) -> str:
    """Whole sentences that have words of the question. With none of them, the first sentence.

    What a person said is kept whole if it fits. Of an answer only the sentences that matter are worth their tokens."""
    text = " ".join(text.split())
    if whole and len(text) <= size:
        return text
    parts = re.split(r"(?<=[.!?;:])\s+", text)
    find = pattern(terms)
    points = [len({m[0].lower()[:4] for m in find.finditer(p)}) for p in parts]
    keep, left = set[int](), size
    for i in sorted(range(len(parts)), key=lambda i: (-points[i], i))[:3]:
        if (points[i] or not keep) and len(parts[i]) < left:
            keep.add(i)
            left -= len(parts[i]) + 3
    if not keep:  # one endless sentence
        at = max(range(len(parts)), key=lambda i: (points[i], -i))
        m = find.search(parts[at])
        start = max(0, (m.start() if m else 0) - size // 4)
        return ("…" if start else "") + parts[at][start : start + size].strip() + "…"
    out = ""
    for i in sorted(keep):
        out += ("" if i == 0 or i - 1 in keep else "… ") + parts[i] + " "
    return out.strip() + ("" if len(parts) - 1 in keep else " …")
