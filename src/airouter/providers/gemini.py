from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from ..secrets import get_secret
from ..types import GOOGLE, ModelEntry, Request, Usage
from .base import STOPPED, ProviderError, messages, number, parse, refused
from .openai_compat import PAID_WAIT


class GeminiProvider:
    """Gemini, free or paid. PUBLIC tier only: free tier data may be used by Google."""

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
            raise ProviderError(f"missing key {name}", charged=False)
        body: dict[str, object] = {
            "systemInstruction": {"parts": [{"text": messages(req)[0]["content"]}]},
            "contents": [
                {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages(req)[1:]
            ],
        }
        if entry.paid:  # this ceiling includes thinking
            level = "HIGH" if req.think else "MEDIUM"
            body["generationConfig"] = {
                "maxOutputTokens": entry.max_output,
                "thinkingConfig": {"thinkingLevel": level},
            }
        url = f"{GOOGLE if entry.paid else self.base_url}/models/{entry.name}:streamGenerateContent?alt=sse"
        try:
            async with self.client.stream(
                "POST",
                url,
                headers={"x-goog-api-key": key},
                json=body,
                timeout=PAID_WAIT if entry.paid else httpx.USE_CLIENT_DEFAULT,
            ) as r:
                if r.status_code == 429:
                    wait = number(r.headers.get("retry-after"))
                    raise ProviderError("rate limited", cooldown=60 if wait is None else wait, charged=False)
                if r.status_code != 200:
                    raise ProviderError(refused(r.status_code, entry.paid), charged=False)  # Google bills no error
                usage, finished = Usage(), False
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    d = parse(line[5:])
                    if u := d.get("usageMetadata"):
                        usage.tokens_in = u.get("promptTokenCount", 0)
                        usage.tokens_out = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)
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
            sent = not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            raise ProviderError(f"network: {e.__class__.__name__}", charged=sent) from e
