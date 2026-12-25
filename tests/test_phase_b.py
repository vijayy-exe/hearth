import asyncio
import contextlib
import json
import logging
import plistlib
import shutil
import socket
import stat
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from airouter import checks, cli, cli_service, client, config, daemon, jobs, projects, talk
from airouter.providers.base import ProviderError, messages
from airouter.router.router import decide, factors, run
from airouter.session import Session
from airouter.store import backup, crypto
from airouter.store.db import Store
from airouter.tools import approvals, delegate
from airouter.types import ModelEntry, Request, Tier, Usage

runner = CliRunner()
TODAY = time.strftime("%Y-%m-%d")


def m(id="ollama/a", **kw):
    base = {"provider": "ollama", "tiers": list(Tier), "capabilities": ["chat"], "enabled": True, "reviewed": TODAY}
    return ModelEntry(**{"id": id, **base, **kw})


class Fake:
    def __init__(self, *chunks, err=None):
        self.chunks, self.err, self.seen = chunks or ("answer",), err, []

    async def stream(self, entry, req):
        self.seen.append(req)
        for c in self.chunks:
            yield c
        if self.err:
            raise self.err
        yield Usage()


# Daemon


@pytest.fixture
def short(monkeypatch):
    """Unix socket paths must be short, and pytest's are not."""
    d = Path(tempfile.mkdtemp(prefix="hearth", dir="/tmp"))
    monkeypatch.setenv("AIROUTER_DATA", str(d))
    yield d
    log = logging.getLogger("hearth")
    for h in log.handlers[:]:
        h.close()
        log.removeHandler(h)
    shutil.rmtree(d)


@contextlib.asynccontextmanager
async def running(chain, **kw):
    chain[daemon.TOKEN] = "a" * 64
    d = daemon.Daemon(chain[daemon.TOKEN], **kw)
    task = asyncio.create_task(d.run(daemon.open_socket(daemon.socket_path())))
    await asyncio.sleep(0.05)
    try:
        yield d
    finally:
        d.stop.set()
        await asyncio.wait_for(task, 8)


def answers(monkeypatch, *chunks, err=None, wait=0.0, log=None):
    async def answer(self, req, use_cache=True, source="ask", say=lambda _: None):
        if log is not None:
            log.append(req)
        say("reading")
        for c in chunks:
            yield c
            await asyncio.sleep(wait)
        if err:
            raise err

    monkeypatch.setattr(Session, "answer", answer)


async def ask(req=None, said=None):
    return [c async for c in client.ask(req or Request(prompt="q"), True, (said if said is not None else []).append)]


async def test_daemon_streams_answers_and_reports_health(short, isolated, monkeypatch):
    answers(monkeypatch, "a", "b")
    said = []
    async with running(isolated):
        assert await ask(said=said) == ["a", "b"] and said == ["reading"]
        h = await client.call("health")
        assert h["ok"] and h["served"] == 1
        assert stat.S_IMODE(daemon.socket_path().stat().st_mode) == 0o600


async def test_daemon_refuses_a_wrong_token_and_serves_nothing(short, isolated, monkeypatch):
    log = []
    answers(monkeypatch, "secret", log=log)
    async with running(isolated):
        isolated[daemon.TOKEN] = "b" * 64
        with pytest.raises(client.Unavailable, match="wrong token"):
            await ask()
        r, w = await asyncio.open_unix_connection(str(daemon.socket_path()))
        w.write(b'{"op":"ask","req":{"prompt":"q"}}\n')
        assert not json.loads(await r.readline())["ok"]
        w.close()
    assert not log


async def test_daemon_has_no_tool_or_approval_operation(short, isolated):
    async with running(isolated):
        for op in ("run", "apply", "delegate", "approve", "shell"):
            assert "unknown" in (await client.call(op))["error"]


async def test_old_daemon_steps_aside_for_new_code(short, isolated, monkeypatch):
    async with running(isolated) as d:
        monkeypatch.setattr(daemon, "code_id", lambda: "new")
        with pytest.raises(client.Unavailable, match="old code"):
            await ask()
        assert d.stop.is_set()


async def test_ask_falls_back_only_before_the_question_is_sent(short, isolated, monkeypatch):
    log = []
    answers(monkeypatch, "local", log=log)
    s = Session()
    assert [c async for c in s.routed(Request(prompt="q"))] == ["local"]  # no daemon at all
    log.clear()
    answers(monkeypatch, "part", err=ProviderError("cut"), log=log)
    async with running(isolated):
        got = []
        with pytest.raises(ProviderError, match="cut"):
            async for c in s.routed(Request(prompt="q")):
                got.append(c)
    assert got == ["part"] and len(log) == 1  # not asked a second time


async def test_leaving_stops_the_answer(short, isolated, monkeypatch):
    log = []

    async def answer(self, req, use_cache=True, source="ask", say=lambda _: None):
        try:
            while True:
                yield "x"
                await asyncio.sleep(0.01)
        finally:
            log.append("closed")

    monkeypatch.setattr(Session, "answer", answer)
    async with running(isolated):
        gen = client.ask(Request(prompt="q"), True, print)
        await gen.__anext__()
        await gen.aclose()
        await asyncio.sleep(0.2)
        assert log == ["closed"]


async def test_idle_exit_waits_for_queued_jobs(short, isolated, monkeypatch):
    started = []
    monkeypatch.setattr(jobs, "spawn_worker", lambda: started.append(1))
    store = Session().store
    jobs.enqueue(store, Request(prompt="q"))
    async with running(isolated, idle=0.0, tick=0.02) as d:
        await asyncio.sleep(0.2)
        assert started and not d.stop.is_set()
        store.db.execute("UPDATE jobs SET status='done'")
        store.db.commit()
        await asyncio.wait_for(d.stop.wait(), 2)
    assert backup.listing(short / "backups")  # upkeep also made the daily backup


def test_stale_socket_and_second_daemon(short, isolated):
    old = socket.socket(socket.AF_UNIX)
    old.bind(str(daemon.socket_path()))
    old.close()
    daemon.open_socket(daemon.socket_path()).close()  # a socket left by a crash is replaced
    import fcntl

    with (short / "daemon.lock").open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        assert daemon.serve() == 0


def test_log_rotates_and_is_private(short):
    path = daemon.setup_log()
    for _ in range(30):
        daemon.log.info("x" * 200_000)
    files = list(path.parent.iterdir())
    assert len(files) == 4 and all(f.stat().st_size < 1_300_000 for f in files)
    assert all(f.stat().st_mode & 0o077 == 0 for f in files)


async def test_questions_never_reach_the_log(short, isolated, monkeypatch):
    daemon.setup_log()
    answers(monkeypatch, "needle-answer", err=ProviderError("x"))
    async with running(isolated):
        with pytest.raises(ProviderError):
            await ask(Request(prompt="needle-question"))
    assert "needle" not in (short / "logs" / "daemon.log").read_text()


def test_plist_is_valid_and_holds_no_secret(short, isolated, tmp_path):
    isolated[daemon.TOKEN] = "topsecret"
    p = tmp_path / "x.plist"
    p.write_bytes(plistlib.dumps(daemon.plist()))
    assert b"topsecret" not in p.read_bytes()
    assert subprocess.run(["plutil", "-lint", p], check=False, capture_output=True).returncode == 0


def test_agent_install_needs_a_yes(monkeypatch, tmp_path):
    monkeypatch.setattr(cli_service, "agent_path", lambda: tmp_path / "a.plist")
    monkeypatch.setattr(cli_service, "confirm", lambda t: False)
    monkeypatch.setattr(cli_service, "launchctl", lambda *a: pytest.fail("ran launchctl"))
    assert runner.invoke(cli.app, ["daemon", "install"]).exit_code == 1 and not (tmp_path / "a.plist").exists()


# Jobs


def drained(store, tmp_path, answer, **kw):
    clock = []
    kw = {"hold": lambda r: None, "sleep": clock.append, **kw}
    return jobs.drain(store, answer, tmp_path / "lock", **kw), clock


def test_retry_with_backoff_then_success(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "RETRIES", (0.0, 0.0, 0.0))
    store, calls, told = Store(), [], []
    jobs.enqueue(store, Request(prompt="a"))

    def answer(r):
        calls.append(r)
        if len(calls) < 3:
            raise ProviderError("Ollama is not running")
        return "ok"

    n, _ = drained(store, tmp_path, answer, tell=lambda *a: told.append(a))
    assert n == 1 and len(calls) == 3 and told == [(1, True)]
    assert store.db.execute("SELECT status,result,attempts FROM jobs").fetchone() == ("done", "ok", 3)


def test_retries_end_and_refusals_are_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "RETRIES", (0.0, 0.0, 0.0))
    for retryable, want in ((True, 4), (False, 1)):
        store, calls = Store(), []
        jobs.enqueue(store, Request(prompt="a"))

        def answer(r, calls=calls, retryable=retryable):
            calls.append(r)
            raise ProviderError("no", retryable=retryable)

        drained(store, tmp_path, answer)
        assert len(calls) == want
        assert store.db.execute("SELECT status FROM jobs").fetchone()[0] == "failed"


def test_waiting_for_a_retry_sleeps_instead_of_spinning(tmp_path):
    store = Store()
    jobs.enqueue(store, Request(prompt="a"))
    store.db.execute("UPDATE jobs SET not_before=?", (time.time() + 20,))
    naps = []

    def nap(s):
        naps.append(s)
        store.db.execute("UPDATE jobs SET not_before=0")

    jobs.drain(store, lambda r: "x", tmp_path / "lock", hold=lambda r: None, sleep=nap)
    assert len(naps) == 1 and 15 < naps[0] <= 20


async def test_no_other_model_after_a_partial_answer(tmp_path, monkeypatch):
    prov = {"ollama": Fake("part", err=ProviderError("cut"))}
    with pytest.raises(ProviderError) as e:
        _ = [c async for c in run(Request(prompt="q"), [m()], prov, Store(), 30)]
    assert e.value.partial_model == "ollama/a"
    monkeypatch.setattr(jobs, "RETRIES", (0.0,))
    store, seen = Store(), []
    jobs.enqueue(store, Request(prompt="q"))

    def answer(r):
        seen.append(r.model)
        raise e.value

    drained(store, tmp_path, answer)
    assert seen == [None, "ollama/a"]


def test_a_held_local_job_lets_a_public_one_pass(tmp_path):
    store, seen = Store(), []
    jobs.enqueue(store, Request(prompt="local"))
    jobs.enqueue(store, Request(prompt="cloud", tier=Tier.public))
    hold = lambda r: None if r.tier == Tier.public else "battery at 5%"
    drained(store, tmp_path, lambda r: seen.append(r.prompt) or "x", hold=hold, max_waits=1)
    assert seen == ["cloud"]
    assert store.db.execute("SELECT status FROM jobs WHERE id=1").fetchone()[0] == "queued"


def test_cancel_and_retry(tmp_path):
    store = Store()
    jid = jobs.enqueue(store, Request(prompt="a"))
    assert jobs.cancel(store, jid) and not jobs.cancel(store, jid)
    assert drained(store, tmp_path, lambda r: pytest.fail("ran"))[0] == 0
    assert jobs.retry(store, jid) and not jobs.retry(store, jid)

    def cancelled_midway(r):
        jobs.cancel(store, jid)
        return "late"

    drained(store, tmp_path, cancelled_midway)
    assert store.db.execute("SELECT status,result FROM jobs").fetchone() == ("cancelled", None)


def test_old_databases_gain_new_columns(tmp_path):
    import sqlite3

    p = tmp_path / "old.db"
    db = sqlite3.connect(p)
    db.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY, ts REAL, status TEXT, request TEXT, result TEXT, error TEXT)")
    db.execute("INSERT INTO jobs(status,request) VALUES('queued',?)", (Request(prompt="old").model_dump_json(),))
    db.commit()
    db.close()
    for _ in range(2):
        store = Store(p)
        assert jobs.due(store)
        store.db.close()


# Backups


@pytest.mark.parametrize("key", [None, "ab" * 32])
def test_backup_and_restore(tmp_path, key):
    path, folder = tmp_path / "d" / "ai-router.db", tmp_path / "b"
    s = Store(path, key)
    s.db.execute("INSERT INTO notes(text) VALUES('needle-one')")
    s.audit("a")
    made = backup.daily(s, folder, key)
    assert backup.daily(s, folder, key) is None  # once a day
    assert crypto.is_encrypted(made) == bool(key) and made.stat().st_mode & 0o077 == 0
    assert (b"needle-one" in made.read_bytes()) == (key is None)
    s.db.execute("UPDATE notes SET text='changed'")
    s.db.commit()
    s.db.close()
    undo = backup.restore(path, made, key)
    s = Store(path, key)
    assert s.db.execute("SELECT text FROM notes").fetchone()[0] == "needle-one" and s.verify_audit()
    s.db.close()
    backup.restore(path, undo, key)
    assert Store(path, key).db.execute("SELECT text FROM notes").fetchone()[0] == "changed"
    assert not list(folder.glob("*.part*"))


def test_seven_backups_are_kept(tmp_path):
    for i in range(1, 12):
        (tmp_path / f"hearth-2026-01-{i:02}.db").write_text("x")
    (tmp_path / "mine.db").write_text("x")
    backup.daily(Store(), tmp_path, None)
    names = sorted(p.name for p in tmp_path.glob("hearth-*.db"))
    assert len(names) == 7 and names[0] == "hearth-2026-01-06.db" and (tmp_path / "mine.db").exists()


def test_a_damaged_backup_changes_nothing(tmp_path):
    path = tmp_path / "ai-router.db"
    Store(path).db.close()
    before = path.read_bytes()
    for junk in (b"junk" * 1000, before[:5000]):
        bad = tmp_path / "bad.db"
        bad.write_bytes(junk)
        with pytest.raises(crypto.CryptoError):
            backup.restore(path, bad, None)
    assert path.read_bytes() == before


def test_restoring_an_open_backup_keeps_encryption_on(tmp_path):
    key, path = "cd" * 32, tmp_path / "d" / "ai-router.db"
    open_copy = Store(tmp_path / "old.db")
    open_copy.db.execute("INSERT INTO notes(text) VALUES('old')")
    open_copy.db.commit()
    open_copy.db.close()
    Store(path, key).db.close()
    backup.restore(path, tmp_path / "old.db", key)
    assert crypto.is_encrypted(path)
    assert Store(path, key).db.execute("SELECT text FROM notes").fetchone()[0] == "old"


# Projects


def test_project_settings_apply(tmp_path, monkeypatch):
    folder, other = tmp_path / "proj", tmp_path / "other"
    folder.mkdir()
    other.mkdir()
    (other / "a.txt").write_text("hello")
    (tmp_path / "secret.txt").write_text("x")
    monkeypatch.chdir(folder)
    add = ["project", "add", "p1", str(folder), "--allow", str(other), "--prefer", "ollama/qwen3.5:2b"]
    assert runner.invoke(cli.app, add).exit_code == 0
    runner.invoke(cli.app, ["project", "note", "p1", "We use metric units"])
    r = runner.invoke(cli.app, ["ask", "q", "--project", "p1", "-f", str(other / "a.txt"), "--why"])
    d = json.loads(r.output)
    assert d["candidates"][0] == "ollama/qwen3.5:2b" and d["factors"]["ollama/qwen3.5:2b"]["project"] == 3
    r = runner.invoke(cli.app, ["ask", "q", "--project", "p1", "-f", str(tmp_path / "secret.txt"), "--why"])
    assert r.exit_code == 2 and "refused" in r.output
    assert "not in the allowlist" in runner.invoke(cli.app, [*add[:-1], "gpt-x"]).output
    assert runner.invoke(cli.app, ["ask", "q", "--project", "nope"]).exit_code == 2


def test_project_notes_never_go_to_a_more_exposed_tier():
    p = projects.Project(name="a", folder="/tmp", tier=Tier.internal, notes="n")
    assert [p.notes_for(t) for t in Tier] == ["n", "n", ""]
    assert "n" in messages(Request(prompt="q", notes="n-text"))[0]["content"]


def test_a_preference_never_beats_privacy():
    cloud = m("groq/x", provider="openai_compat", tiers=[Tier.public], billing_confirmed=TODAY)
    d = decide(Request(prompt="q", prefer=["groq/x"]), [cloud, m()], 30, Store())
    assert d.candidates == ["ollama/a"]
    assert "project" not in factors(m(), Store(), "chat")


# Conversations


async def said(store, prompt, chat="c", tier=None, answer="reply", history=None):
    req = Request(prompt=prompt, chat=chat, tier=tier, history=history or [])
    _ = [c async for c in run(req, [m()], {"ollama": Fake(answer)}, store, 30, source="ask", use_cache=False)]


async def test_history_search():
    store = Store()
    await said(store, "How tall is a giraffe?")
    await said(store, "What is 100% of it?", answer="five metres")
    find = lambda q: [a["id"] for a in talk.search(store, q)]
    assert find("") == [2, 1] and find("GIRAFFE tall") == [1] and find("metres") == [2]
    assert find("100%") == [2] and find("%") == [2] and find("chat") == []


async def test_again_keeps_the_tier():
    store = Store()
    await said(store, "private thing")
    req = talk.again(store, None, "groq/x", "reworded")
    assert (req.tier, req.model, req.prompt) == (Tier.private, "groq/x", "reworded")
    cloud = m("groq/x", provider="openai_compat", billing_confirmed=TODAY)
    assert not decide(req, [cloud], 30, Store()).candidates


async def test_markdown_export_skips_replaced_answers(tmp_path):
    store = Store()
    await said(store, "first", answer="old")
    await said(store, "first", answer="new")
    talk.replace_last(store, "c")
    await said(store, "other chat", chat="d")
    out = talk.export_markdown(store, "c", tmp_path / "a.md")
    text = out.read_text()
    assert "new" in text and "old" not in text and "other chat" not in text
    assert out.stat().st_mode & 0o077 == 0
    with pytest.raises(talk.TalkError):
        talk.export_markdown(store, "c", out)
    with pytest.raises(talk.TalkError):
        talk.markdown(store, "")


def test_chat_edit_and_again(monkeypatch, tmp_path):
    seen = []

    async def show(self, req, use_cache=True):
        seen.append(req)
        return f"a{len(seen)}"

    async def installed(self):
        return {"qwen3.5:4b"}

    lines = iter(
        ["/again", "one", "two", "/edit two fixed", "/again ollama/qwen3.5:2b", "three", "/new", "/again", "/quit"]
    )
    monkeypatch.setattr(Session, "show", show)
    monkeypatch.setattr("airouter.session.OllamaProvider.installed", installed)
    monkeypatch.setattr("airouter.chat.check", lambda *a: None)
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    r = runner.invoke(cli.app, ["chat"])
    assert r.exit_code == 0, r.output
    assert [q.prompt for q in seen] == ["one", "two", "two fixed", "two fixed", "three"]
    assert [len(q.history) for q in seen] == [0, 2, 2, 2, 4]
    assert seen[3].model == "ollama/qwen3.5:2b" and seen[4].history[-1]["content"] == "a4"
    assert r.output.count("nothing to ask again") == 2 and len({q.chat for q in seen}) == 1


def test_side_by_side():
    from airouter.cli_talk import side_by_side

    wide = side_by_side(("A", "x " * 100), ("B", "y"), 120)
    assert all(len(ln) <= 120 for ln in wide.splitlines()) and " | " in wide
    assert "== B\ny" in side_by_side(("A", "x"), ("B", "y"), 80)


# Doctor and delegation


async def test_every_failed_check_says_how_to_fix_it(monkeypatch):
    async def down(self):
        raise ProviderError("down")

    monkeypatch.setattr("airouter.session.OllamaProvider.installed", down)
    found = {c.name: c for c in await checks.run_all(Session())}
    assert all(c.fix for c in found.values() if c.state == "fix")
    assert found["ollama"].state == "fix" and found["backups"].fix == "ask backup now"
    assert "set-key" in found["groq/openai/gpt-oss-120b"].fix
    r = await asyncio.to_thread(runner.invoke, cli.app, ["doctor", "--json"])
    assert r.exit_code == 1 and any(c["name"] == "disk space" for c in json.loads(r.output))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    r.mkdir()
    for k, v in {"NAME": "t", "EMAIL": "t@example.com"}.items():
        monkeypatch.setenv(f"GIT_AUTHOR_{k}", v)
        monkeypatch.setenv(f"GIT_COMMITTER_{k}", v)
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *args], cwd=r, check=True)
    return r


def test_shipped_delegates_are_off():
    found, _ = delegate.load_delegates(config.PROJECT_CONFIG)
    assert {d.name for d in found} == {"claude", "antigravity"} and not any(d.enabled for d in found)


def test_delegate_dry_run_runs_nothing(repo, monkeypatch):
    monkeypatch.chdir(repo)
    monkeypatch.setattr(delegate, "execute", lambda *a: pytest.fail("ran"))
    r = runner.invoke(cli.app, ["delegate", "fix it", "--to", "antigravity", "--dry-run"])
    assert "Nothing was run" in r.output and "disabled" in r.output and "'agy', '-p', 'fix it'" in r.output
    assert runner.invoke(cli.app, ["delegate", "fix it", "--public"]).exit_code == 1


def test_delegate_approval_covers_the_commit_and_times_out(repo, tmp_path):
    d = delegate.Delegate(name="f", argv=["/bin/sh", "-c", "touch made; sleep 20"], timeout=1)
    ok = lambda _: True
    a = approvals.request("external_send", delegate.payload(d, "t", repo), "", ok, Store())
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "new"], cwd=repo, check=True)
    with pytest.raises(approvals.NotApproved):
        delegate.run_delegate(d, "t", repo, a, tmp_path / "w")
    a = approvals.request("external_send", delegate.payload(d, "t", repo), "", ok, Store())
    r, tree, _ = delegate.run_delegate(d, "t", repo, a, tmp_path / "w")
    assert r.timed_out and "made" in delegate.changes(tree) and not (repo / "made").exists()
    with pytest.raises(approvals.NotApproved):
        delegate.payload(d, "--dangerous", repo)


def test_encrypt_and_wipe_stop_the_daemon_first(monkeypatch):
    from airouter import cli_data

    order = []
    monkeypatch.setattr(cli_service, "stop", lambda: order.append("stop"))
    monkeypatch.setattr(cli_data, "confirm", lambda t: True)
    real = crypto.convert
    monkeypatch.setattr(crypto, "convert", lambda *a: order.append("convert") or real(*a))
    assert runner.invoke(cli.app, ["encrypt"]).exit_code == 0 and order == ["stop", "convert"]
    assert runner.invoke(cli.app, ["wipe"]).exit_code == 0 and order[2:] == ["stop"]
