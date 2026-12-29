"""The way in. A question that code can answer is answered before the rest of Hearth is loaded."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable


def quick(prompt: str) -> str | None:
    from datetime import datetime

    from . import instant
    from .config import find_config_dir, load_toml

    if not (text := instant.answer(prompt, datetime.now())):
        return None
    try:
        return text if load_toml(find_config_dir() / "policy.toml").get("instant", True) else None
    except (OSError, ValueError):
        return None  # the usual way says what is wrong with the settings


def later(work: Callable[[], None]) -> None:
    """Do it in a process of its own, so that the terminal is free at once."""
    if os.fork():
        return
    try:
        os.setsid()
        nowhere = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(nowhere, fd)
        work()
    finally:
        os._exit(0)


def keep(prompt: str) -> None:
    """The same answer again, for history and `ask why`."""
    import uuid

    from .session import Session
    from .types import Request

    s = Session()
    s.instant(Request(prompt=prompt, chat=uuid.uuid4().hex), "ask")
    s.close()


def main() -> None:
    words = sys.argv[1:]
    words = words[1:] if words[:1] == ["ask"] else words
    if len(words) == 1 and words[0][:1] not in ("-", "") and sys.stdin.isatty() and (text := quick(words[0])):
        print(text, flush=True)
        later(lambda: keep(words[0]))
        return
    from . import cli

    cli.main()
