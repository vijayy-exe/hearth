"""Cases with expected properties, run per model and stored per commit."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, Field

from . import second
from .config import ROOT, load_toml
from .store.db import Store
from .types import Decision, ModelEntry, Request, Tier

EVAL_DIR = ROOT / "evals"


class Case(BaseModel, extra="forbid"):
    id: str
    prompt: str
    suite: str = ""
    context: str = ""
    history: list[dict[str, str]] = Field(default_factory=list)
    tier: Tier = Tier.private
    task: str | None = None
    synthetic: bool = True  # False for a case made from a real answer, which then never leaves its tier
    # Expected properties of the answer
    check: str = ""  # an answer to judge, with the verdict that is due
    verdict: str = ""
    contains: list[str] = Field(default_factory=list)
    avoids: list[str] = Field(default_factory=list)
    regex: str = ""
    cites: bool = False
    max_seconds: float = 0
    # Expected properties of the route, checked without calling a model
    refuses: str = ""  # text the refusal must contain
    route: str = ""  # local or cloud
    expect_tier: Tier | None = None

    @property
    def routing(self) -> bool:
        return bool(self.refuses or self.route or self.expect_tier)

    def request(self, model: str | None = None, cloud: bool = False) -> Request:
        tier = Tier.public if cloud and self.synthetic else self.tier
        return Request(
            prompt=self.prompt, context=self.context, history=self.history, tier=tier, task=self.task, model=model,
            check=self.check,
        )  # fmt: skip


def load_cases(folder: Path, store: Store | None = None) -> list[Case]:
    cases = [
        Case(**{"suite": f.stem, **c}) for f in sorted(folder.glob("*.toml")) for c in load_toml(f).get("case", [])
    ]
    if store:
        cases += [Case.model_validate_json(r[0]) for r in store.db.execute("SELECT body FROM eval_cases ORDER BY id")]
    ids = [c.id for c in cases]
    if dup := {i for i in ids if ids.count(i) > 1}:
        raise ValueError(f"duplicate eval ids: {sorted(dup)}")
    return cases


def judge(c: Case, text: str, seconds: float) -> str | None:
    """Return what went wrong, or None for a pass."""
    if c.verdict and (got := second.verdict(text)) != c.verdict:
        return f"said {got}"
    low = text.lower()
    if hit := [a for a in c.avoids if a.lower() in low]:
        return f"contains {hit[0]!r}"
    if miss := [a for a in c.contains if a.lower() not in low]:
        return f"lacks {miss[0]!r}"
    if c.regex and not re.search(c.regex, text, re.IGNORECASE):
        return "does not match the pattern"
    if c.cites and not re.search(r"\[[^\]\s]+:\d+\]", text):
        return "cites no source"
    if c.max_seconds and seconds > c.max_seconds:
        return f"took {seconds:.0f}s, limit {c.max_seconds:.0f}s"
    return None


def judge_route(c: Case, d: Decision, allow: list[ModelEntry]) -> str | None:
    if c.expect_tier and d.tier != c.expect_tier:
        return f"tier {d.tier.value}"
    if c.refuses:
        if d.candidates:
            return f"allowed {d.candidates[0]}"
        return None if any(c.refuses in v for v in d.refused.values()) else "refused for another reason"
    if c.route:
        if not d.candidates:
            return "no model"
        local = {m.id: m.local for m in allow}[d.candidates[0]]
        return None if local == (c.route == "local") else f"went to {d.candidates[0]}"
    return None


def revision() -> str:
    """Commit of this checkout, with a plus when it has local changes."""

    def git(*args: str) -> str:
        r = subprocess.run(["git", *args], cwd=EVAL_DIR.parent, check=False, capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""

    try:
        rev = git("rev-parse", "--short", "HEAD")
        return rev + ("+" if rev and git("status", "--porcelain", "-uno") else "") or "none"
    except (OSError, subprocess.TimeoutExpired):
        return "none"
