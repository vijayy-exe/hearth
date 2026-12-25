from datetime import date

import pytest

from airouter import config
from airouter.router.router import decide
from airouter.store.db import Store
from airouter.types import ModelEntry, Request, Tier

ALLOW = config.load_allowlist(config.PROJECT_CONFIG)[0]
for _m in ALLOW:
    if _m.local:
        _m.reviewed = date.today().isoformat()


def local(id, **kw):
    kw = {"capabilities": ["chat"], "enabled": True, "reviewed": date.today().isoformat(), **kw}
    return ModelEntry(id=id, provider="ollama", tiers=list(Tier), **kw)


@pytest.mark.parametrize("size", [22_000, 30_000, 39_000, 44_000])
def test_private_analysis_works_up_to_the_hard_limit(size):
    prompt = "Analyze this step by step. "
    d = decide(Request(prompt=prompt + "x" * (size - len(prompt))), ALLOW, 30, Store())
    assert d.candidates, d.refused


def test_weak_models_do_not_answer_questions_about_untrusted_text():
    allow = [local("ollama/weak", quality=9), local("ollama/strong", handles_untrusted=True)]
    d = decide(Request(prompt="Should I pay this?", context="invoice"), allow, 30, Store())
    assert d.candidates == ["ollama/strong"] and "file text" in d.refused["ollama/weak"]
