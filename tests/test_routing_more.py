import time
from datetime import date, timedelta

import pytest

from airouter import config
from airouter.policy.engine import check
from airouter.providers.base import ProviderError
from airouter.router.router import decide, run
from airouter.store.db import Store
from airouter.types import ModelEntry, Request, Tier, Usage

TODAY = date.today().isoformat()


def m(id, provider="ollama", tiers=("private", "internal", "public"), **kw):
    kw = {"capabilities": ["chat"], "enabled": True, "reviewed": TODAY, "billing_confirmed": TODAY, **kw}
    return ModelEntry(id=id, provider=provider, tiers=list(tiers), **kw)


class Fake:
    def __init__(self, *chunks, err=None):
        self.chunks, self.err, self.calls = chunks, err, 0

    async def stream(self, entry, req):
        self.calls += 1
        for c in self.chunks:
            yield c
        if self.err:
            raise self.err


async def go(req, allow, prov, store, **kw):
    return "".join([c async for c in run(req, allow, prov, store, 30, **kw)])


def test_hard_rules_beat_the_config():
    everything = ("private", "internal", "public")
    assert "Ollama cloud" in check(m("ollama/big:120b-cloud"), Tier.private, 30)
    assert "Ollama cloud" in check(m("ollama/big:cloud"), Tier.public, 30)
    assert "private" in check(m("groq/x", "openai_compat", everything), Tier.private, 30)
    assert "internal" in check(m("gemini/x", "gemini", everything), Tier.internal, 30)
    paid = m("openrouter/a/b", "openai_compat", ("public",), base_url="https://openrouter.ai/api/v1")
    assert ":free" in check(paid, Tier.public, 30)
    assert "https" in check(m("x/y", "openai_compat", ("public",), base_url="http://x.example"), Tier.public, 30)
    assert "unknown" in check(m("x/y", "other"), Tier.public, 30)


def test_future_review_date_is_not_fresh():
    assert "stale" in check(m("a", reviewed=(date.today() + timedelta(days=9)).isoformat()), Tier.public, 30)


async def test_refusal_happens_before_any_provider_call():
    f = Fake("x")
    for allow, req in [
        ([m("ollama/a", enabled=False)], Request(prompt="q")),
        ([m("ollama/a")], Request(prompt="q", model="openai/gpt-paid")),
    ]:
        with pytest.raises(ProviderError):
            await go(req, allow, {"ollama": f}, Store())
    assert f.calls == 0


def test_shipped_config_is_safe():
    allow, _ = config.load_allowlist(config.PROJECT_CONFIG)
    assert all(e.daily_limit > 0 for e in allow if e.enabled and not e.local)
    assert all(e.tiers == [Tier.public] for e in allow if not e.local)
    assert config.load_policy(config.PROJECT_CONFIG)["default_tier"] == "private"


def test_config_in_current_directory_is_ignored(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "allowlist.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path / "home")
    assert config.find_config_dir() == config.PROJECT_CONFIG


@pytest.mark.parametrize("text", ["[approvals]\nshell = false", "hedging = true", "semantic_cache = true"])
def test_policy_cannot_be_loosened(tmp_path, text):
    (tmp_path / "policy.toml").write_text(text)
    with pytest.raises(ValueError):
        config.load_policy(tmp_path)


def test_mark_reviewed_changes_only_that_entry(tmp_path):
    p = tmp_path / "a.toml"
    text = '# note\n[[model]]\nid = "a"\nreviewed = "2020-01-01" # x\n\n[[model]]\nid = "b"\nreviewed = ""\n'
    p.write_text(text)
    config.mark_reviewed(p, {"a"}, date(2026, 1, 2))
    assert p.read_text() == text.replace("2020-01-01", "2026-01-02")


async def test_at_most_two_fallbacks():
    fakes = {"ollama": Fake(err=ProviderError("down"))}
    with pytest.raises(ProviderError):
        await go(Request(prompt="q"), [m(f"ollama/{i}") for i in range(5)], fakes, Store(), max_fallbacks=9)
    assert fakes["ollama"].calls == 3


async def test_ledger_has_tokens_cache_hits_failures_and_interrupts():
    store, allow = Store(), [m("ollama/a")]
    good = {"ollama": Fake("hi", Usage(tokens_in=3, tokens_out=1))}
    assert await go(Request(prompt="q"), allow, good, store) == "hi"
    assert await go(Request(prompt="q"), allow, good, store) == "hi"
    with pytest.raises(ProviderError):
        await go(Request(prompt="z"), allow, {"ollama": Fake(err=ProviderError("x"))}, store)
    gen = run(Request(prompt="y"), allow, {"ollama": Fake("a", "b")}, store, 30)
    await gen.__anext__()
    await gen.aclose()
    rows = store.db.execute("SELECT tokens_in,ok,cached,error FROM ledger ORDER BY id").fetchall()
    assert rows == [(3, 1, 0, None), (0, 1, 1, None), (0, 0, 0, "x"), (0, 0, 0, "interrupted")]


async def test_partial_and_empty_answers_are_not_cached():
    store, allow = Store(), [m("ollama/a")]
    for f in (Fake("part", err=ProviderError("cut")), Fake()):
        with pytest.raises(ProviderError):
            await go(Request(prompt="q"), allow, {"ollama": f}, store)
    assert store.db.execute("SELECT count(*) FROM cache").fetchone()[0] == 0


async def test_cache_depends_on_history():
    store, allow, f = Store(), [m("ollama/a")], Fake("x")
    await go(Request(prompt="q"), allow, {"ollama": f}, store)
    await go(Request(prompt="q", history=[{"role": "user", "content": "h"}]), allow, {"ollama": f}, store)
    assert f.calls == 2


async def test_cloud_calls_are_audited_without_the_prompt():
    store = Store()
    allow = [m("groq/x", "openai_compat", ("public",))]
    await go(Request(prompt="hello there", tier=Tier.public), allow, {"openai_compat": Fake("x")}, store)
    event = store.db.execute("SELECT event FROM audit").fetchone()[0]
    assert "external_call groq/x public" in event and "hello" not in event


def test_quota_and_latency_ranking():
    store = Store()
    pub = {"provider": "openai_compat", "tiers": ("public",), "quality": 1, "daily_limit": 10}
    allow = [m("groq/a", **pub), m("groq/b", **pub)]
    req = Request(prompt="q", tier=Tier.public)
    for _ in range(5):
        store.record_use("groq/a")
    assert decide(req, allow, 30, store).candidates == ["groq/b", "groq/a"]
    store.record_use("groq/b", remaining=0)
    d = decide(req, allow, 30, store)
    assert d.candidates == ["groq/a"] and d.refused["groq/b"] == "daily quota used"
    store.db.execute("UPDATE quota SET day='2020-01-01'")
    assert store.headroom("groq/b", 10) == 1
    store.log(model="ollama/slow", latency_ms=60000, ok=1)
    order = decide(Request(prompt="q"), [m("ollama/slow"), m("ollama/fast")], 30, store).candidates
    assert order == ["ollama/fast", "ollama/slow"]


def test_too_long_input_is_refused_not_truncated():
    d = decide(Request(prompt="x" * 30_000), [m("ollama/a", max_context=8192)], 30, Store())
    assert not d.candidates and "too long" in d.refused["ollama/a"]


def test_decision_is_under_5_ms(tmp_path):
    store, allow = Store(tmp_path / "x.db"), config.load_allowlist(config.PROJECT_CONFIG)[0]
    for i in range(2000):
        store.db.execute("INSERT INTO ledger(model,latency_ms,ok,cached) VALUES(?,1000,1,0)", (allow[i % 3].id,))
    req, took = Request(prompt="explain this " * 50), []
    for _ in range(50):
        t = time.perf_counter()
        decide(req, allow, 30, store)
        took.append(time.perf_counter() - t)
    assert sorted(took)[25] < 0.005


def test_database_is_private_to_the_user(tmp_path):
    Store(tmp_path / "d" / "x.db")
    assert (tmp_path / "d" / "x.db").stat().st_mode & 0o077 == 0


async def test_cloud_first_applies_to_public_only():
    checked = {"no_train_url": "https://x.example", "no_train_checked": TODAY}
    cloud = m("groq/x", "openai_compat", ("internal", "public"), daily_limit=10, **checked)
    allow, store = [m("ollama/a", quality=9), cloud], Store()

    def order(tier):
        return decide(Request(prompt="q", tier=tier), allow, 30, store, cloud_first=True).candidates

    assert order(Tier.public) == ["groq/x", "ollama/a"]
    assert order(Tier.internal) == ["ollama/a", "groq/x"]
    assert order(Tier.private) == order(None) == ["ollama/a"]
    # A failing cloud model, or a used up quota, hands over to the local model.
    prov = {"openai_compat": Fake(err=ProviderError("down")), "ollama": Fake("local")}
    assert await go(Request(prompt="q", tier=Tier.public), allow, prov, store, cloud_first=True) == "local"
    store.record_use("groq/x", remaining=0)
    assert order(Tier.public) == ["ollama/a"]
