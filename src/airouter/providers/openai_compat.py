from __future__ import annotations

import re
from collections.abc import AsyncIterator

import httpx

from ..secrets import get_secret
from ..types import ModelEntry, Request, Usage
from .base import STOPPED, ProviderError, messages, number, parse


def _need(name: str) -> str:
    if not (value := get_secret(name)):
        raise ProviderError(f"missing key {name}", charged=False)
    return value


class OpenAICompatProvider:
    """Groq, Cloudflare, OpenRouter and anything else speaking the OpenAI chat format."""

    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5))

    async def stream(self, entry: ModelEntry, req: Request) -> AsyncIterator[str | Usage]:
        key = _need(entry.key_name)
        base = re.sub(r"\{(\w+)\}", lambda m: _need(m[1]), entry.base_url)
        body: dict[str, object] = {
            "model": entry.name,
            "messages": messages(req),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if entry.paid:
            body |= {"max_completion_tokens": entry.max_output, "store": False}
            body["reasoning_effort"] = "high" if req.think else "medium"
        try:
            async with self.client.stream(
                "POST", f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"}
            ) as r:
                left = number(r.headers.get("x-ratelimit-remaining-requests"))
                remaining = int(left) if left is not None else None
                if r.status_code == 429:
                    wait = number(r.headers.get("retry-after"))
                    why = "rate limited, or the account has no credits" if entry.paid else "rate limited"
                    raise ProviderError(why, cooldown=60 if wait is None else wait, remaining=remaining, charged=False)
                if r.status_code != 200:
                    raise ProviderError(f"http {r.status_code}", remaining=remaining, charged=False)
                usage, finished = Usage(remaining=remaining), False
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    d = parse(data)
                    if u := d.get("usage"):
                        usage.tokens_in = u.get("prompt_tokens", 0)
                        usage.tokens_out = u.get("completion_tokens", 0)
                    for c in d.get("choices", [])[:1]:
                        if text := (c.get("delta") or {}).get("content"):
                            yield text
                        finished = finished or bool(c.get("finish_reason"))
                        if c.get("finish_reason") == "length":
                            yield STOPPED
                if not finished:
                    raise ProviderError("stream ended early")
                yield usage
        except httpx.HTTPError as e:
            sent = not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            raise ProviderError(f"network: {e.__class__.__name__}", charged=sent) from e
