"""Claude, through Anthropic's own SDK and the account holder's own API key."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

from ..types import ModelEntry, Request, Usage
from .base import STOPPED, ProviderError, messages, number
from .openai_compat import _need

BASE = "https://api.anthropic.com"


class AnthropicProvider:
    def __init__(self, base_url: str = BASE):
        self.base_url = base_url

    async def stream(self, entry: ModelEntry, req: Request) -> AsyncIterator[str | Usage]:
        key = _need(entry.key_name)
        import anthropic  # here, since loading it takes long enough to notice in every other command

        system, *turns = messages(req)
        # Key and address are given, so a login or address in the environment is never used. One try, since a second
        # one could be charged as well.
        client = anthropic.AsyncAnthropic(api_key=key, base_url=self.base_url, max_retries=0, timeout=300)
        try:
            async with (
                client,
                client.messages.stream(
                    model=entry.name,
                    max_tokens=entry.max_output,
                    system=system["content"],
                    messages=cast(Any, turns),  # roles are user and assistant only
                    output_config={"effort": "high" if req.think else "medium"},
                ) as s,
            ):
                async for text in s.text_stream:
                    if text:
                        yield text
                end = await s.get_final_message()
        except anthropic.APIStatusError as e:
            code = e.status_code
            why = {
                400: "http 400, check the account's credits and that it may use this model",
                401: "the API key was refused",
                403: "the API key may not use this model",
                404: "the account does not have this model",
                429: "rate limit reached",
            }.get(code, f"http {code}")
            wait = number(e.response.headers.get("retry-after"))
            # A status of 200 means the answer had begun and then broke.
            raise ProviderError(
                why, code == 429 or code >= 500, (wait or 60) if code == 429 else 0, charged=code < 400
            ) from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("network: could not reach Anthropic") from e
        except anthropic.AnthropicError as e:
            raise ProviderError("the answer broke off") from e
        except AssertionError as e:  # the SDK's word for a stream without an end
            raise ProviderError("stream ended early") from e
        if end.stop_reason is None:
            raise ProviderError("stream ended early")
        if end.stop_reason == "refusal":
            raise ProviderError("Claude declined to answer this", False)
        if end.stop_reason == "max_tokens":
            yield STOPPED
        u = end.usage
        read = (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)
        yield Usage(tokens_in=u.input_tokens + read, tokens_out=u.output_tokens)
