from __future__ import annotations

from datetime import date

from ..types import ModelEntry, Request, Tier


def is_fresh(entry: ModelEntry, max_age_days: int, today: date | None = None) -> bool:
    today = today or date.today()
    try:
        return 0 <= (today - date.fromisoformat(entry.reviewed)).days <= max_age_days
    except ValueError:
        return False  # missing or bad review date means stale


def hard_rule(entry: ModelEntry, tier: Tier) -> str | None:
    """Rules that no config edit can relax."""
    if entry.local:
        if entry.name.endswith(("-cloud", ":cloud")):
            return "Ollama cloud models do not run on this Mac"
        return None
    if entry.provider not in ("gemini", "openai_compat"):
        return f"unknown provider {entry.provider}"
    if tier == Tier.private:
        return "not allowed for private content"
    if entry.provider == "gemini" and tier != Tier.public:
        return f"not allowed for {tier.value} content"
    if entry.base_url and not entry.base_url.startswith("https://"):
        return "remote base_url must use https"
    if "openrouter.ai" in entry.base_url and not entry.id.endswith(":free"):
        return "OpenRouter models must end in :free"
    return None


def check(entry: ModelEntry, tier: Tier, max_age_days: int, today: date | None = None) -> str | None:
    """Return a refusal reason, or None if the model may be called. Runs before any network I/O."""
    if not entry.enabled:
        return "disabled until verified"
    if not is_fresh(entry, max_age_days, today):
        return "review date missing or stale"
    if tier not in entry.tiers:
        return f"not allowed for {tier.value} content"
    return hard_rule(entry, tier)


def resolve_tier(req: Request, default: Tier = Tier.private) -> Tier:
    return req.tier or default
