"""Talk to the daemon. Anything wrong before the question is sent means: answer in this process instead."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable

from . import daemon, secrets
from .providers.base import ProviderError
from .types import Request


class Unavailable(Exception):
    pass


async def _open() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    path = daemon.socket_path()
    if not path.exists() or not (token := secrets.get_secret(daemon.TOKEN)):
        raise Unavailable("not running")
    try:
        r, w = await asyncio.wait_for(asyncio.open_unix_connection(str(path), limit=daemon.LINE), 5)
    except (OSError, TimeoutError) as e:
        raise Unavailable("not running") from e
    try:
        w.write(json.dumps({"token": token, "code": daemon.code_id()}).encode() + b"\n")
        await w.drain()
        reply = json.loads(await asyncio.wait_for(r.readline(), 10))  # launchd may still be starting it
    except (OSError, ValueError, TimeoutError) as e:
        w.close()
        raise Unavailable("no answer") from e
    if not reply.get("ok"):
        w.close()
        raise Unavailable(str(reply.get("error")))
    return r, w


async def call(op: str) -> dict:
    r, w = await _open()
    try:
        w.write(json.dumps({"op": op}).encode() + b"\n")
        await w.drain()
        return json.loads(await asyncio.wait_for(r.readline(), 10))
    except (OSError, ValueError, TimeoutError) as e:
        raise Unavailable("no answer") from e
    finally:
        w.close()


async def ask(req: Request, cache: bool, say: Callable[[str], None]) -> AsyncIterator[str]:
    r, w = await _open()
    try:
        w.write(json.dumps({"op": "ask", "req": req.model_dump(mode="json"), "cache": cache}).encode() + b"\n")
        await w.drain()
        while True:
            try:
                line = await r.readline()
                msg = json.loads(line)
            except (OSError, ValueError) as e:  # already sent, so asking again here could answer twice
                raise ProviderError("the daemon stopped in the middle, ask again") from e
            if "chunk" in msg:
                yield msg["chunk"]
            elif "say" in msg:
                say(msg["say"])
            elif msg.get("done"):
                return
            else:
                raise ProviderError(msg.get("error", "the daemon sent something unexpected"))
    finally:
        w.close()
