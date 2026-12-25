from __future__ import annotations

import fcntl
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from .store.db import Store
from .types import Request


def enqueue(store: Store, req: Request) -> int:
    cur = store.db.execute(
        "INSERT INTO jobs(ts,status,request) VALUES(?,'queued',?)", (time.time(), req.model_dump_json())
    )
    store.db.commit()
    return int(cur.lastrowid or 0)


def power_block(run=subprocess.run) -> str | None:
    """Reason to hold background work, or None. Low battery and thermal pressure both hold it."""
    try:
        batt = run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
        therm = run(["pmset", "-g", "therm"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    pct = re.search(r"(\d+)%", batt)
    if "Battery Power" in batt and pct and int(pct[1]) < 25:
        return f"battery at {pct[1]}%"
    speed = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", therm)
    if speed and int(speed[1]) < 80:
        return "Mac is running hot"
    return None


def spawn_worker() -> None:
    """Detached process that drains the queue and exits. Extra workers wait on the lock, then find nothing."""
    subprocess.Popen(
        [sys.executable, "-m", "airouter.cli", "_worker"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def drain(
    store: Store,
    answer: Callable[[Request], str],
    lock: Path,
    hold: Callable[[], str | None] = power_block,
    wait: float = 60,
    max_waits: int = 120,
) -> int:
    """Run queued jobs one at a time. After max_waits holds, leave the rest queued."""
    done = waits = 0
    with lock.open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        store.db.execute("UPDATE jobs SET status='queued' WHERE status='running'")  # left by a crash
        store.db.commit()
        while row := store.db.execute("SELECT id,request FROM jobs WHERE status='queued' ORDER BY id").fetchone():
            if why := hold():
                store.db.execute("UPDATE jobs SET error=? WHERE status='queued'", (f"waiting: {why}",))
                store.db.commit()
                waits += 1
                if waits > max_waits:
                    break
                time.sleep(wait)
                continue
            jid, raw = row
            store.db.execute("UPDATE jobs SET status='running', error=NULL WHERE id=?", (jid,))
            store.db.commit()
            try:
                result, status, error = answer(Request.model_validate_json(raw)), "done", None
            except Exception as e:  # noqa: BLE001  one bad job must not stop the queue
                result, status, error = None, "failed", str(e)
            store.db.execute("UPDATE jobs SET status=?, result=?, error=? WHERE id=?", (status, result, error, jid))
            store.db.commit()
            done += 1
    return done
