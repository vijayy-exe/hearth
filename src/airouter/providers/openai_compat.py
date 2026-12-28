from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator

import httpx

from ..secrets import get_secret
from ..types import XAI, ModelEntry, Request, Usage
from .base import STOPPED, ProviderError, day_left, messages, number, parse, refused

FIRST = 10  # seconds a free model has to begin, thinking counts. After that the next model is asked
PAID_WAIT = httpx.Timeout(300, connect=5)  # a model can think for minutes, and a lost answer still costs money


def _need(name: str) -> str:
    if not (value := get_secret(name)):
        raise ProviderError(f"missing key {name}", charged=False)
    return value


class OpenAICompatProvider:
    """Groq, Cloudflare, OpenRouter and anything else speaking the OpenAI chat format."""

    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=3))

    async def stream(self, entry: ModelEntry, req: Request) -> AsyncIterator[str | Usage]:
        key = _need(entry.key_name)
        base = re.sub(r"\{(\w+)\}", lambda m: _need(m[1]), entry.base_url)
        body: dict[str, object] = {
            "model": entry.name,
            "messages": messages(req),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        xai = entry.base_url == XAI
        if entry.paid:
            body |= {"max_completion_tokens": entry.max_output, "reasoning_effort": "high" if req.think else "medium"}
            if not xai:
                body["store"] = False
            elif not entry.max_thinking:  # its ceiling leaves thinking out, so think only when that was set aside
                body["reasoning_effort"] = "none"
        else:
            if entry.max_output:
                body["max_tokens"] = entry.max_output
            # Text from files and pages keeps the vendor's own setting, the one that passed the injection evals.
            if entry.effort and not req.has_untrusted:
                body["reasoning_effort"] = "high" if req.think else entry.effort
        try:
            async with (
                asyncio.timeout(None if entry.paid else FIRST) as clock,
                self.client.stream(
                    "POST",
                    f"{base}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=PAID_WAIT if entry.paid else httpx.USE_CLIENT_DEFAULT,
                ) as r,
            ):
                left = number(r.headers.get("x-ratelimit-remaining-requests"))
                remaining = int(left) if left is not None else None
                if r.status_code == 429:
                    if b"daily free allocation" in await r.aread():  # Cloudflare, which sends no retry-after
                        raise ProviderError("today's free allowance is used up", cooldown=day_left(), charged=False)
                    wait = number(r.headers.get("retry-after"))
                    why = "rate limited, or the account has no credits" if entry.paid else "rate limited"
                    raise ProviderError(why, cooldown=60 if wait is None else wait, remaining=remaining, charged=False)
                if r.status_code != 200:
                    # xAI bills a question that it stops for breaking its rules, and does not say with which status
                    billed = xai and (r.status_code == 403 or r.status_code >= 500)
                    raise ProviderError(refused(r.status_code, entry.paid), remaining=remaining, charged=billed)
                usage, finished = Usage(remaining=remaining), False
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    clock.reschedule(None)
                    d = parse(data)
                    if u := d.get("usage"):
                        usage.tokens_in = u.get("prompt_tokens", 0)
                        usage.tokens_out = u.get("completion_tokens", 0)
                        if xai:  # thinking is billed, but reported apart
                            usage.tokens_out += (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
                            ticks = u.get("cost_in_usd_ticks")
                            usage.usd = ticks / 1e10 if type(ticks) is int and ticks > 0 else None
                    for c in d.get("choices", [])[:1]:
                        if text := (c.get("delta") or {}).get("content"):
                            yield text
                        finished = finished or bool(c.get("finish_reason"))
                        if c.get("finish_reason") == "length":
                            yield STOPPED
                if not finished:
                    raise ProviderError("stream ended early")
                yield usage
        except TimeoutError as e:
            raise ProviderError("took too long to begin", cooldown=60) from e
        except httpx.HTTPError as e:
            sent = not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            wait = 20 if isinstance(e, httpx.ConnectTimeout) else 0  # seconds lost, so not again for each question
            raise ProviderError(f"network: {e.__class__.__name__}", cooldown=wait, charged=sent) from e
