"""Health checks. Each failure says how to fix it."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time

from pydantic import BaseModel

from . import client, jobs, menubar, secrets
from .assistant import desk
from .config import db_path
from .policy.engine import check
from .providers.base import ProviderError
from .session import Session, data_dir
from .store import backup, crypto
from .types import Tier


class Check(BaseModel):
    name: str
    state: str  # ok, fix or info
    detail: str
    fix: str = ""


def memory() -> tuple[float, float] | None:
    """Bytes of memory moved to disk, and bytes of memory in this Mac."""
    try:
        r = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "vm.swapusage", "hw.memsize"],
            check=False,
            capture_output=True,
            timeout=5,
            text=True,
        )
        used = re.search(r"used = ([\d.]+)M", r.stdout)
        return (float(used[1]) * 2**20, float(r.stdout.split()[-1])) if used else None
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


async def run_all(s: Session, daemon: bool = True) -> list[Check]:
    out: list[Check] = []

    def add(name: str, good: bool | None, detail: str, fix: str = "") -> None:
        state = "info" if good is None else "ok" if good else "fix"
        out.append(Check(name=name, state=state, detail=detail, fix="" if good else fix))

    try:
        have = await s.ollama.installed()
        add("ollama", True, "running")
    except ProviderError:
        have = None
        add("ollama", False, "not running", "open the Ollama app, or install it from ollama.com")
    for m in (x for x in s.allow if x.local and x.enabled):
        if have is not None and m.name not in have:
            add(m.id, False, "not pulled", f"ollama pull {m.name}")
        elif why := check(m, Tier.private, s.max_age):
            add(m.id, False, why, "ask review")
        elif have is not None:
            add(m.id, True, "ready")
    if not any(m.local and m.enabled for m in s.allow):
        add("local models", False, "none enabled", "enable one in config/allowlist.toml, then: ask review")
    if s.embed_model and have is not None and not {s.embed_model, f"{s.embed_model}:latest"} & have:
        add("embedding model", False, f"{s.embed_model} is not pulled", f"ollama pull {s.embed_model}")
    due = dict(s.billing())
    for m in (x for x in s.allow if not x.local):
        if not m.enabled:
            if not m.paid:
                add(m.id, None, "disabled")
            continue
        left, key = due[m.id], next((k for k in m.needs if not secrets.get_secret(k)), None)
        if key:
            add(m.id, False, f"key {key} is missing", f"ask set-key {key}")
        elif left is None or left < 0:
            add(m.id, False, "off, the price or billing check is overdue", "ask billing confirm")
        elif why := check(m, m.tiers[0], s.max_age):
            add(m.id, False, why, "check its entry in config/allowlist.toml")
        else:
            if m.paid:
                add(m.id, True, f"ready, ${s.store.spent():.2f} of ${m.spend_limit:.2f} used this month")
                continue
            add(m.id, True, f"ready, {left} days until the billing check")
    free = shutil.disk_usage(data_dir()).free / 1e9
    add("disk space", free > 5, f"{free:.0f} GB free", "free some space, models and swap need it")
    if swap := memory():
        gb = f"{swap[0] / 2**30:.1f} GB is on disk"
        tight = f"short of memory, {gb}. Answers on this Mac are slow until large apps or virtual machines are closed"
        add("memory", None, tight if swap[0] > swap[1] / 3 else f"enough, {gb}")
    row = s.store.db.execute("PRAGMA quick_check").fetchone()
    add("database", row[0] == "ok", "sound" if row[0] == "ok" else "damaged", "ask backup restore")
    add("audit log", s.store.verify_audit(), "hash chain checked", "someone changed the log, compare it with a backup")
    encrypted = crypto.is_encrypted(db_path())
    add("encryption", True if encrypted else None, "on" if encrypted else "off, turn on with: ask encrypt")
    kept = [p for p in backup.listing(s.backup_dir) if backup.DAILY.fullmatch(p.name)]
    if not kept:
        add("backups", False, "none yet", "ask backup now")
    else:
        age = (time.time() - kept[0].stat().st_mtime) / 86400
        add("backups", age < 3, f"{len(kept)} kept, newest {age:.1f} days old", "ask backup now")
    if daemon:
        try:
            h = await client.call("health")
            add("daemon", True, f"running, pid {h['pid']}, dashboard {h.get('dashboard', 'off')}")
        except client.Unavailable as e:
            add("daemon", None, f"{e}, questions are answered in the terminal process")
    if on := menubar.installed():
        old = menubar.built() != menubar.version() or on[4] != sys.executable
        add("menu bar", not old, f"on, {on[3]}", "it is from another version, run: ask menu on")
    if desk.settings(s)["enabled"]:
        d = desk.Desk(s)
        bad = d.get("problems", {})
        d.close()
        add("assistant", not bad, ", ".join(bad) + " not read" if bad else "connected", next(iter(bad.values()), ""))
    add("background jobs", None, jobs.power_block() or "allowed now")
    return out
