from __future__ import annotations

import math
from datetime import date
from urllib.parse import urlsplit

from ..providers.base import messages
from ..types import GOOGLE_KEY, OPENAI, XAI, ModelEntry, Request, Tier

NO_TRAIN_MAX_AGE = 90
PAID = {("anthropic", ""), ("openai_compat", OPENAI), ("openai_compat", XAI), ("gemini", "")}
CHARGING = ("openai.com", "anthropic.com", "x.ai", "grok.com")
PAID_BYTES = 100_000  # longer input can cost more for each token at some vendors


def fresh_date(value: str, max_age_days: int, today: date | None = None) -> bool:
    today = today or date.today()
    try:
        return 0 <= (today - date.fromisoformat(value)).days <= max_age_days
    except ValueError:
        return False  # missing or bad date means stale


def is_fresh(entry: ModelEntry, max_age_days: int, today: date | None = None) -> bool:
    return fresh_date(entry.reviewed, max_age_days, today)


def days_left(entry: ModelEntry, max_age_days: int, today: date | None = None) -> int | None:
    """Days a cloud entry stays usable, counting today as 0 on its last day. None if a date is missing."""
    try:
        checks = [entry.reviewed] if entry.paid else [entry.reviewed, entry.billing_confirmed]
        oldest = min(date.fromisoformat(x) for x in checks)
    except ValueError:
        return None
    return max_age_days - ((today or date.today()) - oldest).days


def hard_rule(entry: ModelEntry, tier: Tier, today: date | None = None) -> str | None:
    """Rules that no config edit can relax."""
    if entry.local:
        if entry.name.endswith(("-cloud", ":cloud")):
            return "Ollama cloud models do not run on this Mac"
        return None
    host = (urlsplit(entry.base_url).hostname or "").rstrip(".")
    charges = (
        entry.provider == "anthropic"
        or entry.key_name == GOOGLE_KEY
        or any(host == d or host.endswith("." + d) for d in CHARGING)
    )
    if charges and not entry.paid:
        return "this vendor charges for use, so its entry needs paid = true"
    if entry.paid and (entry.provider, entry.base_url) not in PAID:
        return "only Claude, OpenAI, Gemini and Grok, at their own addresses, can be paid models"
    if entry.paid and entry.provider == "gemini" and entry.key_name != GOOGLE_KEY:
        return f"paid Gemini needs its own key, {GOOGLE_KEY}"
    if entry.provider not in ("gemini", "openai_compat", "anthropic"):
        return f"unknown provider {entry.provider}"
    if tier == Tier.private:
        return "not allowed for private content"
    if entry.provider == "gemini" and tier != Tier.public:
        return f"not allowed for {tier.value} content"
    if tier == Tier.internal and not (
        entry.no_train_url.startswith("https://") and fresh_date(entry.no_train_checked, NO_TRAIN_MAX_AGE, today)
    ):
        return "internal needs a no train policy checked in the last 90 days"
    if entry.base_url and not entry.base_url.startswith("https://"):
        return "remote base_url must use https"
    if "openrouter.ai" in entry.base_url and not entry.id.endswith(":free"):
        return "OpenRouter models must end in :free"
    return None


def check(entry: ModelEntry, tier: Tier, max_age_days: int, today: date | None = None) -> str | None:
    """Return a refusal reason, or None if the model may be called. Runs before any network I/O."""
    if not entry.enabled:
        name = entry.aliases[0] if entry.aliases else entry.id
        return (
            f"off, it charges your account. Turn it on with: ask paid on {name}"
            if entry.paid
            else "disabled until verified"
        )
    if entry.paid and not is_fresh(entry, max_age_days, today):
        return "check its price again with: ask billing confirm"
    if not is_fresh(entry, max_age_days, today):
        return "review date missing or stale"
    if tier not in entry.tiers:
        return f"not allowed for {tier.value} content"
    if why := hard_rule(entry, tier, today):
        return why
    if entry.paid:
        if (
            not all(math.isfinite(x) and x > 0 for x in (entry.price_in, entry.price_out, entry.max_output))
            or entry.max_thinking < 0
        ):
            return "its price or longest answer is missing in allowlist.toml"
        return None if entry.spend_limit > 0 else "set a monthly limit first with: ask paid limit 5"
    if not entry.local and not fresh_date(entry.billing_confirmed, max_age_days, today):
        return "confirm billing is off with: ask billing confirm"
    return None


def resolve_tier(req: Request, default: Tier = Tier.private) -> Tier:
    return req.tier or default


def find_model(name: str, allow: list[ModelEntry]) -> str:
    """Full id for an id, a short name or the part after the slash. Anything else comes back as it was."""
    want = name.strip().lower()
    for same in (lambda m: m.id.lower(), lambda m: m.name.lower()):
        if hit := next((m.id for m in allow if same(m) == want), None):
            return hit
    return next((m.id for m in allow if want in m.aliases), name)


def cost(entry: ModelEntry, tokens_in: int, tokens_out: int) -> float:
    return (tokens_in * entry.price_in + tokens_out * entry.price_out) / 1e6


def input_bytes(req: Request) -> int:
    return sum(len(m["content"].encode()) + 20 for m in messages(req)) + 500


def worst_cost(entry: ModelEntry, req: Request) -> float:
    """The most this could be billed. A token is never shorter than a byte, and output has a ceiling."""
    return cost(entry, input_bytes(req), entry.max_output + entry.max_thinking)
