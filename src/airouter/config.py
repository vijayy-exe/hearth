from __future__ import annotations

import math
import os
import re
import shlex
import tomllib
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .types import ModelEntry

_CHECKOUT = Path(__file__).resolve().parents[2]
CHECKOUT = (_CHECKOUT / "config" / "allowlist.toml").exists()  # False once installed as a tool
ROOT = _CHECKOUT if CHECKOUT else Path(__file__).parent / "_files"
PROJECT_CONFIG = ROOT / "config"
DOCS_DIR = ROOT / "docs"


def command() -> str:
    """How to start `ask` in a terminal, also from a folder that was never installed."""
    return f"uv run --directory {shlex.quote(str(ROOT))} ask" if CHECKOUT else "ask"


def user_config() -> Path:
    return Path.home() / ".config" / "hearth"


def data_dir() -> Path:
    """AIROUTER_DATA, then ~/.local/share/hearth. The folder used before 1.1 counts until `ask init` moves it."""
    if env := os.environ.get("AIROUTER_DATA"):
        return Path(env)
    share = Path.home() / ".local" / "share"
    old = share / "ai-router"
    return old if old.exists() and not (share / "hearth").exists() else share / "hearth"


def db_path() -> Path:
    new, old = data_dir() / "hearth.db", data_dir() / "ai-router.db"
    return old if old.exists() and not new.exists() else new


def find_config_dir() -> Path:
    """AIROUTER_CONFIG, then ~/.config/hearth, then its name before 1.1, then the shipped defaults.

    The current directory is never searched: a cloned repository could otherwise ship its own allowlist.
    """
    if env := os.environ.get("AIROUTER_CONFIG"):
        return Path(env).expanduser()
    for d in (user_config(), user_config().with_name("ai-router")):
        if (d / "allowlist.toml").exists():
            return d
    return PROJECT_CONFIG


def load_toml(path: Path) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def load_allowlist(d: Path | None = None) -> tuple[list[ModelEntry], int]:
    from .types import ModelEntry  # only here, so that the quick way in stays light

    d = d or find_config_dir()
    data = load_toml(d / "allowlist.toml")
    policy = d / "policy.toml"
    limit = check_policy(load_toml(policy))["paid"]["monthly_limit"] if policy.exists() else 0.0
    models = [ModelEntry(**{**m, "spend_limit": limit if m.get("paid") else 0}) for m in data.get("model", [])]
    return models, int(data.get("max_age_days", 30))


def cloud_catalogue(paid: bool) -> list[ModelEntry]:
    """Free or paid cloud models in use here, then the shipped ones that this settings folder does not have yet."""
    here, _ = load_allowlist()
    shipped = {m.id: m for m in load_allowlist(PROJECT_CONFIG)[0]}
    for m in here:  # short names came later than some settings folders
        m.aliases = m.aliases or (shipped[m.id].aliases if m.id in shipped else [])
    have = {m.id for m in here}
    found = here + [m for m in shipped.values() if m.id not in have]
    return [m for m in found if m.paid == paid and not m.local]


def paid_catalogue() -> list[ModelEntry]:
    return cloud_catalogue(paid=True)


def add_shipped(path: Path, mid: str) -> None:
    """Copy one entry from the shipped allowlist to the end of this one."""
    text = path.read_text()
    if any(m["id"] == mid for m in tomllib.loads(text).get("model", [])):
        return
    blocks = re.split(r"(?m)^(?=\[\[model\]\])", (PROJECT_CONFIG / "allowlist.toml").read_text())
    block = next(b for b in blocks if re.search(rf'(?m)^id\s*=\s*"{re.escape(mid)}"', b))
    replace_file(path, text.rstrip("\n") + "\n\n" + block.rstrip("\n") + "\n")


def load_policy(d: Path | None = None) -> dict:
    return check_policy(load_toml((d or find_config_dir()) / "policy.toml"))


def check_policy(pol: dict) -> dict:
    if pol.get("hedging") or pol.get("semantic_cache"):
        raise ValueError("policy.toml: hedging and semantic_cache must stay false")
    if not all(pol.get("approvals", {}).values()):
        raise ValueError("policy.toml: approvals cannot be turned off")
    at = pol.setdefault("assistant", {}).get("brief_at", "")
    if not isinstance(at, str) or not re.fullmatch(r"((?:[01]\d|2[0-3]):[0-5]\d)?", at):
        raise ValueError("policy.toml: assistant.brief_at must look like 08:00, or be empty")
    memory = pol.get("memory", {})
    yes_or_no = isinstance(memory, dict) and isinstance(memory.get("enabled", True), bool)
    if not yes_or_no:
        raise ValueError("policy.toml: memory.enabled must be true or false")
    web = pol.get("web", {})
    real = isinstance(web, dict) and isinstance(web.get("enabled", False), bool)
    if not real:
        raise ValueError("policy.toml: web.enabled must be true or false")
    # It becomes part of an address, so nothing but the name of a language may stand there.
    if not re.fullmatch(r"simple|[a-z]{2,3}(-[a-z]{2,12}){0,2}", str(web.get("language", "en"))):
        raise ValueError("policy.toml: web.language must be a language such as en, de or ta")
    limit = pol.setdefault("paid", {}).get("monthly_limit", 0)
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not math.isfinite(limit) or limit < 0:
        raise ValueError("policy.toml: paid.monthly_limit must be a number of US dollars, 0 or more")
    pol["paid"]["monthly_limit"] = float(limit)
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
                end = part.find("\n", m.end())
                end = len(part) if end < 0 else end
                part = f"{part[:end]}\n{name} = {new}{part[end:]}"
        parts[i] = part
    replace_file(path, "".join(parts))


def mark_reviewed(path: Path, ids: set[str], today: date | None = None) -> None:
    set_fields(path, ids, {"reviewed": (today or date.today()).isoformat()})
