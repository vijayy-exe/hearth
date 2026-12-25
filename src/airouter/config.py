from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable
from datetime import date
from pathlib import Path

from .types import ModelEntry

PROJECT_CONFIG = Path(__file__).resolve().parents[2] / "config"
DOCS_DIR = PROJECT_CONFIG.parent / "docs"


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
    return check_policy(load_toml((d or find_config_dir()) / "policy.toml"))


def check_policy(pol: dict) -> dict:
    if pol.get("hedging") or pol.get("semantic_cache"):
        raise ValueError("policy.toml: hedging and semantic_cache must stay false")
    if not all(pol.get("approvals", {}).values()):
        raise ValueError("policy.toml: approvals cannot be turned off")
    pol["max_fallbacks"] = min(int(pol.get("max_fallbacks", 2)), 2)
    return pol


def load_providers(d: Path | None = None) -> dict:
    return load_toml((d or find_config_dir()) / "providers.toml")


def literal(value: str | bool | float) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return repr(value)
    if not re.fullmatch(r"[\w.:/ -]*", value):
        raise ValueError(f"unsafe value {value!r}")
    return f'"{value}"'


OLD_VALUE = r'(?:"[^"\n]*"|true|false|-?[\d.]+)'


def _put(value: str) -> Callable[[re.Match[str]], str]:
    return lambda m: m[1] + value


def replace_file(path: Path, text: str) -> None:
    """Never write a file that cannot be read back, and never leave a half written one."""
    tomllib.loads(text)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def set_policy(path: Path, values: dict[str, str | bool | int | float]) -> None:
    """Set values such as "retention.answers_days" in policy.toml. Comments stay. All of it is checked first."""
    text = path.read_text()
    for name, value in values.items():
        section, _, key = name.rpartition(".")
        parts = re.split(r"(?m)^(?=\[[\w.]+\])", text)
        at = next((i for i, x in enumerate(parts) if re.match(rf"\[{re.escape(section)}\]", x)), None) if section else 0
        if at is None:
            parts[-1] = parts[-1].rstrip("\n") + "\n\n"
            parts.append(f"[{section}]\n")
            at = len(parts) - 1
        new, n = re.subn(rf"(?m)^({key}\s*=\s*){OLD_VALUE}", _put(literal(value)), parts[at], count=1)
        if not n:
            head, _, rest = new.partition("\n") if section else ("", "", new)
            new = f"{head}\n{key} = {literal(value)}\n{rest}" if section else f"{key} = {literal(value)}\n{rest}"
        parts[at] = new
        text = "".join(parts)
    check_policy(tomllib.loads(text))
    replace_file(path, text)


def set_fields(path: Path, ids: set[str], fields: dict[str, str] | dict[str, bool]) -> None:
    """Set fields on the given model entries and leave every other byte alone."""
    parts = re.split(r"(?m)^(?=\[\[model\]\])", path.read_text())
    for i, part in enumerate(parts):
        m = re.search(r'(?m)^id\s*=\s*"([^"]+)"', part)
        if not m or m[1] not in ids:
            continue
        for name, value in fields.items():
            new = literal(value)
            part, n = re.subn(rf"(?m)^({name}\s*=\s*){OLD_VALUE}", _put(new), part)
            if not n:
                part = part.replace(m[0], f"{m[0]}\n{name} = {new}", 1)
        parts[i] = part
    replace_file(path, "".join(parts))


def mark_reviewed(path: Path, ids: set[str], today: date | None = None) -> None:
    set_fields(path, ids, {"reviewed": (today or date.today()).isoformat()})
