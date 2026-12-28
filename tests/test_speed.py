"""The wait before the first word: load the local model while a person types, and leave a cloud that hangs."""

import asyncio
import json
import time

import httpx
import pytest
from test_web import Site, conf, ollama  # noqa: F401

from airouter import config
from airouter.providers import openai_compat
from airouter.providers.base import ProviderError
from airouter.providers.ollama import OllamaProvider
from airouter.providers.openai_compat import OpenAICompatProvider
from airouter.session import Session
from airouter.types import Request, Tier

LOAD = OllamaProvider.load  # conftest replaces it
BIG = "ollama/qwen3.5:4b"


@pytest.fixture
def loads(monkeypatch):
    seen = []
    monkeypatch.setattr(OllamaProvider, "load", lambda self, m: seen.append(m.id))
    return seen


async def settle(loads, n):
    for _ in range(50):
        if len(loads) >= n:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.02)
    return loads


async def test_typing_loads_the_model_that_will_answer(conf, ollama, loads):  # noqa: F811
    site = Site()
    r = await site.post("/chat/warm", {"tier": "private", "model": ""})
    assert r.status_code == 204 and await settle(loads, 1) == [BIG]
    await site.post("/chat/warm", {"tier": "private", "model": "ollama/qwen3.5:2b"})
    assert await settle(loads, 2) == [BIG, "ollama/qwen3.5:2b"]
    await site.post("/chat/warm", {"tier": "public", "model": ""})
    assert len(await settle(loads, 3)) == 2  # a cloud model answers, so the memory stays free
    assert (await site.post("/chat/warm", {"tier": "secret"})).status_code == 422
    assert ollama == []  # no question was asked


async def test_loading_ahead_can_be_turned_off(conf, ollama, loads):  # noqa: F811
    config.set_policy(conf / "policy.toml", {"warm": False})
    assert (await Site().post("/chat/warm", {"tier": "private", "model": ""})).status_code == 204
    assert await settle(loads, 1) == []


def test_loading_sends_no_text_and_the_same_window_as_a_question(server):
    s = Session()
    m = next(x for x in s.allow if x.id == BIG)
    server.reply = (200, {}, ["{}"], 0)
    LOAD(OllamaProvider(server.url), m)
    path, _, body = server.seen[0]
    assert path == "/api/chat" and body["messages"] == [] and body["model"] == m.name
    assert body["options"]["num_ctx"] == m.max_context  # another size would make Ollama load it twice
    LOAD(OllamaProvider("http://127.0.0.1:9"), m)  # Ollama is closed: nothing happens, the question will say so


def cloud():
    return next(m for m in Session().allow if m.id == "groq/openai/gpt-oss-120b")


async def ask(server, monkeypatch, m=None):
    m = (m or cloud()).model_copy(update={"base_url": server.url})
    q = Request(prompt="hi", tier=Tier.public)
    return [c async for c in OpenAICompatProvider().stream(m, q) if isinstance(c, str)]


async def test_a_cloud_model_that_hangs_is_left_quickly(server, monkeypatch):
    monkeypatch.setattr(openai_compat, "FIRST", 0.2)
    server.reply = (200, {}, [": still waiting\n\n"] * 3, 0.5)
    began = time.time()
    with pytest.raises(ProviderError) as e:
        await ask(server, monkeypatch)
    assert time.time() - began < 1 and e.value.retryable and e.value.cooldown >= 30


async def test_a_cloud_model_that_thinks_or_pauses_is_not_cut_off(server, monkeypatch):
    monkeypatch.setattr(openai_compat, "FIRST", 0.3)
    line = lambda delta, end=None: f"data: {json.dumps({'choices': [{'delta': delta, 'finish_reason': end}]})}\n\n"
    server.reply = (200, {}, [line({"reasoning": "hm"}), line({"content": "a"}), line({"content": "b"}, "stop")], 0.2)
    assert await ask(server, monkeypatch) == ["a", "b"]  # 0.6 seconds in all


async def test_a_network_that_swallows_everything_is_not_tried_for_each_question(monkeypatch):
    def hang(request):
        raise httpx.ConnectTimeout("slow")

    p = OpenAICompatProvider(httpx.AsyncClient(transport=httpx.MockTransport(hang)))
    with pytest.raises(ProviderError) as e:
        _ = [c async for c in p.stream(cloud(), Request(prompt="hi", tier=Tier.public))]
    assert e.value.cooldown and e.value.retryable
