from datetime import date, timedelta

import pytest

from airouter.policy.engine import check
from airouter.providers.base import ProviderError
from airouter.router.router import decide, run
from airouter.store.db import Store
from airouter.types import ModelEntry, Request, Tier

TODAY = date.today().isoformat()


def m(
    id, provider="ollama", tiers=("private", "internal", "public"), caps=("chat", "code"), enabled=True, reviewed=TODAY
):
    return ModelEntry(
        id=id,
        provider=provider,
        tiers=list(tiers),
        capabilities=list(caps),
        enabled=enabled,
        reviewed=reviewed,
        billing_confirmed=TODAY,
    )


class Fake:
    def __init__(self, chunks=None, err=None, fail_after=None):
        self.chunks, self.err, self.fail_after, self.calls = chunks or ["hi"], err, fail_after, 0

    async def stream(self, entry, req):
        self.calls += 1
        for i, c in enumerate(self.chunks):
            if self.fail_after is not None and i == self.fail_after:
                raise self.err
            yield c
        if self.err and self.fail_after is None:
            raise self.err


def test_unverified_and_stale_models_refused():
    assert check(m("a", enabled=False), Tier.public, 30) == "disabled until verified"
    assert "stale" in check(m("a", reviewed=""), Tier.public, 30)
    old = (date.today() - timedelta(days=45)).isoformat()
    assert "stale" in check(m("a", reviewed=old), Tier.public, 30)


def test_private_never_routes_to_public_only_model():
    store = Store()
    allow = [m("gemini/x", "gemini", tiers=("public",))]
    d = decide(Request(prompt="my secret", tier=Tier.private), allow, 30, store)
    assert d.candidates == [] and "private" in d.refused["gemini/x"]


def test_default_tier_is_private_when_unsure():
    d = decide(Request(prompt="hello"), [m("g/x", "gemini", tiers=("public",))], 30, Store())
    assert d.tier == Tier.private and d.candidates == []


def test_local_ranked_first():
    allow = [m("groq/x", "openai_compat", tiers=("public",)), m("ollama/y")]
    d = decide(Request(prompt="hi", tier=Tier.public), allow, 30, Store())
    assert d.candidates[0] == "ollama/y"


@pytest.mark.asyncio
async def test_fallback_to_next_when_first_fails_before_output():
    allow = [m("ollama/a"), m("groq/b", "openai_compat", tiers=("public",))]
    prov = {"ollama": Fake(err=ProviderError("down"), fail_after=0), "openai_compat": Fake(["ok"])}
    out = [c async for c in run(Request(prompt="hi", tier=Tier.public), allow, prov, Store(), 30)]
    assert out == ["ok"]


@pytest.mark.asyncio
async def test_no_fallback_after_partial_stream():
    allow = [m("ollama/a"), m("groq/b", "openai_compat", tiers=("public",))]
    prov = {"ollama": Fake(["part", "more"], err=ProviderError("cut"), fail_after=1), "openai_compat": Fake(["ok"])}
    got = []
    with pytest.raises(ProviderError):
        async for c in run(Request(prompt="hi", tier=Tier.public), allow, prov, Store(), 30):
            got.append(c)
    assert got == ["part"] and prov["openai_compat"].calls == 0


@pytest.mark.asyncio
async def test_private_failure_does_not_leak_to_cloud():
    allow = [m("ollama/a"), m("groq/b", "openai_compat", tiers=("public",))]
    prov = {"ollama": Fake(err=ProviderError("down"), fail_after=0), "openai_compat": Fake(["leak"])}
    with pytest.raises(ProviderError):
        _ = [c async for c in run(Request(prompt="hi", tier=Tier.private), allow, prov, Store(), 30)]
    assert prov["openai_compat"].calls == 0


@pytest.mark.asyncio
async def test_exact_cache_and_audit_chain():
    store, f = Store(), Fake(["cached"])
    allow = [m("ollama/a")]
    for _ in range(2):
        _ = [c async for c in run(Request(prompt="q"), allow, {"ollama": f}, store, 30)]
    assert f.calls == 1
    store.audit("a")
    store.audit("b")
    assert store.verify_audit()
    store.db.execute("UPDATE audit SET event='tampered' WHERE id=1")
    assert not store.verify_audit()


@pytest.mark.asyncio
async def test_rate_limit_sets_cooldown():
    store = Store()
    allow = [m("groq/b", "openai_compat", tiers=("public",))]
    prov = {"openai_compat": Fake(err=ProviderError("429", cooldown=60), fail_after=0)}
    with pytest.raises(ProviderError):
        _ = [c async for c in run(Request(prompt="x", tier=Tier.public), allow, prov, store, 30)]
    assert store.in_cooldown("groq/b")
