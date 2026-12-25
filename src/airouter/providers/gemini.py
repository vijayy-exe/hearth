from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from ..secrets import get_secret
from ..types import ModelEntry, Request, Usage
from .base import STOPPED, ProviderError, messages, number, parse


class GeminiProvider:
    """Free Gemini API. PUBLIC tier only: free tier data may be used by Google."""

    def __init__(
        self,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        key_name: str = "GEMINI_API_KEY",
        client: httpx.AsyncClient | None = None,
    ):
        self.base_url, self.key_name = base_url.rstrip("/"), key_name
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5))

    async def stream(self, entry: ModelEntry, req: Request) -> AsyncIterator[str | Usage]:
        name = entry.key_name or self.key_name
        key = get_secret(name)
        if not key:
            raise ProviderError(f"missing key {name}")
        body = {
            "systemInstruction": {"parts": [{"text": messages(req)[0]["content"]}]},
            "contents": [
                {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages(req)[1:]
            ],
        }
        url = f"{self.base_url}/models/{entry.name}:streamGenerateContent?alt=sse"
        try:
            async with self.client.stream("POST", url, headers={"x-goog-api-key": key}, json=body) as r:
                if r.status_code == 429:
                    wait = number(r.headers.get("retry-after"))
                    raise ProviderError("rate limited", cooldown=60 if wait is None else wait)
                if r.status_code != 200:
                    raise ProviderError(f"http {r.status_code}")
                usage, finished = Usage(), False
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    d = parse(line[5:])
                    if u := d.get("usageMetadata"):
                        usage.tokens_in = u.get("promptTokenCount", 0)
                        usage.tokens_out = u.get("candidatesTokenCount", 0)
                    for c in d.get("candidates", []):
                        for p in c.get("content", {}).get("parts", []):
                            if p.get("text") and not p.get("thought"):
                                yield p["text"]
                        finished = finished or bool(c.get("finishReason"))
                        if c.get("finishReason") == "MAX_TOKENS":
                            yield STOPPED
                if not finished:
                    raise ProviderError("stream ended early")
                yield usage
        except httpx.HTTPError as e:
            raise ProviderError(f"network: {e.__class__.__name__}") from e
