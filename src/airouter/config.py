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


def set_fields(path: Path, ids: set[str], fields: dict[str, str]) -> None:
    """Set string fields on the given model entries and leave every other byte alone."""
    parts = re.split(r"(?m)^(?=\[\[model\]\])", path.read_text())
    for i, part in enumerate(parts):
        m = re.search(r'(?m)^id\s*=\s*"([^"]+)"', part)
        if not m or m[1] not in ids:
            continue
        for name, value in fields.items():
            if not re.fullmatch(r"[\w.:/ -]*", value):
                raise ValueError(f"unsafe value for {name}")
            part, n = re.subn(rf'(?m)^({name}\s*=\s*)"[^"]*"', rf'\g<1>"{value}"', part)
            if not n:
                part = re.sub(r"(?m)^(id\s*=.*)$", rf'\g<1>\n{name} = "{value}"', part, count=1)
        parts[i] = part
    text = "".join(parts)
    tomllib.loads(text)  # never write a file that cannot be read back
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def mark_reviewed(path: Path, ids: set[str], today: date | None = None) -> None:
    set_fields(path, ids, {"reviewed": (today or date.today()).isoformat()})
