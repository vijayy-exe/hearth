"""Wait for a person's yes, typed in this terminal or clicked in the dashboard, whichever comes first."""

from __future__ import annotations

import json
import os
import select
import time

import typer

from ..session import data_dir, visible
from ..store.db import Store
from .approvals import digest

WAIT = 600.0


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def waiting(store: Store) -> list[dict]:
    """Requests whose program is still waiting. Others are dropped."""
    out = []
    for i, ts, kind, payload, show, h, pid, status in store.db.execute("SELECT * FROM inbox ORDER BY id").fetchall():
        if not alive(pid):
            store.db.execute("DELETE FROM inbox WHERE id=?", (i,))
            store.db.commit()
        elif status == "waiting":
            out.append({"id": i, "ts": ts, "kind": kind, "payload": json.loads(payload), "show": show, "hash": h})
    return out


def decide(store: Store, rid: int, hash_: str, yes: bool) -> bool:
    """Record the choice made in the dashboard. It counts only for the exact request that was shown."""
    row = next((r for r in waiting(store) if r["id"] == rid), None)
    if not row or row["hash"] != hash_ or digest(row["kind"], row["payload"]) != hash_:
        return False
    q = "UPDATE inbox SET status=? WHERE id=? AND hash=? AND status='waiting'"
    n = store.db.execute(q, ("approved" if yes else "denied", rid, hash_)).rowcount
    store.db.commit()
    return bool(n)


class ask:
    def __init__(self, store: Store, limit: float = WAIT):
        self.store, self.limit = store, limit

    def wait(self, kind: str, payload: dict, show: str) -> bool:
        show, h = visible(show), digest(kind, payload)
        typer.echo(show)
        dashboard = (data_dir() / "hearth.sock").exists()
        try:
            tty = open("/dev/tty")  # noqa: SIM115  approval comes from a person, never from piped input
        except OSError:
            tty = None
        if not tty and not dashboard:
            return False
        rid = self.store.db.execute(
            "INSERT INTO inbox(ts,kind,payload,show,hash,pid) VALUES(?,?,?,?,?,?)",
            (time.time(), kind, json.dumps(payload, sort_keys=True), show, h, os.getpid()),
        ).lastrowid
        self.store.db.commit()
        if tty:
            typer.echo("Approve exactly this? Type yes, or use the dashboard: ", nl=False)
        else:
            typer.echo("Waiting for your choice in the dashboard, under Approvals.")
        end = time.time() + self.limit
        try:
            while time.time() < end:
                if tty and select.select([tty], [], [], 0.5)[0]:
                    return tty.readline().strip().lower() == "yes"
                if not tty:
                    time.sleep(0.5)
                row = self.store.db.execute("SELECT status,hash FROM inbox WHERE id=?", (rid,)).fetchone()
                if not row:
                    return False
                if row[0] != "waiting":
                    typer.echo(f"{row[0]} in the dashboard")
                    return row == ("approved", h)
            typer.echo("no answer, so this was not approved")
            return False
        finally:
            self.store.db.execute("DELETE FROM inbox WHERE id=?", (rid,))
            self.store.db.commit()
            if tty:
                tty.close()
