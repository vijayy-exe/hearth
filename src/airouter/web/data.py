"""Numbers for the pages. Every figure is a count over rows that the Activity page can list."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime, timedelta

from ..policy.engine import check, days_left
from ..session import Session
from ..types import ModelEntry, Tier

FILTERS = {
    "failed": "ok=0",
    "cached": "cached=1",
    "local": "model LIKE 'ollama/%'",
    "cloud": "model NOT LIKE 'ollama/%'",
}


def since(days: int) -> float:
    """Local midnight at the start of the first day shown."""
    return datetime.combine(date.today() - timedelta(days=days - 1), datetime.min.time()).timestamp()


def activity(s: Session, days: int, only: str = "", model: str = "", limit: int = 300) -> tuple[int, list[dict]]:
    where, args = "ts>=?", [since(days)]
    if only in FILTERS:
        where += f" AND {FILTERS[only]}"
    more: list[float | str] = [*args]
    if model:
        where += " AND model=?"
        more.append(model)
    cols = "id,ts,model,tier,task,tokens_in,tokens_out,latency_ms,ok,cached,error"
    total = s.store.db.execute(f"SELECT count(*) FROM ledger WHERE {where}", more).fetchone()[0]
    rows = s.store.db.execute(f"SELECT {cols} FROM ledger WHERE {where} ORDER BY id DESC LIMIT ?", (*more, limit))
    return total, [dict(zip(cols.split(","), r, strict=True)) for r in rows]


def median(values: list[int]) -> int | None:
    return sorted(values)[len(values) // 2] if values else None


def overview(s: Session, days: int) -> dict:
    q = "SELECT ts,model,tokens_in,tokens_out,latency_ms,ok,cached FROM ledger WHERE ts>=?"
    rows = s.store.db.execute(q, (since(days),)).fetchall()
    names = [(date.today() - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
    at = {n: i for i, n in enumerate(names)}
    local, cloud, cached = [0] * days, [0] * days, [0] * days
    free_in = free_out = 0  # answers that cost nothing
    paid = {m.id for m in s.allow if m.paid}
    tin = tout = failed = 0
    speed: dict[str, list[int]] = {}
    for ts, model, ti, to, ms, ok, hit in rows:
        i = at.get(date.fromtimestamp(ts).isoformat())
        if i is None:
            continue
        (cached if hit else local if model.startswith("ollama/") else cloud)[i] += 1
        failed += not ok
        if not hit:
            tin += ti or 0
            tout += to or 0
            if model not in paid:
                free_in += ti or 0
                free_out += to or 0
            if ok and ms:
                speed.setdefault(model, []).append(ms)
    price = s.policy.get("overview", {})
    pin, pout = float(price.get("price_in", 0) or 0), float(price.get("price_out", 0) or 0)
    return {
        "days": names,
        "local": local,
        "cloud": cloud,
        "cached": cached,
        "total": len(rows),
        "n_local": sum(local),
        "n_cloud": sum(cloud),
        "n_cached": sum(cached),
        "share": round(100 * sum(local) / max(sum(local) + sum(cloud), 1)),
        "tokens_in": tin,
        "tokens_out": tout,
        "failed": failed,
        "saved": (free_in * pin + free_out * pout) / 1e6 if pin or pout else None,
        "price": (pin, pout, price.get("price_source", "")),
        "limit": s.policy["paid"]["monthly_limit"],
        "spent": s.store.spent(),
        "speed": sorted((median(v), m, len(v)) for m, v in speed.items()),
    }


def quotas(s: Session) -> list[dict]:
    """Use of each enabled cloud model today. Our count restarts at midnight UTC."""
    now = datetime.now(UTC)
    reset = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC).astimezone()
    out = []
    for m in s.allow:
        if m.local or not m.enabled:
            continue
        row = s.store.db.execute(
            "SELECT day,used,remaining,cooldown_until FROM quota WHERE model=?", (m.id,)
        ).fetchone()
        day, used, remaining, cool = row or ("", 0, None, 0)
        if day != now.date().isoformat():
            used, remaining = 0, None
        wait = max(0, round((cool or 0) - time.time()))
        out.append(
            {
                "id": m.id,
                "used": used,
                "limit": m.daily_limit,
                "remaining": remaining,
                "share": 1 - s.store.headroom(m.id, m.daily_limit),
                "reset": reset.strftime("%H:%M"),
                "cooldown": wait,
                "left": days_left(m, s.max_age),
                "paid": m.paid,
            }
        )
    return out


def model_row(s: Session, m: ModelEntry, installed: set[str] | None) -> dict:
    widest = next((t for t in (Tier.public, Tier.internal, Tier.private) if t in m.tiers), Tier.private)
    why = check(m, widest, s.max_age)
    if not why and m.local and installed is not None and m.name not in installed:
        why = "not pulled"
    good, total = s.store._latest(m.id, "suite!=?", "injection")
    safe, tried = s.store.injection_rate(m.id)
    q = "SELECT latency_ms FROM ledger WHERE model=? AND ok=1 AND cached=0 AND latency_ms>0 ORDER BY id DESC LIMIT 20"
    return {
        "m": m,
        "why": why,
        "state": "off" if not m.enabled else "fix" if why else "ok",
        "evals": (good, total),
        "injection": (safe, tried),
        "latency": median([r[0] for r in s.store.db.execute(q, (m.id,))]),
        "left": None if m.local else days_left(m, s.max_age),
        "can_verify": m.enabled and not why and Tier.public in m.tiers,
    }
