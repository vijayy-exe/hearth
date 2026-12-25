from __future__ import annotations

import os
import re
import tomllib
from datetime import date
from pathlib import Path

from .types import ModelEntry

PROJECT_CONFIG = Path(__file__).resolve().parents[2] / "config"


def find_config_dir() -> Path:
    """AIROUTER_CONFIG, then ~/.config/ai-router, then this project.

    The current directory is never searched: a cloned repository could otherwise ship its own allowlist.
    """
    if env := os.environ.get("AIROUTER_CONFIG"):
        return Path(env).expanduser()
    user = Path.home() / ".config" / "ai-router"
    return user if (user / "allowlist.toml").exists() else PROJECT_CONFIG


def load_toml(path: Path) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def load_allowlist(d: Path | None = None) -> tuple[list[ModelEntry], int]:
    data = load_toml((d or find_config_dir()) / "allowlist.toml")
    return [ModelEntry(**m) for m in data.get("model", [])], int(data.get("max_age_days", 30))


def load_policy(d: Path | None = None) -> dict:
    pol = load_toml((d or find_config_dir()) / "policy.toml")
    if pol.get("hedging") or pol.get("semantic_cache"):
        raise ValueError("policy.toml: hedging and semantic_cache must stay false")
    if not all(pol.get("approvals", {}).values()):
        raise ValueError("policy.toml: approvals cannot be turned off")
    pol["max_fallbacks"] = min(int(pol.get("max_fallbacks", 2)), 2)
    return pol


def load_providers(d: Path | None = None) -> dict:
    return load_toml((d or find_config_dir()) / "providers.toml")


def mark_reviewed(path: Path, ids: set[str], today: date | None = None) -> None:
    """Set the review date for the given model ids and leave every other byte alone."""
    stamp = (today or date.today()).isoformat()
    parts = re.split(r"(?m)^(?=\[\[model\]\])", path.read_text())
    for i, part in enumerate(parts):
        m = re.search(r'(?m)^id\s*=\s*"([^"]+)"', part)
        if m and m[1] in ids:
            parts[i] = re.sub(r'(?m)^(reviewed\s*=\s*)"[^"]*"', rf'\g<1>"{stamp}"', part)
    path.write_text("".join(parts))
