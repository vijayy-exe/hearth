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

RETRIES = (30.0, 120.0, 600.0)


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
        [sys.executable, "-m", "airouter", "_worker"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def notify(jid: int, ok: bool) -> None:
    say(f"Job {jid} is done." if ok else f"Job {jid} failed.")


def say(text: str) -> None:
    """A macOS notification. Never pass private text, since it can show on a locked screen."""
    script = ["-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Hearth"', "-e", "end run"]
    try:
        subprocess.run(["osascript", *script, text], check=False, capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def pending(store: Store) -> bool:
    return bool(store.db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone())


def due(store: Store) -> bool:
    q = "SELECT 1 FROM jobs WHERE status='running' OR (status='queued' AND not_before<=?) LIMIT 1"
    return bool(store.db.execute(q, (time.time(),)).fetchone())


def worker_running(lock: Path) -> bool:
    with lock.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except OSError:
            return True


def retry(store: Store, jid: int) -> bool:
    q = "UPDATE jobs SET status='queued', attempts=0, not_before=0, error=NULL WHERE id=? AND status IN ('failed','cancelled')"
    n = store.db.execute(q, (jid,)).rowcount
    store.db.commit()
    return bool(n)


def cancel(store: Store, jid: int) -> bool:
    """A queued job never starts. A running one finishes its current answer, which is then thrown away."""
    q = "UPDATE jobs SET status='cancelled', error='cancelled by you' WHERE id=? AND status IN ('queued','running')"
    n = store.db.execute(q, (jid,)).rowcount
    store.db.commit()
    return bool(n)


def drain(
    store: Store,
    answer: Callable[[Request], str],
    lock: Path,
    hold: Callable[[Request], str | None] = lambda _: power_block(),
    wait: float = 60,
    max_waits: int = 120,
    tell: Callable[[int, bool], None] = lambda jid, ok: None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run queued jobs one at a time. Failures that may pass are retried later, at most RETRIES times."""
    done = waits = 0
    with lock.open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        store.db.execute("UPDATE jobs SET status='queued' WHERE status='running'")  # left by a crash or restart
        store.db.commit()
        while rows := store.db.execute(
            "SELECT id,request,attempts,not_before FROM jobs WHERE status='queued' ORDER BY not_before>?, id",
            (time.time(),),
        ).fetchall():
            ready = [r for r in rows if r[3] <= time.time()]
            if not ready:
                sleep(max(0.05, min(wait, min(r[3] for r in rows) - time.time())))
                continue
            for jid, raw, attempts, _ in ready:  # a held local job does not block a public one behind it
                req = Request.model_validate_json(raw)
                if not (why := hold(req)):
                    break
                store.db.execute("UPDATE jobs SET error=? WHERE id=?", (f"waiting: {why}", jid))
                store.db.commit()
            else:
                waits += 1
                if waits > max_waits:
                    break
                sleep(wait)
                continue
            store.db.execute(
                "UPDATE jobs SET status='running', error=NULL, attempts=attempts+1 WHERE id=? AND status='queued'",
                (jid,),
            )
            store.db.commit()
            result, status, error, later = None, "done", None, 0.0
            try:
                result = answer(req)
            except Exception as e:  # noqa: BLE001  one bad job must not stop the queue
                status, error = "failed", str(e) or e.__class__.__name__
                if attempts < len(RETRIES) and getattr(e, "retryable", False):
                    status, later = "queued", time.time() + RETRIES[attempts]
                    error = f"try {attempts + 2} in {RETRIES[attempts]:.0f}s after: {error}"
                    if partial := getattr(e, "partial_model", ""):  # no fallback once a model has begun
                        raw = req.model_copy(update={"model": partial}).model_dump_json()
            store.db.execute(
                "UPDATE jobs SET status=?, result=?, error=?, not_before=?, request=?, finished=? "
                "WHERE id=? AND status='running'",
                (status, result, error, later, raw, time.time(), jid),
            )
            store.db.commit()
            if status != "queued":
                done += 1
                tell(jid, status == "done")
    return done
