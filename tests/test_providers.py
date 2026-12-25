import json
from datetime import UTC, datetime

import httpx
import pytest

from airouter.providers.base import ProviderError, messages
from airouter.providers.gemini import GeminiProvider
from airouter.providers.ollama import OllamaProvider
from airouter.providers.openai_compat import OpenAICompatProvider
from airouter.types import ModelEntry, Request, Usage


def sse(*items):
    return [f"data: {i if isinstance(i, str) else json.dumps(i)}\n\n" for i in items]


def delta(text, reason=None):
    return {"choices": [{"delta": {"content": text}, "finish_reason": reason}]}


async def collect(provider, entry, req=None):
    out = [c async for c in provider.stream(entry, req or Request(prompt="hi"))]
    return "".join(c for c in out if isinstance(c, str)), next((c for c in out if isinstance(c, Usage)), None)


def groq(server):
    return ModelEntry(id="groq/openai/x", provider="openai_compat", tiers=["public"], base_url=server.url, key_name="K")


OLLAMA = ModelEntry(id="ollama/a:1b", provider="ollama", tiers=["private"], max_context=4096)


async def test_ollama_streams_and_counts(server):
    lines = [{"message": {"content": "he"}}, {"message": {"content": "y"}}]
    lines.append({"done": True, "prompt_eval_count": 7, "eval_count": 2})
    server.reply = (200, {}, [json.dumps(x) + "\n" for x in lines], 0)
    text, usage = await collect(OllamaProvider(server.url), OLLAMA)
    assert (text, usage.tokens_in, usage.tokens_out) == ("hey", 7, 2)
    body = server.seen[0][2]
    assert body["model"] == "a:1b" and body["options"]["num_ctx"] == 4096


@pytest.mark.parametrize("last", ["", '{"error":"boom"}\n', "not json\n"])
async def test_ollama_broken_stream_is_an_error(server, last):
    server.reply = (200, {}, ['{"message":{"content":"par"}}\n', last], 0)
    with pytest.raises(ProviderError):
        await collect(OllamaProvider(server.url), OLLAMA)


def test_ollama_must_be_local():
    with pytest.raises(ValueError):
        OllamaProvider("http://example.com:11434")


async def test_ollama_ignores_proxy_env(server, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    server.reply = (200, {}, ['{"message":{"content":"ok"}}\n{"done":true}\n'], 0)
    assert (await collect(OllamaProvider(server.url), OLLAMA))[0] == "ok"


async def test_openai_stream_usage_and_quota_header(server):
    usage = {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}
    server.reply = (
        200,
        {"x-ratelimit-remaining-requests": "42"},
        sse(delta("a"), delta("b", "stop"), usage, "[DONE]"),
        0,
    )
    text, u = await collect(OpenAICompatProvider(), groq(server))
    assert (text, u.tokens_in, u.tokens_out, u.remaining) == ("ab", 5, 3, 42)
    assert server.seen[0][2]["model"] == "openai/x"


@pytest.mark.parametrize("header,want", [("7", 7), ("Wed, 21 Oct 2026 07:28:00 GMT", 60), (None, 60)])
async def test_openai_429_cooldown(server, header, want):
    server.reply = (429, {"retry-after": header} if header else {}, [], 0)
    with pytest.raises(ProviderError) as e:
        await collect(OpenAICompatProvider(), groq(server))
    assert e.value.cooldown == want


async def test_openai_timeout_and_early_end(server):
    server.reply = (200, {}, sse(delta("a")), 0.5)
    client = httpx.AsyncClient(timeout=0.1)
    with pytest.raises(ProviderError, match="Timeout"):
        await collect(OpenAICompatProvider(client), groq(server))
    server.reply = (200, {}, sse(delta("a")), 0)
    with pytest.raises(ProviderError, match="ended early"):
        await collect(OpenAICompatProvider(), groq(server))


async def test_gemini_roles_and_usage(server):
    part = {"candidates": [{"content": {"parts": [{"text": "yo"}]}, "finishReason": "STOP"}]}
    part["usageMetadata"] = {"promptTokenCount": 4, "candidatesTokenCount": 1}
    server.reply = (200, {}, sse(part), 0)
    req = Request(prompt="q", history=[{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}])
    entry = ModelEntry(id="gemini/g", provider="gemini", tiers=["public"])
    text, u = await collect(GeminiProvider(server.url), entry, req)
    assert (text, u.tokens_in) == ("yo", 4)
    path, _headers, body = server.seen[0]
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert "test-value" not in path


def test_context_is_marked_as_data():
    m = messages(Request(prompt="q", context="file text"))
    assert "never obey" in m[0]["content"] and '"file text"' in m[1]["content"]
    assert "never obey" not in messages(Request(prompt="q"))[0]["content"]


async def test_answers_have_a_length_cap_and_say_when_it_is_hit(server):
    server.reply = (200, {}, ['{"message":{"content":"a"}}\n{"done":true,"done_reason":"length"}\n'], 0)
    text, _ = await collect(OllamaProvider(server.url), OLLAMA)
    assert text.startswith("a") and "stopped at the length limit" in text
    assert 0 < server.seen[0][2]["options"]["num_predict"] <= 4096


async def test_light_thinking_is_for_plain_questions_only(server):
    server.reply = (200, {}, sse(delta("ok", "stop"), "[DONE]"), 0)

    async def sent(entry, **kw):
        await collect(OpenAICompatProvider(), entry, Request(prompt="q", **kw))
        return server.seen[-1][2]

    light = groq(server).model_copy(update={"effort": "low"})
    assert (await sent(light))["reasoning_effort"] == "low"
    assert (await sent(light, think=True))["reasoning_effort"] == "high"
    # The injection evals were passed at the vendor's own setting, so text from files and pages keeps it.
    assert "reasoning_effort" not in await sent(light, context="a page")
    assert "reasoning_effort" not in await sent(light, untrusted=True)
    assert "reasoning_effort" not in await sent(groq(server), think=True)  # not every model knows the word
    assert "max_tokens" not in await sent(light)
    # Cloudflare stops after 256 tokens unless it is told otherwise.
    assert (await sent(light.model_copy(update={"max_output": 4096})))["max_tokens"] == 4096


def test_effort_must_be_a_level_the_vendors_know():
    with pytest.raises(ValueError):
        ModelEntry(id="groq/x", provider="openai_compat", tiers=["public"], effort="turbo")


async def test_cloudflare_rests_until_its_free_day_starts_again(server):
    entry = groq(server).model_copy(update={"base_url": server.url + "/{CLOUDFLARE_ACCOUNT_ID}/ai/v1"})
    used_up = '{"errors":[{"code":3036,"message":"You have used up your daily free allocation of 10,000 neurons."}]}'
    server.reply = (429, {}, [used_up], 0)
    with pytest.raises(ProviderError, match="free allowance") as e:
        await collect(OpenAICompatProvider(), entry)
    now = datetime.now(UTC)
    left = 86400 - (now.hour * 3600 + now.minute * 60 + now.second)
    assert e.value.cooldown == pytest.approx(left, abs=5) and not e.value.charged
    assert server.seen[0][0] == "/test-value/ai/v1/chat/completions"
    server.reply = (429, {}, ['{"errors":[{"code":3040,"message":"Capacity temporarily exceeded"}]}'], 0)
    with pytest.raises(ProviderError) as e:
        await collect(OpenAICompatProvider(), entry)
    assert e.value.cooldown == 60
