"""Move data from the folder used before 1.1 to the new one."""

from __future__ import annotations

import fcntl
import subprocess
from pathlib import Path

from .store import crypto


def move_data(share: Path, key: str | None) -> Path | None:
    """Rename ai-router to hearth inside share. Returns the new folder, or None when there is nothing to do."""
    old, new = share / "ai-router", share / "hearth"
    if new.exists() or old.is_symlink() or not old.is_dir():
        return None
    db = old / "ai-router.db"
    with (old / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise crypto.CryptoError("a background job is running, try again when it is done") from e
        if db.exists():
            with crypto.exclusive(db, key if crypto.is_encrypted(db) else None) as held:  # refuses while in use
                if held.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise crypto.CryptoError("the old database is damaged, nothing was moved")
            crypto.drop_sidecars(db)
        old.rename(new)
    if db.name in {p.name for p in new.iterdir()}:
        (new / db.name).rename(new / "hearth.db")
    for tree in (new / "worktrees").glob("*"):  # git remembers where a delegate's worktree was
        subprocess.run(["git", "worktree", "repair"], cwd=tree, check=False, capture_output=True, timeout=30)
    return new
