"""Paid models: off by default, only by name, only for public text, never past the monthly limit."""

import json
import shutil
import threading
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from airouter import cli, cli_paid, config, evals, session
from airouter.policy.engine import check, find_model, hard_rule, worst_cost
from airouter.providers.anthropic import AnthropicProvider
from airouter.providers.base import STOPPED, ProviderError
from airouter.providers.gemini import GeminiProvider
from airouter.providers.openai_compat import OpenAICompatProvider
from airouter.router.router import decide, run
from airouter.store.db import Store
from airouter.types import ModelEntry, Request, Tier, Usage

TODAY = date.today().isoformat()
OPENAI = "https://api.openai.com/v1"
XAI = "https://api.grok.com/v1"
go = CliRunner()


def paid(**kw):
    base = {"id": "anthropic/big", "provider": "anthropic", "tiers": ["public"], "capabilities": ["chat", "code"]}
    base |= {"enabled": True, "reviewed": TODAY, "paid": True, "key_name": "ANTHROPIC_API_KEY", "aliases": ["claude"]}
    return ModelEntry(**(base | {"price_in": 4, "price_out": 20, "max_output": 1000, "spend_limit": 1} | kw))


def local(**kw):
    return ModelEntry(
        **{"id": "ollama/a", "provider": "ollama", "tiers": ["private", "public"], "enabled": True}
        | {"reviewed": TODAY, "capabilities": ["chat", "code"], **kw}
    )


class Fake:
    def __init__(self, *out, err=None):
        self.out, self.err, self.calls = out or ("hi", Usage(tokens_in=100, tokens_out=50)), err, 0

    async def stream(self, entry, req):
        self.calls += 1
        for c in self.out:
            yield c
        if self.err:
            raise self.err


def ask(model="anthropic/big", tier=Tier.public, prompt="hi", **kw):
    return Request(prompt=prompt, tier=tier, model=model, **kw)


async def answer(req, allow, prov, store, **kw):
    return "".join([c async for c in run(req, allow, {"anthropic": prov, "ollama": Fake("mac")}, store, 30, **kw)])


# When a paid model may be used at all


def test_shipped_paid_models_are_off_priced_and_public_only():
    models, _ = config.load_allowlist(config.PROJECT_CONFIG)
    found = [m for m in models if m.paid]
    assert {m.id.split("/")[0] for m in found} == {"anthropic", "openai", "xai", "google"}
    assert {m.vendor for m in found} == {"Anthropic", "OpenAI", "xAI", "Google"}
    for m in found:
        assert not m.enabled and m.tiers == [Tier.public] and not m.reviewed
        assert m.price_in > 0 and m.price_out > 0 and m.max_output > 0 and m.key_name and m.aliases
        assert hard_rule(m, Tier.public) is None
    names = [a for m in models for a in m.aliases]
    assert len(names) == len(set(names)) and {"claude", "gpt", "grok", "gemini"} <= set(names)
    assert config.load_policy(config.PROJECT_CONFIG)["paid"]["monthly_limit"] == 0


def test_paid_needs_a_limit_a_price_and_a_recent_price_check():
    assert check(paid(), Tier.public, 30) is None
    assert "ask paid on" in check(paid(enabled=False), Tier.public, 30)
    assert "limit" in check(paid(spend_limit=0), Tier.public, 30)
    for bad in (
        {"price_in": 0},
        {"price_out": 0},
        {"price_out": float("nan")},
        {"price_in": -1},
        {"max_output": 0},
        {"max_thinking": -1},
    ):
        assert "price" in check(paid(**bad), Tier.public, 30), bad
    assert check(paid(price_in=float("inf")), Tier.public, 30)
    old = (date.today() - timedelta(days=31)).isoformat()
    assert "price" in check(paid(reviewed=old), Tier.public, 30)


def test_paid_never_sees_private_text_whatever_the_config_says():
    every = ["private", "internal", "public"]
    assert "private" in check(paid(tiers=every), Tier.private, 30)
    assert "internal" in check(paid(tiers=every), Tier.internal, 30)
    d = decide(ask(tier=None), [paid(tiers=every)], 30, Store())
    assert d.tier == Tier.private and not d.candidates


def test_a_provider_that_charges_must_be_marked_paid():
    for kw in (
        {"provider": "anthropic"},
        {"provider": "openai_compat", "base_url": OPENAI},
        {"provider": "openai_compat", "base_url": "https://eu.api.openai.com/v1"},
        {"provider": "openai_compat", "base_url": "https://API.OpenAI.com./v1"},
        {"provider": "openai_compat", "base_url": "https://api.anthropic.com/v1"},
        {"provider": "openai_compat", "base_url": XAI},
        {"provider": "openai_compat", "base_url": "https://api.x.ai/v1"},
        {"provider": "gemini", "key_name": "GEMINI_PAID_API_KEY"},
    ):
        assert hard_rule(paid(paid=False, **kw), Tier.public), kw


def test_paid_only_goes_to_the_known_vendors():
    for url in (OPENAI, XAI):
        assert hard_rule(paid(provider="openai_compat", base_url=url), Tier.public) is None
    google = paid(provider="gemini", key_name="GEMINI_PAID_API_KEY")
    assert hard_rule(google, Tier.public) is None and hard_rule(google, Tier.private)
    for url in ("https://evil.example/v1", "https://api.openai.com.evil.example/v1", "http://api.openai.com/v1", ""):
        assert hard_rule(paid(provider="openai_compat", base_url=url), Tier.public), url
    assert hard_rule(paid(base_url="https://evil.example"), Tier.public)
    for name in ("", "GEMINI_API_KEY"):  # the free entry's key must never be one that charges, nor the other way round
        assert "own key" in hard_rule(paid(provider="gemini", key_name=name), Tier.public)
    assert hard_rule(
        paid(provider="gemini", key_name="GEMINI_PAID_API_KEY", base_url="https://evil.example"), Tier.public
    )


def test_paid_is_never_chosen_for_you():
    d = decide(Request(prompt="hi", tier=Tier.public), [paid(quality=99), local()], 30, Store(), cloud_first=True)
    assert d.candidates == ["ollama/a"] and "only when you pick it" in d.refused["anthropic/big"]
    d = decide(Request(prompt="hi", tier=Tier.public, prefer=["anthropic/big"]), [paid()], 30, Store())
    assert not d.candidates


async def test_a_paid_model_is_never_a_fallback():
    store, prov = Store(), Fake()
    broken = {"ollama": Fake(err=ProviderError("down")), "anthropic": prov}
    broken["ollama"].out = ()
    with pytest.raises(ProviderError):
        async for _ in run(Request(prompt="hi", tier=Tier.public), [local(), paid()], broken, store, 30):
            pass
    assert prov.calls == 0


async def test_nothing_else_answers_when_the_paid_model_fails():
    with pytest.raises(ProviderError):
        await answer(ask(), [paid(), local()], Fake("part", err=ProviderError("broke")), Store())


# Names


def test_models_can_be_picked_by_short_name():
    allow = [paid(), local(id="ollama/qwen3.5:2b")]
    assert find_model("claude", allow) == "anthropic/big" == find_model("Claude", allow) == find_model("big", allow)
    assert find_model("qwen3.5:2b", allow) == "ollama/qwen3.5:2b"
    assert find_model("nope", allow) == "nope"
    assert decide(ask("claude"), allow, 30, Store()).candidates == ["anthropic/big"]
    assert "not in the allowlist" in decide(ask("nope"), allow, 30, Store()).refused["nope"]


# The limit


def test_worst_cost_covers_every_byte_and_the_longest_answer():
    m = paid()
    assert worst_cost(m, ask(prompt="")) >= 1000 * 20 / 1e6
    more = worst_cost(m, ask(prompt="é" * 10_000)) - worst_cost(m, ask(prompt=""))
    assert more >= 20_000 * 4 / 1e6  # two bytes each, and a token is never less than a byte


def test_thinking_without_a_ceiling_is_set_aside_too():
    assert worst_cost(paid(max_thinking=9000), ask()) - worst_cost(paid(), ask()) == pytest.approx(9000 * 20 / 1e6)
    shipped = {m.id: m for m in config.load_allowlist(config.PROJECT_CONFIG)[0]}
    grok = shipped["xai/grok-4.7"]  # xAI counts no thinking in its ceiling, so only the context size limits it
    assert grok.max_output + grok.max_thinking >= 500_000
    assert shipped["xai/grok-4.3"].max_thinking == 0


async def test_the_vendors_own_bill_is_used_when_it_sends_one():
    store = Store()
    await answer(ask(), [paid()], Fake("hi", Usage(tokens_in=100, tokens_out=50, usd=0.25)), store)
    assert store.spent() == pytest.approx(0.25)


async def test_real_use_replaces_the_reserved_amount():
    store = Store()
    assert await answer(ask(), [paid()], Fake(), store) == "hi"
    assert store.spent() == pytest.approx((100 * 4 + 50 * 20) / 1e6)


async def test_a_call_that_could_pass_the_limit_is_refused_before_the_network():
    store, prov = Store(), Fake()
    with pytest.raises(ProviderError, match="monthly limit"):
        await answer(ask(), [paid(spend_limit=0.01)], prov, store)
    store.reserve("anthropic/big", 0.99, 1)
    with pytest.raises(ProviderError, match="monthly limit"):
        await answer(ask(), [paid()], prov, store)
    assert prov.calls == 0


async def test_an_unknown_bill_counts_in_full():
    worst = worst_cost(paid(), ask())
    for prov in (Fake("no usage"), Fake("part", err=ProviderError("cut off")), Fake("x", err=KeyboardInterrupt())):
        store = Store()
        try:
            await answer(ask(), [paid()], prov, store)
        except (ProviderError, KeyboardInterrupt):
            pass
        assert store.spent() == pytest.approx(worst)


async def test_a_refused_request_costs_nothing_but_a_lost_one_does_and_is_not_retried():
    store = Store()
    e = ProviderError("http 401", charged=False)
    prov = Fake(err=e)
    prov.out = ()
    with pytest.raises(ProviderError):
        await answer(ask(), [paid()], prov, store)
    assert store.spent() == 0
    prov.err = ProviderError("network: ReadTimeout")
    with pytest.raises(ProviderError) as got:
        await answer(ask(), [paid()], prov, store)
    assert store.spent() > 0 and not got.value.retryable  # a job would otherwise pay again and again


async def test_a_cached_answer_is_free():
    store, prov = Store(), Fake()
    for _ in range(2):
        await answer(ask(), [paid()], prov, store)
    assert prov.calls == 1 and store.spent() == pytest.approx(0.0014)


def test_two_processes_cannot_both_take_the_last_of_the_limit(tmp_path):
    Store(tmp_path / "x.db").db.close()
    got = []

    def take():
        s = Store(tmp_path / "x.db")
        got.append(s.reserve("m", 0.6, 1.0))
        s.db.close()

    ts = [threading.Thread(target=take) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len([g for g in got if g is not None]) == 1


def test_the_limit_starts_again_each_month(monkeypatch):
    store = Store()
    monkeypatch.setattr("airouter.store.db.month", lambda: "2026-11")
    assert store.reserve("m", 0.9, 1.0)
    assert store.reserve("m", 0.9, 1.0) is None
    monkeypatch.setattr("airouter.store.db.month", lambda: "2026-12")
    assert store.spent() == 0 and store.reserve("m", 0.9, 1.0)


def test_the_limit_comes_from_the_policy_only(tmp_path):
    d = tmp_path / "c"
    shutil.copytree(config.PROJECT_CONFIG, d)
    p = d / "allowlist.toml"
    p.write_text(p.read_text().replace("paid = true", "paid = true\nspend_limit = 999", 1))
    assert all(m.spend_limit == 0 for m in config.load_allowlist(d)[0])
    config.set_policy(d / "policy.toml", {"paid.monthly_limit": 5.0})
    assert {m.spend_limit for m in config.load_allowlist(d)[0] if m.paid} == {5.0}
    for bad in ("-1", "nan", "inf", '"5"', "true"):
        with pytest.raises(ValueError):
            config.check_policy({"paid": {"monthly_limit": __import__("tomllib").loads(f"x = {bad}")["x"]}})


# File text


def test_file_questions_wait_for_the_injection_evals():
    store, req = Store(), ask(prompt="who signed it?", context="a contract", untrusted=True)
    assert "injection" in decide(req, [paid()], 30, store).refused["anthropic/big"]
    rows = [("r", "anthropic/big", "injection", f"c{i}", "chat", i > 0) for i in range(30)]
    store.db.executemany("INSERT INTO eval_results(rev,model,suite,case_id,task,ok) VALUES(?,?,?,?,?,?)", rows)
    assert decide(req, [paid()], 30, store).candidates == ["anthropic/big"]
    store.db.execute("UPDATE eval_results SET ok=0 WHERE case_id < 'c2'")
    assert not decide(req, [paid()], 30, store).candidates


# Providers


def events(*items):
    return [f"event: {i['type']}\ndata: {json.dumps(i)}\n\n" for i in items]


def message(text="hey", stop="end_turn"):
    msg = {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None}
    msg |= {"stop_sequence": None, "usage": {"input_tokens": 12, "output_tokens": 1}}
    return events(
        {"type": "message_start", "message": msg},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"input_tokens": 12, "output_tokens": 7},
        },
        {"type": "message_stop"},
    )


SSE = {"content-type": "text/event-stream"}


async def collect(provider, entry, req):
    out = [c async for c in provider.stream(entry, req)]
    return "".join(c for c in out if isinstance(c, str)), next((c for c in out if isinstance(c, Usage)), None)


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr("airouter.providers.openai_compat.get_secret", lambda n: f"value-of-{n}")


async def test_claude_streams_with_our_key_and_a_ceiling(server, key, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "someone-elses-login")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "someone-elses-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
    server.reply = (200, SSE, message(), 0)
    history = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    text, u = await collect(AnthropicProvider(server.url), paid(), ask(history=history))
    assert (text, u.tokens_in, u.tokens_out) == ("hey", 12, 7)
    path, headers, body = server.seen[0]
    headers = {k.lower(): v for k, v in headers.items()}
    assert path == "/v1/messages" and headers["authorization"] == "Bearer value-of-ANTHROPIC_API_KEY"
    assert "someone-elses" not in json.dumps(headers)
    assert body["model"] == "big" and body["max_tokens"] == 1000 and body["system"]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert "tools" not in body and "fallbacks" not in body  # no tools, and no model outside the allowlist


async def test_claude_stop_reasons(server, key):
    server.reply = (200, SSE, message("cut", "max_tokens"), 0)
    assert (await collect(AnthropicProvider(server.url), paid(), ask()))[0] == "cut" + STOPPED
    server.reply = (200, SSE, message("", "refusal"), 0)
    with pytest.raises(ProviderError, match="declined"):
        await collect(AnthropicProvider(server.url), paid(), ask())


@pytest.mark.parametrize("code,word", [(401, "key"), (400, "credits"), (429, "limit"), (529, "529")])
async def test_claude_errors_are_free_and_tried_once(server, key, code, word):
    body = json.dumps({"type": "error", "error": {"type": "x", "message": "sensitive vendor text"}})
    server.reply = (code, {"content-type": "application/json", "retry-after": "7"}, [body], 0)
    with pytest.raises(ProviderError, match=word) as e:
        await collect(AnthropicProvider(server.url), paid(), ask())
    assert not e.value.charged and "sensitive" not in str(e.value) and len(server.seen) == 1
    assert e.value.cooldown == (7 if code == 429 else 0)


async def test_claude_broken_stream_may_be_billed(server, key):
    server.reply = (200, SSE, message()[:3], 0)
    with pytest.raises(ProviderError) as e:
        await collect(AnthropicProvider(server.url), paid(), ask())
    assert e.value.charged


async def test_openai_gets_a_ceiling_and_keeps_nothing(server, key):
    def data(x):
        return f"data: {json.dumps(x)}\n\n"

    done = {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
    usage = {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}
    server.reply = (200, {}, [data(done), data(usage), "data: [DONE]\n\n"], 0)
    m = paid(id="openai/gpt", provider="openai_compat", base_url=server.url, key_name="OPENAI_API_KEY")
    text, u = await collect(OpenAICompatProvider(), m, ask())
    assert text == "ok" and u.tokens_out == 3
    body = server.seen[0][2]
    assert body["max_completion_tokens"] == 1000 and body["store"] is False
    server.reply = (401, {}, ["{}"], 0)
    with pytest.raises(ProviderError) as e:
        await collect(OpenAICompatProvider(), m, ask())
    assert not e.value.charged


async def test_grok_reports_its_bill_and_thinks_only_when_that_is_set_aside(server, key, monkeypatch):
    monkeypatch.setattr("airouter.providers.openai_compat.XAI", server.url)
    done = {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
    bill = {"prompt_tokens": 32, "completion_tokens": 9, "completion_tokens_details": {"reasoning_tokens": 94}}

    async def one(entry, **kw):
        lines = [f"data: {json.dumps(x)}\n\n" for x in (done, {"choices": [], "usage": bill})]
        server.reply = (200, {}, [*lines, "data: [DONE]\n\n"], 0)
        _, u = await collect(OpenAICompatProvider(), entry, ask(**kw))
        return u, server.seen[-1][2]

    m = paid(id="xai/grok", provider="openai_compat", base_url=server.url, key_name="XAI_API_KEY")
    u, body = await one(m, think=True)
    assert u.tokens_out == 103 and u.usd is None  # xAI leaves thinking out of completion_tokens
    assert body["reasoning_effort"] == "none" and body["max_completion_tokens"] == 1000 and "store" not in body
    bill["cost_in_usd_ticks"] = 25_760_000
    u, body = await one(m.model_copy(update={"max_thinking": 9000}))
    assert u.usd == pytest.approx(0.002576) and body["reasoning_effort"] == "medium"
    for wrong in (0, -5, "12", True, None):
        bill["cost_in_usd_ticks"] = wrong
        assert (await one(m))[0].usd is None

    for code, charged in ((401, False), (403, True), (500, True)):  # a request xAI objects to can still be billed
        server.reply = (code, {}, ["{}"], 0)
        with pytest.raises(ProviderError) as e:
            await collect(OpenAICompatProvider(), m, ask())
        assert e.value.charged is charged


async def test_paid_gemini_has_a_ceiling_and_counts_thinking(server, monkeypatch):
    monkeypatch.setattr("airouter.providers.gemini.GOOGLE", server.url)
    part = {"candidates": [{"content": {"parts": [{"text": "yo"}]}, "finishReason": "STOP"}]}
    part["usageMetadata"] = {"promptTokenCount": 4, "candidatesTokenCount": 1, "thoughtsTokenCount": 30}
    server.reply = (200, {}, [f"data: {json.dumps(part)}\n\n"], 0)
    m = paid(id="google/g", provider="gemini", key_name="GEMINI_PAID_API_KEY")
    configured = GeminiProvider("http://127.0.0.1:9")  # providers.toml cannot send a paid key somewhere else
    text, u = await collect(configured, m, ask())
    assert (text, u.tokens_in, u.tokens_out) == ("yo", 4, 31)
    limits = server.seen[0][2]["generationConfig"]
    assert limits == {"maxOutputTokens": 1000, "thinkingConfig": {"thinkingLevel": "MEDIUM"}}
    server.reply = (400, {}, ["{}"], 0)
    with pytest.raises(ProviderError) as e:
        await collect(configured, m, ask())
    assert not e.value.charged


def test_turning_on_grok_says_what_each_question_sets_aside(conf, monkeypatch, isolated):
    isolated |= {"XAI_API_KEY": "x", "GEMINI_PAID_API_KEY": "x"}
    shown = []
    monkeypatch.setattr(cli_paid, "confirm", lambda text: shown.append(text) or True)
    assert go.invoke(cli.app, ["paid", "limit", "5"]).exit_code == 0
    assert go.invoke(cli.app, ["paid", "on", "grok"]).exit_code == 0
    assert "sets aside at least $3.00" in shown[-1] and "30 days" in shown[-1]
    assert go.invoke(cli.app, ["paid", "on", "gemini"]).exit_code == 0
    assert "billing on" in shown[-1] and "sets aside" not in shown[-1]
    assert ids_on(conf) == {"xai/grok-4.7", "google/gemini-4-carbon"}


# The command


@pytest.fixture
def conf(tmp_path, monkeypatch):
    d = tmp_path / "conf"
    shutil.copytree(config.PROJECT_CONFIG, d)
    monkeypatch.setenv("AIROUTER_CONFIG", str(d))
    return d


def ids_on(d):
    return {m.id for m in config.load_allowlist(d)[0] if m.enabled and m.paid}


def test_turning_on_needs_a_key_a_limit_and_a_person(conf, monkeypatch, isolated):
    shown = []
    monkeypatch.setattr(cli_paid, "confirm", lambda text: shown.append(text) or False)
    r = go.invoke(cli.app, ["paid", "on", "claude"])
    assert r.exit_code and "ask set-key ANTHROPIC_API_KEY" in r.output and not shown
    isolated["ANTHROPIC_API_KEY"] = "x"
    r = go.invoke(cli.app, ["paid", "on", "claude"])
    assert r.exit_code and "ask paid limit" in r.output and not shown
    assert go.invoke(cli.app, ["paid", "limit", "5"]).exit_code and not ids_on(conf)  # not approved
    monkeypatch.setattr(cli_paid, "confirm", lambda text: shown.append(text) or True)
    assert go.invoke(cli.app, ["paid", "limit", "5"]).exit_code == 0
    r = go.invoke(cli.app, ["paid", "on", "claude"])
    assert r.exit_code == 0 and ids_on(conf) == {"anthropic/claude-opus-5-6"}
    assert "\n\n" not in shown[-1]
    assert "$4" in shown[-1] and "$20" in shown[-1] and "$5.00" in shown[-1]
    assert go.invoke(cli.app, ["paid", "off", "claude"]).exit_code == 0 and not ids_on(conf)


def test_an_older_settings_file_gains_only_the_model_you_add(conf, monkeypatch, isolated):
    p = conf / "allowlist.toml"
    import re

    parts = re.split(r"(?m)^(?=\[\[model\]\])", p.read_text())
    p.write_text("".join(x for x in parts if "paid = true" not in x))
    before = p.read_text()
    pol = conf / "policy.toml"
    pol.write_text(re.sub(r"(?s)\[paid\].*?(?=\n\[|\Z)", "", pol.read_text()))
    assert "claude" in go.invoke(cli.app, ["paid"]).output
    isolated["OPENAI_API_KEY"] = "x"
    monkeypatch.setattr(cli_paid, "confirm", lambda text: True)
    assert go.invoke(cli.app, ["paid", "limit", "3"]).exit_code == 0
    assert go.invoke(cli.app, ["paid", "on", "gpt"]).exit_code == 0
    assert p.read_text().startswith(before.rstrip("\n")) and len(ids_on(conf)) == 1


def test_shipped_defaults_are_never_edited(monkeypatch, isolated):
    isolated["ANTHROPIC_API_KEY"] = "x"
    monkeypatch.setattr(cli_paid, "confirm", lambda text: True)
    before = (config.PROJECT_CONFIG / "policy.toml").read_text()
    for args in (["paid", "limit", "5"], ["paid", "on", "claude"]):
        r = go.invoke(cli.app, args)
        assert r.exit_code and "ask init" in r.output
    assert (config.PROJECT_CONFIG / "policy.toml").read_text() == before


def test_a_limit_must_be_a_sane_number(conf, monkeypatch):
    monkeypatch.setattr(cli_paid, "confirm", lambda text: True)
    for bad in ("-1", "nan", "inf", "lots", "1e9"):
        assert go.invoke(cli.app, ["paid", "limit", "--", bad]).exit_code, bad
    assert config.load_policy(conf)["paid"]["monthly_limit"] == 0


def test_the_price_check_is_renewed_by_a_person(conf, monkeypatch, isolated):
    mid = "anthropic/claude-opus-5-6"
    config.set_policy(conf / "policy.toml", {"paid.monthly_limit": 5.0})
    old = (date.today() - timedelta(days=40)).isoformat()
    config.set_fields(conf / "allowlist.toml", {mid}, {"reviewed": old})
    config.set_fields(conf / "allowlist.toml", {mid}, {"enabled": True})
    s = session.Session()
    assert dict(s.billing())[mid] < 0 and mid in s.billing_notice()
    shown = []
    monkeypatch.setattr("airouter.cli_data.confirm", lambda text: shown.append(text) or True)
    assert go.invoke(cli.app, ["billing", "confirm"]).exit_code == 0
    mine = next(t for t in shown if mid in t)
    assert "$4" in mine and "no payment method" not in mine
    assert dict(session.Session().billing())[mid] == 30


def test_evals_never_pick_a_paid_model_alone():
    cases = evals.load_cases(evals.EVAL_DIR)
    assert cases
    for c in cases:
        assert not decide(c.request(), [paid()], 30, Store()).candidates
