"""Read text that is too long for one request: note what matters in each piece, then answer from the notes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from .providers.base import ProviderError
from .types import Request, Tier

PIECE = 12_000
NOTES = 18_000
MAX_TOTAL = 400_000
PER_NOTE = 2_500


def split(text: str, size: int = PIECE) -> list[str]:
    """Cut at the last blank line, line end or space that fits. Joining the pieces gives the text back."""
    out = []
    while len(text) > size:
        cut = next((c + len(sep) for sep in ("\n\n", "\n", " ") if (c := text.rfind(sep, size // 2, size)) > 0), size)
        out.append(text[:cut])
        text = text[cut:]
    return [*out, text] if text else out


async def take_notes(
    req: Request, ask: Callable[[Request], Awaitable[str]], say: Callable[[str], None] = lambda _: None
) -> Request:
    """Return a request that fits, whose context is notes. Every reading step is private, so it stays local."""
    if not req.context:
        raise ProviderError("reading in pieces needs the long text in a file or a pipe, not in the question", False)
    if len(req.context) > MAX_TOTAL:
        raise ProviderError(f"even in pieces, {MAX_TOTAL:,} characters is the limit", False)
    text, first = req.context, 0
    for _ in range(6):
        pieces = split(text)
        first = first or len(pieces)
        notes = []
        for i, piece in enumerate(pieces, 1):
            say(f"reading part {i} of {len(pieces)}")
            prompt = (
                f"I will later be asked: {req.prompt[:1000]}\n"
                "Write short notes, under 150 words, of the facts in this part of the text that help answer it. "
                "Copy names, numbers and quotes exactly. If nothing helps, reply NOTHING."
            )
            got = (await ask(Request(prompt=prompt, context=piece, tier=Tier.private, task="summary"))).strip()
            if got and not got.upper().startswith("NOTHING"):
                notes.append(f"[part {i} of {len(pieces)}]\n{got[:PER_NOTE]}")
        text = "\n\n".join(notes) or "No part of the text helps with the question."
        if len(text) <= NOTES:
            break
    prompt = f"{req.prompt}\n\nThe text was too long to read at once. These are notes from its {first} parts."
    return req.model_copy(update={"prompt": prompt, "context": text, "long": False})
