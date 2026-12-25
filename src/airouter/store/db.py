from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, ts REAL, model TEXT, tier TEXT, task TEXT,
  prompt_hash TEXT, tokens_in INT, tokens_out INT, latency_ms INT, ok INT, cached INT DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS quota(model TEXT PRIMARY KEY, day TEXT, used INT, remaining INT, cooldown_until REAL);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, ts REAL, response TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts REAL, event TEXT, prev TEXT, hash TEXT);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, ts REAL, status TEXT, request TEXT, result TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, ts REAL, text TEXT);
"""


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            p.touch(mode=0o600)
            os.chmod(p, 0o600)
        self.db = sqlite3.connect(str(path), timeout=15)
        for attempt in range(50):
            try:  # SQLite skips its busy timeout here when two processes create the file together
                self.db.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError:
                if attempt == 49:
                    raise
                time.sleep(0.05)
        self.db.executescript(SCHEMA)

    def log(self, **f) -> None:
        cols = ",".join(f)
        self.db.execute(f"INSERT INTO ledger(ts,{cols}) VALUES(?,{','.join('?' * len(f))})", (time.time(), *f.values()))
        self.db.commit()

    def avg_latency(self, model: str, n: int = 20) -> float | None:
        """Rolling average in seconds over the last n real successes."""
        q = "SELECT latency_ms FROM ledger WHERE model=? AND ok=1 AND cached=0 ORDER BY id DESC LIMIT ?"
        r = self.db.execute(f"SELECT avg(latency_ms) FROM ({q})", (model, n)).fetchone()
        return r[0] / 1000 if r[0] is not None else None

    def cache_key(self, model: str, tier: str, prompt: str, context: str, extra: str = "") -> str:
        return sha(json.dumps([model, tier, sha(prompt), sha(context), sha(extra)]))

    def cache_get(self, key: str) -> str | None:
        r = self.db.execute("SELECT response FROM cache WHERE key=?", (key,)).fetchone()
        return r[0] if r else None

    def cache_put(self, key: str, response: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, time.time(), response))
        self.db.commit()

    def record_use(self, model: str, remaining: int | None = None) -> None:
        """Count one request today. A provider header, when present, replaces the known remainder."""
        self.db.execute(
            "INSERT INTO quota(model,day,used,remaining,cooldown_until) VALUES(?,?,1,?,0) "
            "ON CONFLICT(model) DO UPDATE SET used=CASE WHEN day=excluded.day THEN used+1 ELSE 1 END, "
            "remaining=excluded.remaining, day=excluded.day",
            (model, today(), remaining),
        )
        self.db.commit()

    def headroom(self, model: str, daily_limit: int) -> float:
        """Share of today's quota left, 0 to 1. Unknown quota counts as full."""
        r = self.db.execute("SELECT used,remaining FROM quota WHERE model=? AND day=?", (model, today())).fetchone()
        if not r:
            return 1.0
        used, remaining = r
        if remaining is not None:
            return min(1.0, remaining / max(daily_limit, remaining + used, 1))
        return max(0.0, 1 - used / daily_limit) if daily_limit else 1.0

    def set_cooldown(self, model: str, seconds: float) -> None:
        self.db.execute(
            "INSERT INTO quota(model,day,used,cooldown_until) VALUES(?,?,0,?) "
            "ON CONFLICT(model) DO UPDATE SET cooldown_until=excluded.cooldown_until",
            (model, today(), time.time() + seconds),
        )
        self.db.commit()

    def in_cooldown(self, model: str) -> bool:
        r = self.db.execute("SELECT cooldown_until FROM quota WHERE model=?", (model,)).fetchone()
        return bool(r and r[0] and r[0] > time.time())

    def audit(self, event: str) -> None:
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")  # two processes must not extend the same link
        r = self.db.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        prev, ts = r[0] if r else "genesis", time.time()
        self.db.execute(
            "INSERT INTO audit(ts,event,prev,hash) VALUES(?,?,?,?)", (ts, event, prev, sha(f"{prev}|{ts}|{event}"))
        )
        self.db.commit()

    def verify_audit(self) -> bool:
        prev = "genesis"
        for ts, event, p, h in self.db.execute("SELECT ts,event,prev,hash FROM audit ORDER BY id"):
            if p != prev or h != sha(f"{p}|{ts}|{event}"):
                return False
            prev = h
        return True
