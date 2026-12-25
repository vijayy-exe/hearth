from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Mapping

from ..classify.rules import classify_task
from ..policy.engine import check, resolve_tier
from ..providers.base import Provider, ProviderError
from ..store.db import Store, sha
from ..types import Decision, ModelEntry, Request, Tier, Usage

ANSWER_TOKENS = 1024  # room kept free for the reply


def estimate_tokens(req: Request) -> int:
    """About three characters per token, which overestimates for English text."""
    return req.chars() // 3 + 100


def score(m: ModelEntry, store: Store) -> float:
    """Quality, minus up to 1.5 for a slow rolling average, minus up to 2 as quota runs out."""
    slow = min((store.avg_latency(m.id) or 0) / 30, 1.5)
    return m.quality - slow - 2 * (1 - store.headroom(m.id, m.daily_limit))


def decide(
    req: Request,
    allow: list[ModelEntry],
    max_age: int,
    store: Store,
    default_tier: Tier = Tier.private,
    cloud_first: bool = False,
) -> Decision:
    tier, task = resolve_tier(req, default_tier), classify_task(req)
    refused: dict[str, str] = {}
    ok: list[ModelEntry] = []
    need = estimate_tokens(req) + ANSWER_TOKENS
    for m in allow:
        if req.model and m.id != req.model:
            continue
        why = check(m, tier, max_age)
        if not why and store.in_cooldown(m.id):
            why = "cooling down"
        if not why and store.headroom(m.id, m.daily_limit) <= 0:
            why = "daily quota used"
        if not why and task not in m.capabilities and task != "chat":
            why = f"lacks capability {task}"
        if not why and m.max_context and need > m.max_context:
            why = f"input too long, about {need} tokens for a {m.max_context} token window"
        if why:
            refused[m.id] = why
        else:
            ok.append(m)
    if req.model and not refused and not ok:
        refused[req.model] = "not in the allowlist"
    # Local first, unless the user chose cloud first, which only ever applies to public questions.
    cloud = cloud_first and tier == Tier.public
    ok.sort(key=lambda m: (m.local == cloud, -score(m, store)))
    return Decision(tier=tier, task=task, candidates=[m.id for m in ok], refused=refused)


async def run(
    req: Request,
    allow: list[ModelEntry],
    providers: Mapping[str, Provider],
    store: Store,
    max_age: int,
    max_fallbacks: int = 2,
    default_tier: Tier = Tier.private,
    use_cache: bool = True,
    cloud_first: bool = False,
) -> AsyncIterator[str]:
    d = decide(req, allow, max_age, store, default_tier, cloud_first)
    if not d.candidates:
        reasons = "; ".join(f"{k}: {v}" for k, v in d.refused.items()) or "the allowlist is empty"
        raise ProviderError(f"no allowed model for this request. {reasons}", retryable=False)
    by_id = {m.id: m for m in allow}
    tries = d.candidates[: min(max_fallbacks, 2) + 1]
    for attempt, mid in enumerate(tries):
        entry, started, sent, usage = by_id[mid], time.time(), False, Usage()
        extra = json.dumps([req.history, req.think])
        key = store.cache_key(mid, d.tier.value, req.prompt, req.context, extra)

        def log(ok: int, error: str | None = None, cached: int = 0) -> None:
            store.log(
                model=mid,
                tier=d.tier.value,
                task=d.task,
                prompt_hash=sha(req.prompt),
                tokens_in=usage.tokens_in,
                tokens_out=usage.tokens_out,
                latency_ms=int((time.time() - started) * 1000),
                ok=ok,
                cached=cached,
                error=error,
            )

        if use_cache and (hit := store.cache_get(key)) is not None:
            log(1, cached=1)
            yield hit
            return
        out: list[str] = []
        if not entry.local:
            store.audit(f"external_call {mid} {d.tier.value} {sha(req.prompt)}")
        try:
            async for chunk in providers[entry.provider].stream(entry, req):
                if isinstance(chunk, Usage):
                    usage = chunk
                    continue
                sent = True
                out.append(chunk)
                yield chunk
            if not sent:
                raise ProviderError("empty answer")
        except ProviderError as e:
            usage.remaining = e.remaining if usage.remaining is None else usage.remaining
            store.record_use(mid, usage.remaining)
            log(0, str(e))
            if e.cooldown:
                store.set_cooldown(mid, e.cooldown)
            # Never fall back after partial streaming.
            if sent or not e.retryable or attempt == len(tries) - 1:
                raise
            continue
        except BaseException:  # Ctrl C or a closed stream still belongs in the ledger
            store.record_use(mid)
            log(0, "interrupted")
            raise
        store.record_use(mid, usage.remaining)
        store.cache_put(key, "".join(out))
        log(1)
        return
