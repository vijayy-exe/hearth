import hashlib
import os
import re
import subprocess
from datetime import date
from pathlib import Path

import pytest
from conftest import SHIPPED
from typer.testing import CliRunner

from airouter import cli, cli_service, cli_setup, config, evals, migrate
from airouter.policy.engine import check
from airouter.session import DB_KEY
from airouter.store import crypto
from airouter.store.db import Store
from airouter.types import Tier

runner = CliRunner()


@pytest.fixture
def home(tmp_path, monkeypatch, isolated):
    """A Mac that has never seen Hearth."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AIROUTER_DATA", raising=False)
    monkeypatch.delenv("AIROUTER_CONFIG", raising=False)
    monkeypatch.setattr(config, "PROJECT_CONFIG", SHIPPED)
    monkeypatch.setattr(cli_service, "launchctl", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(cli_service, "stop", lambda: False)
    monkeypatch.setattr(cli_setup, "ollama_up", lambda s: {"qwen3.5:4b"})

    async def installed(self):
        return {"qwen3.5:4b"}

    monkeypatch.setattr("airouter.session.OllamaProvider.installed", installed)
    return tmp_path


def old_data(home, key=None):
    folder = home / ".local" / "share" / "ai-router"
    s = Store(folder / "ai-router.db", key)
    s.db.execute("INSERT INTO notes(text) VALUES('keep me')")
    s.audit("old")
    s.db.close()
    (folder / "backups").mkdir()
    return folder


def test_shipped_settings_hold_no_personal_choices():
    allow, _ = config.load_allowlist(SHIPPED)
    assert not any(m.enabled for m in allow if not m.local)
    assert not any(m.reviewed or m.billing_confirmed or m.no_train_checked for m in allow)
    p = config.load_policy(SHIPPED)
    assert p["default_tier"] == "private" and not p["overview"]["price_in"]


@pytest.mark.parametrize("key", [None, "ab" * 32])
def test_old_data_moves_once_and_stays_intact(home, isolated, key):
    if key:
        isolated[DB_KEY] = key
    old = old_data(home, key)
    assert config.data_dir() == old and config.db_path().name == "ai-router.db"  # works before the move too
    r = runner.invoke(cli.app, ["init"])
    assert r.exit_code == 0 and "moved your data" in r.output, r.output
    new = home / ".local" / "share" / "hearth"
    assert config.data_dir() == new and not old.exists() and (new / "backups").exists()
    s = Store(config.db_path(), key)
    assert s.db.execute("SELECT text FROM notes").fetchone()[0] == "keep me" and s.verify_audit()
    assert crypto.is_encrypted(config.db_path()) == bool(key)
    s.db.close()
    assert "moved" not in runner.invoke(cli.app, ["init"]).output


def test_nothing_moves_onto_newer_data_or_while_in_use(home):
    share = old_data(home).parent
    code = "import sqlite3,sys;d=sqlite3.connect(sys.argv[1]);d.execute('select * from notes').fetchall();print(1,flush=True);input()"
    args = [os.sys.executable, "-c", code, str(share / "ai-router" / "ai-router.db")]
    p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    p.stdout.readline()
    try:
        with pytest.raises(crypto.CryptoError, match="another Hearth"):
            migrate.move_data(share, None)
    finally:
        p.communicate(b"\n")
    assert (share / "ai-router").exists() and not (share / "hearth").exists()
    (share / "hearth").mkdir()
    assert migrate.move_data(share, None) is None and (share / "ai-router" / "ai-router.db").exists()


def test_init_twice_keeps_every_choice(home):
    assert runner.invoke(cli.app, ["init"]).exit_code == 0
    path = config.user_config() / "policy.toml"
    assert config.find_config_dir() == config.user_config()
    config.set_policy(path, {"public_order": "local_first"})
    config.set_fields(path.with_name("allowlist.toml"), {"ollama/qwen3.5:2b"}, {"enabled": False})
    before = {p.name: p.read_text() for p in path.parent.iterdir()}
    r = runner.invoke(cli.app, ["init"])
    assert r.exit_code == 0 and {p.name: p.read_text() for p in path.parent.iterdir()} == before
    assert not cli_service.agent_path().exists()  # no terminal, so no login item


def test_init_check_changes_nothing(home):
    before = sorted(home.rglob("*"))
    runner.invoke(cli.app, ["init", "--check"])
    after = [p for p in sorted(home.rglob("*")) if ".local" not in p.parts]
    assert after == [p for p in before if ".local" not in p.parts]


def test_cloud_setup_needs_key_limit_and_billing(home, isolated, monkeypatch):
    cli_setup.copy_config()
    monkeypatch.setattr(cli_setup, "yes", lambda q: "groq" in q or "free cloud" in q)
    limit, billing = [0], [True]
    monkeypatch.setattr(cli_setup.typer, "prompt", lambda *a, **kw: limit[0])
    monkeypatch.setattr(cli_setup, "confirm", lambda t: billing[0])
    on = lambda: [m.id for m in config.load_allowlist()[0] if m.enabled and not m.local]
    cli_setup.cloud_setup()  # no key
    assert not on()
    isolated["GROQ_API_KEY"] = "x"
    cli_setup.cloud_setup()  # no limit
    limit[0], billing[0] = 50, False
    cli_setup.cloud_setup()  # billing not checked
    assert not on()
    billing[0] = True
    cli_setup.cloud_setup()
    assert on() == ["groq/openai/gpt-oss-120b"]
    assert next(m for m in config.load_allowlist()[0] if m.enabled and not m.local).daily_limit == 50


def older_settings(home):
    """A settings folder from before the Cloudflare backup was shipped."""
    cli_setup.copy_config()
    path = config.user_config() / "allowlist.toml"
    parts = re.split(r"(?m)^(?=\[\[model\]\])", path.read_text())
    path.write_text("".join(x for x in parts if "gpt-oss-120b" not in x or "groq/" in x))
    return path


def test_ask_cloud_turns_on_the_shipped_backup(home, isolated, monkeypatch):
    path = older_settings(home)
    mid, before = "cloudflare/@cf/openai/gpt-oss-120b", path.read_text()
    assert mid not in before
    asked, agreed = [], [False]
    monkeypatch.setattr(cli_setup, "confirm", lambda t: asked.append(t) or agreed[0])
    monkeypatch.setattr(cli_setup.typer, "prompt", lambda *a, **kw: kw["default"])
    r = runner.invoke(cli.app, ["cloud", "cloudflare"])
    assert r.exit_code and "ask set-key CLOUDFLARE_API_TOKEN" in r.output
    isolated["CLOUDFLARE_API_TOKEN"] = "x"
    r = runner.invoke(cli.app, ["cloud", "cloudflare"])  # the token alone is not enough
    assert r.exit_code and "ask set-key CLOUDFLARE_ACCOUNT_ID" in r.output
    isolated["CLOUDFLARE_ACCOUNT_ID"] = "y"
    assert runner.invoke(cli.app, ["cloud", "cloudflare"]).exit_code and path.read_text() == before  # said no
    assert "No payment method" in asked[-1]
    agreed[0] = True
    r = runner.invoke(cli.app, ["cloud", "cloudflare"])
    assert r.exit_code == 0, r.output
    m = next(m for m in config.load_allowlist()[0] if m.id == mid)
    assert m.enabled and m.daily_limit == 100 and check(m, Tier.public, 30) is None
    assert check(m, Tier.private, 30) and not m.handles_untrusted
    assert m.max_output >= 4096 and m.effort == "low"


def test_ask_cloud_lists_and_never_touches_paid_models(home):
    path = older_settings(home)
    path.write_text(path.read_text().replace('aliases = ["groq"]\n', ""))  # short names came later
    out = runner.invoke(cli.app, ["cloud"]).output
    assert re.search(r"off groq +gpt-oss-120b", out), out
    assert "ask set-key GROQ_API_KEY" in runner.invoke(cli.app, ["cloud", "groq"]).output
    assert "cloudflare" in out and "groq" in out and "off" in out and "claude" not in out
    assert "may use free questions" in runner.invoke(cli.app, ["cloud", "gemini-free"]).output
    r = runner.invoke(cli.app, ["cloud", "claude"])
    assert r.exit_code and "no free cloud model" in r.output


def test_doctor_names_every_missing_key(home, isolated):
    cli_setup.copy_config()
    stamp, mid = date.today().isoformat(), "cloudflare/@cf/openai/gpt-oss-120b"
    path = config.user_config() / "allowlist.toml"
    config.set_fields(path, {mid}, {"reviewed": stamp, "billing_confirmed": stamp})
    config.set_fields(path, {mid}, {"enabled": True})
    isolated["CLOUDFLARE_API_TOKEN"] = "x"
    assert "ask set-key CLOUDFLARE_ACCOUNT_ID" in runner.invoke(cli.app, ["doctor"]).output


def test_small_macs_are_not_offered_the_large_model():
    assert "qwen3.5:4b" not in dict(cli_setup.suggested(6)) and "qwen3.5:4b" in dict(cli_setup.suggested(8))


def test_update_checks_the_checksum(tmp_path):
    f = tmp_path / "hearth.tar.gz"
    f.write_bytes(b"release")
    good = hashlib.sha256(b"release").hexdigest()
    for bad in ("", "0" * 64):
        with pytest.raises(ValueError):
            cli_setup.verified(f, bad)
    cli_setup.verified(f, good.upper())
    (tmp_path / "hearth.tar.gz.sha256").write_text(f"{good}  hearth.tar.gz\n")
    cli_setup.verified(f, "")
    f.write_bytes(b"changed")
    with pytest.raises(ValueError):
        cli_setup.verified(f, "")


def test_update_installs_only_after_checks_and_a_yes(home, tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(config, "CHECKOUT", False)
    monkeypatch.setattr(cli_setup.subprocess, "run", lambda a, **kw: ran.append(a) or subprocess.CompletedProcess(a, 0))
    other = tmp_path / "other"
    other.mkdir()
    (other / "pyproject.toml").write_text('[project]\nname = "evil"\n')
    monkeypatch.setattr(cli_setup, "confirm", lambda t: True)
    assert runner.invoke(cli.app, ["update", str(other)]).exit_code == 1 and not ran
    monkeypatch.setattr(cli_setup, "confirm", lambda t: False)
    assert runner.invoke(cli.app, ["update", str(SHIPPED.parent)]).exit_code == 1 and not ran
    monkeypatch.setattr(cli_setup, "confirm", lambda t: True)
    assert runner.invoke(cli.app, ["update", str(SHIPPED.parent)]).exit_code == 0
    assert ran[-1][1:4] == ["tool", "install", "--force"] and list(config.data_dir().glob("backups/*.db"))


def test_uninstall_asks_for_each_thing(home, isolated, monkeypatch):
    runner.invoke(cli.app, ["init"])
    isolated["GROQ_API_KEY"] = "x"
    (config.data_dir() / "worktrees").mkdir()
    monkeypatch.setattr(cli_setup, "confirm", lambda t: "login item" in t)
    assert runner.invoke(cli.app, ["uninstall"]).exit_code == 0
    assert config.db_path().exists() and "GROQ_API_KEY" in isolated
    monkeypatch.setattr(cli_setup, "confirm", lambda t: True)
    r = runner.invoke(cli.app, ["uninstall"])
    assert "left alone: worktrees" in r.output and not config.db_path().exists()
    assert "GROQ_API_KEY" not in isolated and (config.user_config() / "allowlist.toml").exists()


def test_troubleshooting_covers_every_check():
    text = (evals.EVAL_DIR.parent / "docs" / "TROUBLESHOOTING.md").read_text()
    source = (Path(cli.__file__).parent / "checks.py").read_text()
    import re

    for name in set(re.findall(r'add\("([^"]+)"', source)):
        assert f"**{name}**" in text, name


def test_versions_agree():
    root = evals.EVAL_DIR.parent
    v = config.load_toml(root / "pyproject.toml")["project"]["version"]
    assert f"## {v}" in (root / "CHANGELOG.md").read_text()
