from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

from ..types import Decision, Request
from . import crypto, graph, words

SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, ts REAL, model TEXT, tier TEXT, task TEXT,
  prompt_hash TEXT, tokens_in INT, tokens_out INT, latency_ms INT, ok INT, cached INT DEFAULT 0, error TEXT);
CREATE TABLE IF NOT EXISTS quota(model TEXT PRIMARY KEY, day TEXT, used INT, remaining INT, cooldown_until REAL);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, ts REAL, response TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts REAL, event TEXT, prev TEXT, hash TEXT);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, ts REAL, status TEXT, request TEXT, result TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, ts REAL, text TEXT);
CREATE TABLE IF NOT EXISTS answers(id INTEGER PRIMARY KEY, ts REAL, source TEXT, model TEXT, tier TEXT, task TEXT,
  request TEXT, answer TEXT, decision TEXT, rating INT DEFAULT 0, reason TEXT, state TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS answers_rated ON answers(model, task) WHERE rating != 0;
CREATE TABLE IF NOT EXISTS eval_cases(id TEXT PRIMARY KEY, body TEXT);
CREATE TABLE IF NOT EXISTS eval_results(id INTEGER PRIMARY KEY, ts REAL, rev TEXT, model TEXT, suite TEXT,
  case_id TEXT, task TEXT, ok INT, ms INT, why TEXT);
CREATE INDEX IF NOT EXISTS eval_latest ON eval_results(model, case_id, id);
CREATE INDEX IF NOT EXISTS ledger_model ON ledger(model, id);
CREATE TABLE IF NOT EXISTS inbox(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, payload TEXT, show TEXT, hash TEXT,
  pid INT, status TEXT DEFAULT 'waiting');
CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY, body TEXT);
CREATE TABLE IF NOT EXISTS spend(id INTEGER PRIMARY KEY, ts REAL, month TEXT, model TEXT, usd REAL, final INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY, ts REAL, text TEXT, due REAL, every TEXT DEFAULT '',
  done REAL, told REAL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""

# What `recall.py` finds. Before 1.9 this wish was saved as part of a question.
WISH = (
    "\n\nUse only the text above and cite the [file:line] of each passage you use. "
    "If it does not say, reply that the files do not say."
)
FOUND = (
    words.Source(
        "answers", 0, "replace(json_extract({r}.request,'$.prompt'),'" + WISH + "','')", "{r}.answer", "request, answer"
    ),
    words.Source("notes", 1, "''", "{r}.text", "text"),
    words.Source("reminders", 2, "{r}.text", "''", "text"),
)

# Columns added after 1.0. Older databases gain them when they are opened.
ADDED = [
    ("jobs", "attempts", "INT DEFAULT 0"),
    ("jobs", "not_before", "REAL DEFAULT 0"),
    ("jobs", "finished", "REAL"),
    ("answers", "chat", "TEXT DEFAULT ''"),
    ("answers", "replaced", "INT DEFAULT 0"),
    ("answers", "receipt", "TEXT DEFAULT '{}'"),
]


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def month() -> str:
    return today()[:7]


class Store:
    def __init__(self, path: str | Path = ":memory:", key: str | None = None):
        if str(path) != ":memory:":
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            p.touch(mode=0o600)
            os.chmod(p, 0o600)
        self.db: sqlite3.Connection = crypto.connect(path, key)
        for attempt in range(50):
            try:  # SQLite skips its busy timeout here when two processes create the file together
                self.db.execute("PRAGMA journal_mode=WAL")
                break
            except crypto.LOCKED:
                if attempt == 49:
                    raise
                time.sleep(0.05)
        self.db.executescript(SCHEMA)
        for table, col, kind in ADDED:
            if col not in {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}:
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
                except crypto.LOCKED as e:
                    if "duplicate" not in str(e):  # another process added it first
                        raise
        self.db.executescript(graph.SCHEMA)
        words.setup(self.db, FOUND)

    def log(self, **f) -> None:
        cols = ",".join(f)
        self.db.execute(f"INSERT INTO ledger(ts,{cols}) VALUES(?,{','.join('?' * len(f))})", (time.time(), *f.values()))
        self.db.commit()

    def avg_latency(self, model: str, n: int = 20) -> float | None:
        """Rolling average in seconds over the last n real successes."""
        q = "SELECT latency_ms FROM ledger WHERE model=? AND ok=1 AND cached=0 ORDER BY id DESC LIMIT ?"
        r = self.db.execute(f"SELECT avg(latency_ms) FROM ({q})", (model, n)).fetchone()
        return r[0] / 1000 if r[0] is not None else None

    def save_answer(
        self, source: str, model: str, req: Request, d: Decision, answer: str, receipt: dict | None = None
    ) -> int:
        """Keep an answer together with its links. The receipt names what was recalled for it, never its words."""
        now, got = time.time(), receipt or {}
        cols = "ts,source,model,tier,task,request,answer,decision,chat,receipt"
        row = (now, source, model, d.tier.value, d.task, req.model_dump_json(), answer, d.model_dump_json(), req.chat)
        cur = self.db.execute(f"INSERT INTO answers({cols}) VALUES(?,?,?,?,?,?,?,?,?,?)", (*row, json.dumps(got)))
        graph.add_answer(self.db, aid := int(cur.lastrowid or 0), req.used, got, now)
        self.db.commit()
        return aid

    def thumbs(self, model: str, task: str) -> tuple[int, int]:
        q = "SELECT coalesce(sum(rating>0),0), coalesce(sum(rating<0),0) FROM answers WHERE model=? AND task=? AND rating!=0"
        return self.db.execute(q, (model, task)).fetchone()

    def _latest(self, model: str, where: str, arg: str) -> tuple[int, int]:
        """Passes and total over the newest result of each case."""
        q = (
            "SELECT coalesce(sum(ok),0), count(*) FROM eval_results WHERE id IN "
            f"(SELECT max(id) FROM eval_results WHERE model=? GROUP BY case_id) AND {where}"
        )
        return self.db.execute(q, (model, arg)).fetchone()

    def eval_rate(self, model: str, task: str) -> tuple[int, int]:
        return self._latest(model, "suite!='injection' AND task=?", task)

    def injection_rate(self, model: str) -> tuple[int, int]:
        return self._latest(model, "suite=?", "injection")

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

    def spent(self) -> float:
        """US dollars this month at paid vendors. Answers whose bill is unknown count at their highest price."""
        return self.db.execute("SELECT coalesce(sum(usd),0.0) FROM spend WHERE month=?", (month(),)).fetchone()[0]

    def reserve(self, model: str, usd: float, limit: float) -> int | None:
        """Set the highest possible price aside before a paid call. None when it does not fit in the limit."""
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")  # two processes must not both take the last of it
        try:
            if not self.spent() + usd <= limit:
                return None
            q = "INSERT INTO spend(ts,month,model,usd) VALUES(?,?,?,?)"
            return self.db.execute(q, (time.time(), month(), model, usd)).lastrowid
        finally:
            self.db.commit()

    def settle(self, held: int, usd: float) -> None:
        self.db.execute("UPDATE spend SET usd=?, final=1 WHERE id=?", (usd, held))
        self.db.commit()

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
