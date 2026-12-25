"""Needs a running Ollama. Run with: uv run pytest -m live"""

import pytest

from airouter.config import PROJECT_CONFIG, load_allowlist
from airouter.providers.ollama import OllamaProvider
from airouter.router.router import run
from airouter.store.db import Store
from airouter.types import Request

pytestmark = pytest.mark.live


async def test_private_question_streams_from_ollama():
    allow, _ = load_allowlist(PROJECT_CONFIG)
    store = Store()
    req = Request(prompt="Count from 1 to 5, digits only.")
    out = [c async for c in run(req, allow, {"ollama": OllamaProvider()}, store, 10_000)]
    assert len(out) > 1 and "3" in "".join(out)
    model, tin, tout = store.db.execute("SELECT model,tokens_in,tokens_out FROM ledger WHERE ok=1").fetchone()
    assert model.startswith("ollama/") and tin > 0 and tout > 0
