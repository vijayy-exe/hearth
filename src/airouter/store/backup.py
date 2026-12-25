"""One database copy a day, the last seven kept, and a restore that can be undone."""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

from . import crypto
from .db import Store

KEEP = 7
KEEP_UNDO = 2
DAILY = re.compile(r"hearth-\d{4}-\d{2}-\d{2}\.db")


def listing(folder: Path) -> list[Path]:
    """Newest first. Undo copies from a restore are included."""
    return sorted(folder.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.exists() else []


def due(folder: Path) -> bool:
    return not (folder / f"hearth-{time.strftime('%Y-%m-%d')}.db").exists()


def copy(store: Store, target: Path, key: str | None) -> Path:
    """Copy a live database. The copy has the same encryption, and only appears once it has passed a check."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = target.with_suffix(f".{os.getpid()}.part")
    os.close(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600))
    try:
        out = crypto.connect(tmp, None) if key is None else crypto.cipher.connect(str(tmp))
        try:
            if key:
                out.execute(f"PRAGMA key={crypto._pragma(key)}")
            store.db.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")
        finally:
            out.close()
        if not crypto.sound(tmp, key) or crypto.is_encrypted(tmp) != bool(key):
            raise crypto.CryptoError("the backup did not pass its check and was thrown away")
        os.replace(tmp, target)
    finally:
        crypto.drop_sidecars(tmp)
        tmp.unlink(missing_ok=True)
    return target


def daily(store: Store, folder: Path, key: str | None, force: bool = False) -> Path | None:
    """Make today's backup if it is missing, then drop all but the newest seven days."""
    if not force and not due(folder):
        return None
    made = copy(store, folder / f"hearth-{time.strftime('%Y-%m-%d')}.db", key)
    old = sorted((p for p in folder.glob("*.db") if DAILY.fullmatch(p.name)), reverse=True)[KEEP:]
    for p in old:
        p.unlink()
    return made


def restore(path: Path, chosen: Path, key: str | None) -> Path | None:
    """Put a backup in place of the database. Returns a copy of what was there before."""
    locked = crypto.is_encrypted(chosen)
    if not crypto.sound(chosen, key if locked else None):
        raise crypto.CryptoError(f"{chosen.name} cannot be opened or is damaged, nothing was changed")
    tmp = path.with_suffix(".restoring")
    try:
        shutil.copyfile(chosen, tmp)
        tmp.chmod(0o600)
        if key and not locked:  # an older, open backup must not undo encryption
            crypto.convert(tmp, None, key)
        undo = None
        if path.exists():
            current = key if crypto.is_encrypted(path) else None
            undo = chosen.parent / f"before-restore-{time.strftime('%Y%m%d-%H%M%S')}.db"
            store = Store(path, current)
            try:
                copy(store, undo, current)
            finally:
                store.db.close()
            with crypto.exclusive(path, current):
                os.replace(tmp, path)
                crypto.drop_sidecars(path)
            for p in sorted(chosen.parent.glob("before-restore-*.db"), reverse=True)[KEEP_UNDO:]:
                p.unlink()
        else:
            os.replace(tmp, path)
        return undo
    finally:
        crypto.drop_sidecars(tmp)
        tmp.unlink(missing_ok=True)
