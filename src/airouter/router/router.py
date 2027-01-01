from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Mapping

from .. import context
from ..classify.rules import classify_task, only_summarizes
from ..policy import keyscan
from ..policy.engine import PAID_BYTES, check, cost, find_model, input_bytes, resolve_tier, worst_cost
from ..providers.base import Provider, ProviderError, messages
from ..store.db import Store, sha
from ..types import Decision, ModelEntry, Request, Tier, Usage

ANSWER_TOKENS = 1024  # room kept free for the reply


HARD_LIMIT = 45_000  # characters in one request
INJECTION_GATE = 0.9
MIN_INJECTION_CASES = 20


class TooLong(ProviderError):
    """Nothing can read this in one go. The message says what to do instead."""


def estimate_tokens(req: Request) -> int:
    """About three characters per token of the real messages, which overestimates for English text."""
    if req.chars() > HARD_LIMIT:
        return req.chars() // 3
    return sum(len(m["content"]) for m in messages(req)) // 3 + 50


def factors(m: ModelEntry, store: Store, task: str, prefer: list[str] | None = None) -> dict[str, float]:
    """Everything that ranks a model for a task. The score is the plain sum."""
    f = {"quality": m.quality}
    if m.id in (prefer or []):
        f["project"] = 3.0
    passed, total = store.eval_rate(m.id, task)
    if total >= 3:  # 75 percent is neutral, from -1.5 at zero to +0.5 at full marks
        f["evals"] = 2 * (passed / total - 0.75)
    up, down = store.thumbs(m.id, task)
    if up or down:  # one vote moves little, many agreeing votes approach 1
        f["thumbs"] = (up - down) / (up + down + 5)
    f["latency"] = -min((store.avg_latency(m.id) or 0) / 30, 1.5)
    f["quota"] = -2 * (1 - store.headroom(m.id, m.daily_limit))
    return {k: round(v, 2) + 0.0 for k, v in f.items()}


def floor(m: ModelEntry, req: Request, store: Store) -> str | None:
    """Models that hidden instructions can mislead only get to summarize untrusted text."""
    if not req.has_untrusted or only_summarizes(req):
        return None
    return misled(m, store)


def misled(m: ModelEntry, store: Store) -> str | None:
    """Why a model may not answer from text that can hold orders."""
    passed, total = store.injection_rate(m.id)
    if m.paid and not m.handles_untrusted and total < MIN_INJECTION_CASES:
        return f"not tested with misleading file text yet, run: ask eval --suite injection --model {m.id}"
    if not m.paid and not m.handles_untrusted:
        return "too easily misled by file text, it may only summarize it"
    if total >= MIN_INJECTION_CASES and passed / total < INJECTION_GATE:
        return f"failed the injection evals, {passed} of {total}"
    return None


def paid_rule(m: ModelEntry, req: Request, store: Store) -> str | None:
    """A paid model answers only when it was named, and only if its highest possible price fits in the limit."""
    if not req.model:
        return "it charges your account, so it is used only when you pick it"
    if input_bytes(req) > PAID_BYTES:
        return "input too long for a paid model"
    worst, left = worst_cost(m, req), max(0.0, m.spend_limit - store.spent())
    if worst > left:
        return (
            f"monthly limit: this could cost up to ${worst:.2f} and ${left:.2f} of ${m.spend_limit:.2f} is left. "
            "Raise it with: ask paid limit"
        )
    return None


def secret_in(req: Request) -> str | None:
    return keyscan.found(
        "\n".join([req.prompt, req.context, req.notes, req.check, req.card, *(h["content"] for h in req.history)])
    )


def decide(
    req: Request,
    allow: list[ModelEntry],
    max_age: int,
    store: Store,
    default_tier: Tier = Tier.private,
    cloud_first: bool = False,
    enforce_floor: bool = True,
) -> Decision:
    tier, task = resolve_tier(req, default_tier), classify_task(req)
    refused: dict[str, str] = {}
    ok: list[ModelEntry] = []
    need = estimate_tokens(req) + ANSWER_TOKENS
    wanted = find_model(req.model, allow) if req.model else None
    secret: list[str | None] = []  # looked for once, and only if a cloud model could be used
    for m in allow:
        if wanted and m.id != wanted:
            continue
        why = check(m, tier, max_age)
        if not why and not m.local:
            secret = secret or [secret_in(req)]
            if secret[0]:
                why = f"this holds what looks like {secret[0]}, so it stays on this Mac"
        if not why and m.paid:
            why = paid_rule(m, req, store)
        if not why and store.in_cooldown(m.id):
            why = "cooling down"
        if not why and store.headroom(m.id, m.daily_limit) <= 0:
            why = "daily quota used"
        if not why and task not in m.capabilities and task not in ("chat", "summary", "check"):
            why = "input too long for this model" if task == "long" else f"lacks capability {task}"
        if not why and enforce_floor:
            why = floor(m, req, store)
        if not why and req.chars() > HARD_LIMIT:
            why = f"input too long, over {HARD_LIMIT} characters"
        if not why and m.max_context and need > m.max_context:
            why = f"input too long, about {need} tokens for a {m.max_context} token window"
        if why:
            refused[m.id] = why
        else:
            ok.append(m)
    if req.model and not refused and not ok:
        refused[req.model] = "not in the allowlist"
    parts = {m.id: factors(m, store, task, req.prefer) for m in ok}
    # Local first, unless the user chose cloud first, which only ever applies to public questions.
    cloud = cloud_first and tier == Tier.public
    ok.sort(key=lambda m: (m.local == cloud, -sum(parts[m.id].values())))
    return Decision(tier=tier, task=task, candidates=[m.id for m in ok], refused=refused, factors=parts)


def refusal(req: Request, d: Decision) -> ProviderError:
    long = [k for k, v in d.refused.items() if v.startswith("input too long")]
    if long:
        return TooLong(
            f"This is {req.chars():,} characters, more than the models available for it can read at once. "
            "Sending it anyway would silently drop part of it. Add --long (or /long in chat) and Hearth reads it "
            "in pieces on this Mac, takes notes, then answers from the notes. That is slower and can miss detail.",
            retryable=False,
        )
    reasons = "; ".join(f"{k}: {v}" for k, v in d.refused.items()) or "the allowlist is empty"
    return ProviderError(f"no allowed model for this request. {reasons}", retryable=False)


def lean(m: ModelEntry, req: Request, tier: Tier, store: Store, found: context.Found | None) -> tuple[Request, dict]:
    """What this model reads: fewer earlier turns, and a card from earlier conversations if there is one."""
    left = 1_000_000
    if m.max_context:
        left = (m.max_context - ANSWER_TOKENS - estimate_tokens(req)) * 3
    ask, receipt = context.fit(store, found or context.Found(), req, tier, m, misled(m, store) is None, left)
    if (
        m.paid
        and ask.card
        and (input_bytes(ask) > PAID_BYTES or worst_cost(m, ask) > max(0.0, m.spend_limit - store.spent()))
    ):
        return context.fit(store, context.Found(), req, tier, m, False)
    return ask, receipt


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
    source: str = "",
    enforce_floor: bool = True,
    found: context.Found | None = None,
) -> AsyncIterator[str]:
    """Stream an answer. A non empty source keeps the answer in history under that label.

    What was found in earlier conversations is made into a card for each model that is tried, not once for all."""
    d = decide(req, allow, max_age, store, default_tier, cloud_first, enforce_floor)
    if not d.candidates:
        raise refusal(req, d)
    by_id = {m.id: m for m in allow}
    tries = d.candidates[: min(max_fallbacks, 2) + 1]
    for attempt, mid in enumerate(tries):
        entry, started, sent, usage = by_id[mid], time.time(), False, Usage()
        ask, receipt = lean(entry, req, d.tier, store, found)
        extra = json.dumps([req.history, req.think, req.notes, req.cite, *([req.check] if req.check else [])])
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

        if use_cache and not ask.card and (hit := store.cache_get(key)) is not None:
            log(1, cached=1)
            if source:
                store.save_answer(source, mid, req, d, hit)
            yield hit
            return
        held = None
        if entry.paid:
            held = store.reserve(mid, worst_cost(entry, ask), entry.spend_limit)
            if held is None:  # another process took it since the decision
                raise ProviderError("the monthly limit for paid models is reached", retryable=False)
        out: list[str] = []
        if not entry.local:
            told = " with " + ",".join(x["ref"] for x in receipt["used"]) if receipt.get("used") else ""
            store.audit(f"external_call {mid} {d.tier.value} {sha(req.prompt)}{told}")
        try:
            async for chunk in providers[entry.provider].stream(entry, ask):
                if isinstance(chunk, Usage):
                    usage = chunk
                    continue
                sent = True
                out.append(chunk)
                yield chunk
            if not sent:
                raise ProviderError("empty answer")
        except ProviderError as e:
            if held and not e.charged and not sent:
                store.settle(held, 0)
            elif held:
                e.retryable = False  # a second try could be billed as well
            usage.remaining = e.remaining if usage.remaining is None else usage.remaining
            store.record_use(mid, usage.remaining)
            log(0, str(e))
            if e.cooldown:
                store.set_cooldown(mid, e.cooldown)
            if sent:
                e.partial_model = mid
            # Never fall back after partial streaming.
            if sent or not e.retryable or attempt == len(tries) - 1:
                raise
            continue
        except BaseException:  # Ctrl C or a closed stream still belongs in the ledger
            store.record_use(mid)
            log(0, "interrupted")
            raise
        if held and usage.usd is not None:
            store.settle(held, usage.usd)
        elif held and usage.tokens_in and usage.tokens_out:
            store.settle(held, cost(entry, usage.tokens_in, usage.tokens_out))
        store.record_use(mid, usage.remaining)
        if use_cache and not ask.card:
            store.cache_put(key, "".join(out))
        log(1)
        if source:
            kept = req.model_copy(update={"untrusted": ask.untrusted})  # an answer made from file text stays marked
            store.save_answer(source, mid, kept, d, "".join(out), receipt)
        return
