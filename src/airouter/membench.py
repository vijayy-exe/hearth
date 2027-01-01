"""Measure what a model would be given, on made up chats. No model and no saved chat of a person is involved.

A question is met when every text it needs reached the model. `old` texts are values that a later chat changed.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import context, talk
from .config import load_toml
from .store.db import Store
from .types import Decision, ModelEntry, Request, Tier

FILLER = "That works. Keep it simple, write down what you decide, and look at it again in a week. " * 8


@dataclass
class Score:
    met: dict[str, list[int]] = field(default_factory=dict)  # kind: right, all
    chars: list[int] = field(default_factory=list)
    ms: list[float] = field(default_factory=list)
    needless: list[str] = field(default_factory=list)
    stale: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)

    def add(self, q: dict[str, Any], text: str, ms: float) -> None:
        kind, need = q["kind"], q.get("need", [])
        self.ms.append(ms)
        if not need:
            if kind == "none" and text:
                self.needless.append(q["q"])
            return
        ok = all(n in text for n in need)
        right = self.met.setdefault(kind, [0, 0])
        right[0], right[1] = right[0] + ok, right[1] + 1
        self.chars.append(len(text))
        if not ok:
            self.missed.append(f"{kind}: {q['q']}")
        if kind != "past" and any(o in text for o in q.get("old", [])) and not ok:
            self.stale.append(q["q"])

    @property
    def share(self) -> float:
        return sum(a for a, _ in self.met.values()) / max(1, sum(b for _, b in self.met.values()))


def fill(store: Store, chats: list[dict[str, Any]], now: float | None = None) -> dict[str, str]:
    """Save made up chats. Returns the number of each conversation."""
    now, ids = now or time.time(), {}
    d = Decision(tier=Tier.private, task="chat", candidates=[])
    for c in sorted(chats, key=lambda c: -c["days"]):
        cid = ids[c["id"]] = uuid.uuid4().hex
        for n, (said, answer, *files) in enumerate(c["turns"]):
            req = Request(
                prompt=said, chat=cid, tier=Tier.private, used=[f"file:{f}" for f in files],
                context="(made up)" if files else "",
            )  # fmt: skip
            aid = store.save_answer("ask", "ollama/made-up", req, d, answer + (" " + FILLER if c.get("pad") else ""))
            store.db.execute("UPDATE answers SET ts=? WHERE id=?", (now - c["days"] * 86400 + n * 60, aid))
    store.db.commit()
    return ids


def card_for(m: ModelEntry, settings: context.Settings) -> Callable[[Store, Request], str]:
    """Everything that Hearth gives this model beside the question itself."""

    def arm(store: Store, req: Request) -> str:
        found = context.gather(store, req, Tier.private, settings)
        ask, _ = context.fit(store, found, req, Tier.private, m, True)
        return ask.card + "".join(h["content"] for h in ask.history)

    return arm


def run(path: Path, more: list[Path], arm: Callable[[Store, Request], str]) -> Score:
    data = load_toml(path)
    store = Store()
    ids = fill(store, [*data["chat"], *(c for p in more for c in load_toml(p)["chat"])])
    out = Score()
    for q in data["question"]:
        cid = ids.get(q.get("in", ""), "")
        history = talk.carry_on(store, cid, q["q"])[1] if cid else []
        req = Request(prompt=q["q"], chat=cid, history=history, tier=Tier.private)
        began = time.perf_counter()
        text = arm(store, req)
        out.add(q, text, (time.perf_counter() - began) * 1000)
    store.db.close()
    return out
