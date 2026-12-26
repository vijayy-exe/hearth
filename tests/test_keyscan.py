"""No key or password goes to a cloud model. The made up ones are put together here, so none is in this file."""

import subprocess
import time
import tomllib
from pathlib import Path

import pytest
from test_policy_router import Fake, m

from airouter.policy.keyscan import found
from airouter.providers.base import ProviderError
from airouter.router.router import decide, run
from airouter.store.db import Store
from airouter.tools import approvals, delegate
from airouter.types import Request, Tier

MIX = "a1B2c3D4e5F6g7H8i9J0" * 6
PW = "Tr0ub4dor" + "&3"
SECRETS = {
    "anthropic": "sk-" + "ant-api03-" + MIX,
    "openai": "sk-" + "proj-" + MIX,
    "old openai": "sk-" + MIX[:48],
    "groq": "gsk" + "_" + MIX[:52],
    "xai": "xai" + "-" + MIX[:80],
    "google": "AI" + "za" + MIX[:35],
    "github": "ghp" + "_" + MIX[:36],
    "github fine": "github" + "_pat_" + MIX[:82],
    "gitlab": "glpat" + "-" + MIX[:20],
    "aws": "AK" + "IA" + "Q3EGTR5WYZ7PLM2K",
    "slack": "xoxb" + "-123456789012-" + MIX[:24],
    "slack address": "https://hooks.slack" + ".com/services/T0AB/B0CD/" + MIX[:24],
    "stripe": "sk" + "_live_" + MIX[:24],
    "aws session": "AS" + "IA" + "Q3EGTR5WYZ7PLM2K",
    "openrouter": "sk-" + "or-v1-" + MIX[:60],
    "hugging face": "hf" + "_" + MIX[:34],
    "pypi": "pypi" + "-" + MIX[:80],
    "sendgrid": "SG" + "." + MIX[:22] + "." + MIX[:43],
    "telegram": "123456789" + ":AA" + MIX[:33],
    "basic": "Basic " + MIX[:28] + "==",
    "npm": "npm" + "_" + MIX[:36],
    "jwt": "ey" + "J" + MIX[:30] + ".ey" + "J" + MIX[:60] + "." + MIX[:43],
    "private key": "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIE",
    "url": f"postgres://app:{PW}@db.example.com/shop",
    "header": "Authorization: " + "Bearer " + MIX[:40],
    "env": "DB_PASSWORD" + f"={PW}",
    "json": '{"client_secret"' + f': "{MIX[:32]}"}}',
    "code": "api_key" + f" = '{MIX[:32]}'",
    "words": "my wifi password" + f" is {PW}, why does it fail?",
    "dollar": "password=" + "Pa$$" + "w0rd",
    "weak": "password: " + "Passw" + "0rd1",
    "pin": "passcode: " + "48201937",
}
HARMLESS = [
    "How do I choose a good password? Is a passphrase better?",
    "password: string; token: string; secret: required",
    "password = input('Password: ')",
    "token = get_token2(user)",
    "token = self.session.token2",
    "max_tokens=4096, token_count: 1500",
    "api_key = os.environ['OPENAI_API_KEY']",
    "OPENAI_API_KEY=your-key-goes-here-123456",
    "export GROQ_API_KEY=<paste 32 characters>",
    "postgres://user:password@localhost/db",
    "password=$DB_PASSWORD_2",
    "password: ${{ secrets.DB_PASSWORD }}",
    "AKIA" + "IOSFODNN7EXAMPLE",
    "sk-" + "x" * 48,
    "The secret is 2nd-best practices",
    "commit 4215c5d3823922aa57d237c1be16935d3eefe190 fixes the task-management-system-for-larger-teams",
    "see https://example.com/a:b@c and mail priya@example.com",
]
CLOUD = {
    "groq": m("groq/b", "openai_compat", tiers=("public",)),
    "gemini": m("gemini/x", "gemini", tiers=("public",)),
}


@pytest.mark.parametrize("name", SECRETS)
def test_keys_and_passwords_are_found(name):
    what = found(f"Why does this not work?\n{SECRETS[name]}\nThanks")
    assert what and SECRETS[name][-12:] not in what  # it says the kind, never the key


@pytest.mark.parametrize("text", HARMLESS)
def test_ordinary_text_is_not_taken_for_a_key(text):
    assert found(text) is None


@pytest.mark.parametrize("where", ["prompt", "context", "notes", "history"])
@pytest.mark.parametrize("cloud", CLOUD)
def test_a_key_never_goes_to_a_cloud_model(where, cloud):
    key = SECRETS["openai"]
    value = [{"role": "user", "content": key}, {"role": "assistant", "content": "ok"}] if where == "history" else key
    req = Request(**{"prompt": "What is this?", "tier": Tier.public, where: value})
    d = decide(req, [CLOUD[cloud], m("ollama/a")], 30, Store(), cloud_first=True, enforce_floor=False)
    assert d.candidates == ["ollama/a"]  # this Mac still answers
    assert "looks like" in d.refused[CLOUD[cloud].id] and key not in str(d)


@pytest.mark.asyncio
async def test_naming_the_model_does_not_get_a_key_out():
    away, store = Fake(["no"]), Store()
    req = Request(prompt=f"Fix this: {SECRETS['env']}", tier=Tier.public, model="groq/b")
    with pytest.raises(ProviderError, match="looks like a password") as e:
        [c async for c in run(req, [CLOUD["groq"], m("ollama/a")], {"openai_compat": away}, store, 30)]
    assert away.calls == 0 and PW not in str(e.value)


@pytest.mark.asyncio
async def test_a_failing_local_model_does_not_fall_back_with_a_key():
    away = Fake(["no"])
    prov = {"ollama": Fake(err=ProviderError("down"), fail_after=0), "openai_compat": away}
    req = Request(prompt=SECRETS["github"], tier=Tier.public)
    with pytest.raises(ProviderError):
        [c async for c in run(req, [m("ollama/a"), CLOUD["groq"]], prov, Store(), 30)]
    assert away.calls == 0


def test_a_task_with_a_key_is_not_delegated(tmp_path):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=tmp_path, check=True)
    d = delegate.Delegate(name="fake", argv=["/usr/bin/true", "{task}"])
    with pytest.raises(approvals.NotApproved, match="looks like") as e:
        delegate.payload(d, f"use {SECRETS['stripe']}", tmp_path)
    assert SECRETS["stripe"] not in str(e.value)


def test_the_built_in_tests_still_reach_the_cloud():
    for f in (Path(__file__).parent.parent / "evals").glob("*.toml"):
        assert found(str(tomllib.loads(f.read_text()))) is None, f.name


def test_a_long_text_is_checked_quickly():
    for text in ("The token count is fine: a.b-c_d/e " * 1300, "a" * 45_000, "password" * 5600, "x://y:" * 7500):
        began = time.perf_counter()
        found(text)
        assert time.perf_counter() - began < 0.1
