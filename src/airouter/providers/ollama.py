from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from urllib.parse import urlparse

import httpx

from ..talk import recent
from ..types import ModelEntry, Request, Usage
from .base import STOPPED, ProviderError, messages, parse

MAX_CHECK = 600  # tokens. A check took 300 at most, unless the model was caught in a loop
MAX_ANSWER = 4096  # tokens. Without a cap, a small model caught in a loop never stops.


class OllamaProvider:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", client: httpx.AsyncClient | None = None):
        if urlparse(base_url).hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Ollama must run on this Mac")
        # trust_env=False: a proxy variable must never carry private prompts off the machine.
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(300, connect=3), trust_env=False)

    async def stream(self, entry: ModelEntry, req: Request) -> AsyncIterator[str | Usage]:
        less = req.model_copy(update={"history": recent(req.history, req.prompt)})
        body: dict = {"model": entry.name, "messages": messages(less), "stream": True, "think": req.think}
        body["keep_alive"] = "10m"
        most = MAX_CHECK if req.check else MAX_ANSWER
        body["options"] = {"num_predict": most}
        if entry.max_context:
            used = sum(len(m["content"]) for m in body["messages"]) // 3
            body["options"] = {
                "num_ctx": entry.max_context,
                "num_predict": min(most, max(entry.max_context - used, 512)),
            }
        if req.check:
            body["options"]["temperature"] = 0  # the same answer gets the same verdict
        try:
            async with self.client.stream("POST", f"{self.base_url}/api/chat", json=body) as r:
                if r.status_code == 404:
                    raise ProviderError(f"model not installed, run: ollama pull {entry.name}")
                if r.status_code != 200:
                    raise ProviderError(f"ollama {r.status_code}")
                async for line in r.aiter_lines():
                    if not line:
                        continue
                    d = parse(line)
                    if text := d.get("message", {}).get("content"):
                        yield text
                    if d.get("done"):
                        if d.get("done_reason") == "length":
                            yield STOPPED
                        yield Usage(tokens_in=d.get("prompt_eval_count", 0), tokens_out=d.get("eval_count", 0))
                        return
                raise ProviderError("stream ended early")
        except httpx.ConnectError as e:
            raise ProviderError("Ollama is not running, open the Ollama app") from e
        except httpx.HTTPError as e:
            raise ProviderError(f"ollama: {e.__class__.__name__}") from e

    def load(self, entry: ModelEntry) -> None:
        """Put a model in memory without asking it anything, since that takes most of the wait for a first word.

        The window is the same as in a question. With another one Ollama would load the model again."""
        body: dict = {"model": entry.name, "messages": [], "stream": False, "keep_alive": "10m"}
        if entry.max_context:
            body["options"] = {"num_ctx": entry.max_context}
        with contextlib.suppress(httpx.HTTPError):  # the question itself will say what is wrong
            httpx.post(f"{self.base_url}/api/chat", json=body, timeout=httpx.Timeout(60, connect=3), trust_env=False)

    async def installed(self) -> set[str]:
        try:
            r = await self.client.get(f"{self.base_url}/api/tags", timeout=5)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise ProviderError("Ollama is not running, open the Ollama app") from e
        return {m["name"] for m in r.json().get("models", [])}

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        if model.endswith(("-cloud", ":cloud")):
            raise ProviderError("embedding model must be local", retryable=False)
        try:
            r = await self.client.post(f"{self.base_url}/api/embed", json={"model": model, "input": texts})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise ProviderError(f"embedding failed: {e.__class__.__name__}") from e
        return r.json()["embeddings"]
