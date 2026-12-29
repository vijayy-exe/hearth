import json
import threading
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from airouter import chat, cli, jobs, rag
from airouter.providers.ollama import OllamaProvider
from airouter.store.db import Store
from airouter.types import Request

runner = CliRunner()


def test_plain_question_and_bare_command():
    assert cli.route_args(["explain WAL", "--why"], True) == ["ask", "explain WAL", "--why"]
    assert cli.route_args(["models"], True) == ["models"]
    assert cli.route_args(["-f", "x", "q"], True) == ["ask", "-f", "x", "q"]
    assert cli.route_args([], True) == ["chat"] and cli.route_args([], False) == ["--help"]


def test_why_calls_nothing_and_defaults_to_private():
    r = runner.invoke(cli.app, ["ask", "hello", "--why"])
    d = json.loads(r.output)
    assert d["tier"] == "private" and all(c.startswith("ollama/") for c in d["candidates"])


def test_file_guard_is_wired_in(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("x")
    for f in (".env", "/etc/hosts"):
        r = runner.invoke(cli.app, ["ask", "q", "-f", f, "--why"])
        assert r.exit_code == 2 and "refused" in r.output


def test_set_key_refuses_a_bad_paste(monkeypatch):
    saved = []
    monkeypatch.setattr(cli, "set_secret", lambda n, v: saved.append(v))
    for bad in ("gsk_abcdef" * 6, "gsk_abc def", "gsk_abc\x1b[200~def", "  "):
        r = runner.invoke(cli.app, ["set-key", "K", "--value", bad])
        assert r.exit_code == 1 and "not saved" in r.output and "abc" not in r.output
    assert runner.invoke(cli.app, ["set-key", "K", "--value", " gsk_abcdef12 "]).exit_code == 0
    assert saved == ["gsk_abcdef12"]


def test_control_characters_are_removed():
    assert cli.clean("a\x1b[31mb\x9b\r\n\tc") == "a[31mb\n\tc"


def test_chat_drops_history_when_going_public(monkeypatch):
    seen = []

    async def show(self, req, use_cache=True):
        seen.append(req)
        return "answer"

    async def installed(self):
        return {"qwen3.5:4b"}

    lines = iter(["my secret", "again", "/public", "hello", "/quit"])
    monkeypatch.setattr(cli.Session, "show", show)
    monkeypatch.setattr(OllamaProvider, "installed", installed)
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    # Keep the review step away from the shipped config file.
    monkeypatch.setattr(chat, "check", lambda *a: None)
    assert runner.invoke(cli.app, ["chat"]).exit_code == 0
    assert [len(r.history) for r in seen] == [0, 2, 0]
    assert "secret" not in seen[2].model_dump_json()


def test_every_command_has_working_help():
    for name in [c.name or c.callback.__name__ for c in cli.app.registered_commands]:
        assert runner.invoke(cli.app, [name.replace("_", "-") if name[0] != "_" else name, "--help"]).exit_code == 0, (
            name
        )


def test_apply_and_run_refuse_without_approval(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.inbox.ask, "wait", lambda self, *a: False)
    assert runner.invoke(cli.app, ["run", "touch", "x"]).exit_code == 1
    (tmp_path / "p.diff").write_text("--- /dev/null\n+++ b/new\n@@ -0,0 +1 @@\n+x\n")
    assert runner.invoke(cli.app, ["apply", "p.diff"]).exit_code == 1
    assert sorted(p.name for p in tmp_path.iterdir() if p.name != "data") == ["p.diff"]


def test_job_queue_runs_recovers_and_survives_failure(tmp_path):
    store = Store()
    for p in ("a", "bad", "c"):
        jobs.enqueue(store, Request(prompt=p))
    store.db.execute("UPDATE jobs SET status='running' WHERE id=1")

    def answer(req):
        if req.prompt == "bad":
            raise RuntimeError("no")
        return req.prompt.upper()

    assert jobs.drain(store, answer, tmp_path / "lock", hold=lambda r: None) == 3
    rows = store.db.execute("SELECT status,result,error FROM jobs ORDER BY id").fetchall()
    assert rows == [("done", "A", None), ("failed", None, "no"), ("done", "C", None)]


def test_job_queue_holds_on_low_power(tmp_path):
    store = Store()
    jobs.enqueue(store, Request(prompt="a"))
    n = jobs.drain(store, lambda r: "x", tmp_path / "lock", hold=lambda r: "battery at 5%", wait=0, max_waits=2)
    assert n == 0
    assert store.db.execute("SELECT status,error FROM jobs").fetchone() == ("queued", "waiting: battery at 5%")


@pytest.mark.parametrize(
    "batt,therm,held",
    [
        ("Now drawing from 'Battery Power' 12%;", "", True),
        ("Now drawing from 'Battery Power' 80%;", "", False),
        ("Now drawing from 'AC Power' 12%;", "", False),
        ("Now drawing from 'AC Power' 90%;", "CPU_Speed_Limit = 50", True),
    ],
)
def test_power_check(batt, therm, held):
    out = {"batt": batt, "therm": therm}
    assert bool(jobs.power_block(lambda a, **k: SimpleNamespace(stdout=out[a[-1]]))) is held


def test_index_updates_searches_and_skips_secrets(tmp_path):
    (tmp_path / "a.md").write_text("The boiler serial number is written on the left panel.\n")
    (tmp_path / "b.md").write_text("Garden notes about roses.\n")
    (tmp_path / "id_rsa").write_text("boiler key")
    idx = rag.Index(Store())
    assert idx.update(tmp_path)["indexed"] == 2
    assert idx.update(tmp_path) == {"indexed": 0, "unchanged": 2, "skipped": 1, "removed": 0, "pictures": 0}
    hits = idx.search(tmp_path, 'where is the "boiler" serial?')
    assert [h[:2] for h in hits] == [("a.md", 1)]
    (tmp_path / "a.md").unlink()
    assert idx.update(tmp_path)["removed"] == 1
    assert idx.search(tmp_path, "boiler") == [] and idx.search(tmp_path, "?!") == []


async def test_vector_search_finds_what_keywords_miss(tmp_path):
    (tmp_path / "a.md").write_text("feline")
    (tmp_path / "b.md").write_text("engine")

    async def embed(texts):
        return [[1.0, 0.0] if t == "feline" else [0.0, 1.0] for t in texts]

    idx = rag.Index(Store())
    idx.update(tmp_path)
    assert await idx.embed_missing(tmp_path, "e", embed) == 2
    assert await idx.embed_missing(tmp_path, "e", embed) == 0
    assert idx.search(tmp_path, "cat", vector=[1.0, 0.1], model="e")[0][0] == "a.md"


def test_chunks_keep_all_text_and_line_numbers():
    text = "\n".join(f"line {i} " + "x" * 50 for i in range(1, 200)) + "\n" + "y" * 5000
    parts = rag.chunk(text)
    assert all(len(t) <= rag.CHUNK_CHARS + 50 for _, t in parts)
    assert "".join(t for _, t in parts).replace("\n", "") == text.replace("\n", "")
    assert all(t.startswith(f"line {n} ") for n, t in parts[:5])


def test_audit_chain_with_two_writers(tmp_path):
    def write():
        s = Store(tmp_path / "x.db")
        for _ in range(20):
            s.audit("e")

    ts = [threading.Thread(target=write) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    s = Store(tmp_path / "x.db")
    assert s.verify_audit() and s.db.execute("SELECT count(*) FROM audit").fetchone()[0] == 40
