from __future__ import annotations

import os
import subprocess
import uuid
from datetime import date
from pathlib import Path

from pydantic import BaseModel

from ..config import load_toml
from ..policy import keyscan
from ..policy.engine import is_fresh
from ..secrets import scrubbed_env
from ..types import ModelEntry, Tier
from .approvals import Approval, NotApproved
from .sandbox import Result, execute


class Delegate(BaseModel):
    name: str
    argv: list[str]  # "{task}" is replaced by the task text
    enabled: bool = False
    reviewed: str = ""
    timeout: int = 1800


def load_delegates(config_dir: Path) -> tuple[list[Delegate], int]:
    path = config_dir / "delegates.toml"
    if not path.exists():
        return [], 30
    data = load_toml(path)
    return [Delegate(**d) for d in data.get("delegate", [])], int(data.get("max_age_days", 30))


def check_delegate(d: Delegate, tier: Tier, max_age: int, today: date | None = None) -> str | None:
    if not d.enabled:
        return "disabled until its terms are verified"
    if not is_fresh(ModelEntry(id=d.name, provider="", tiers=[], reviewed=d.reviewed), max_age, today):
        return "review date missing or stale"
    if tier != Tier.public:
        return "delegates send the repository to a vendor, pass --public to allow that"
    return None


def delegate_env() -> dict[str, str]:
    """No API keys and no paid cloud routing, so the tool can only use its own subscription login."""
    paid = ("ANTHROPIC_", "CLAUDE_", "OPENAI_", "GOOGLE_", "GEMINI_", "XAI_", "AWS_", "AZURE_", "VERTEX")
    return {k: v for k, v in scrubbed_env().items() if not k.upper().startswith(paid)}


def _git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, check=False, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise NotApproved(f"git {args[0]} failed: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


def payload(d: Delegate, task: str, repo: Path) -> dict:
    """What gets approved. The commit is part of it, so new commits need a new approval."""
    if task.startswith("-"):
        raise NotApproved("a task cannot start with a dash, the tool could read it as an option")
    if what := keyscan.found(task):
        raise NotApproved(f"the task holds what looks like {what}, so it is not sent. Take it out first")
    root, commit = _git(repo, "rev-parse", "--show-toplevel"), _git(repo, "rev-parse", "HEAD")
    return {"argv": [a.replace("{task}", task) for a in d.argv], "repo": root, "commit": commit}


def changes(tree: Path) -> str:
    """Files the delegate touched, committed or not."""
    try:
        start = _git(tree, "reflog", "--format=%H").splitlines()[-1]
        return "\n".join(filter(None, [_git(tree, "diff", "--stat", start), _git(tree, "status", "--short")]))
    except NotApproved:
        return "(could not read the worktree)"


def run_delegate(d: Delegate, task: str, repo: Path, approval: Approval, base: Path) -> tuple[Result, Path, str]:
    """Run the whole task in a fresh worktree and branch. Nothing is merged."""
    plan = payload(d, task, repo)
    approval.spend("external_send", plan)
    root = Path(plan["repo"])
    branch = f"hearth/{uuid.uuid4().hex[:8]}"
    tree = base / branch.replace("/", "-")
    os.makedirs(base, mode=0o700, exist_ok=True)
    _git(root, "worktree", "add", "-b", branch, str(tree), plan["commit"])
    return execute(plan["argv"], tree, delegate_env(), d.timeout, 500_000), tree, branch
