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
