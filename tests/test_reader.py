"""PDFs, scans and pictures. macOS reads them in a sandbox, on this Mac. The files in tests/files are made up."""

import json
import socket
import subprocess
import threading
from pathlib import Path

import pytest
from test_assistant import go
from test_web import ORIGIN, Site, conf, ollama  # noqa: F401

from airouter import cli, reader, recall
from airouter.fileguard import FileRefused, read_text
from airouter.rag import Index, place
from airouter.session import Session
from airouter.types import Tier
from airouter.web import guard

FILES = Path(__file__).parent / "files"
PDF, SCAN, SHOT = ((FILES / n).read_bytes() for n in ("text.pdf", "scan.pdf", "shot.png"))


@pytest.fixture
def fake(monkeypatch):
    """Counts how often a file is opened, without opening it."""
    seen = []

    def read(data, name):
        seen.append(name)
        if b"locked" in data:
            raise reader.Unreadable(reader.WHY["locked"])
        return f"first page of {data.decode()}\fsecond page about hedges"

    monkeypatch.setattr(reader, "read", read)
    return seen


# With the real tools of macOS


def test_a_pdf_keeps_its_pages():
    assert reader.read(PDF, "a.pdf").split(reader.BREAK) == [
        "Invoice 4471\nThe boiler service costs 180 euros.\nPay before 14 January 2027.",
        "Second page.\nThe hedge is cut in May.",
    ]


@pytest.mark.parametrize(
    "data,name", [(SCAN, "scan.pdf"), (SHOT, "shot.png"), (SHOT, "SHOT.PNG"), (SHOT, "really a png.jpg")]
)
def test_scans_and_pictures_are_read(data, name):
    text = reader.read(data, name)
    assert "Invoice 4471" in text and "180 euros" in text


@pytest.mark.parametrize("data,name", [
    (b"", "a.pdf"), (b"hello", "a.pdf"), (b"%PDF-1.7 and then nothing", "a.pdf"), (PDF[:4000], "a.pdf"),
    (b"", "a.png"), (b"hello", "a.png"), (SHOT[:200], "a.png"), (b"\x89PNG\r\n\x1a\n" + b"\0" * 5000, "a.png"),
])  # fmt: skip
def test_broken_files_say_so(data, name):
    try:
        assert "Invoice" not in reader.read(data, name) or data == PDF[:4000]
    except reader.Unreadable as e:
        assert "damaged" in str(e)


def test_too_large_is_refused_before_anything_opens_it(monkeypatch):
    monkeypatch.setattr(reader.subprocess, "run", lambda *a, **k: pytest.fail("it was opened"))
    with pytest.raises(reader.Unreadable, match="larger than 25 MB"):
        reader.read(b"%PDF" + b"0" * reader.MAX_BYTES, "a.pdf")


def test_a_reader_that_hangs_is_stopped(monkeypatch):
    monkeypatch.setattr(reader, "command", lambda kind: ["/bin/sleep", "30"])
    monkeypatch.setattr(reader, "SECONDS", -59)
    with pytest.raises(reader.Unreadable, match="too long"):
        reader.read(PDF, "a.pdf")


def test_no_key_reaches_the_reader(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "nope")
    real, seen = subprocess.run, {}
    monkeypatch.setattr(reader.subprocess, "run", lambda *a, **k: seen.update(k) or real(*a, **k))
    reader.read(PDF, "a.pdf")
    assert "GROQ_API_KEY" not in seen["env"]


# What a file could do if it took over the program that reads it


def boxed(script: str) -> str:
    argv = ["/usr/bin/sandbox-exec", "-p", reader.BOX, "/usr/bin/osascript", "-l", "JavaScript", "-e", script]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=30, cwd="/", check=False)
    return r.stdout.strip()


READ = "ObjC.import('Foundation'); const s = $.NSString.stringWithContentsOfFileEncodingError('{}', 4, Ref()); s.isNil() ? 'no' : s.js"


def test_it_cannot_read_other_files(tmp_path):
    here = Path(__file__).resolve()
    assert boxed(READ.format("/etc/hosts")) not in ("no", "")  # so the script itself works
    for p in (Path.home() / "secret.txt", tmp_path / "x"):
        p.write_text("private")
    for p in (here, Path.home() / "secret.txt", tmp_path / "x"):
        assert p.exists() and boxed(READ.format(p)) == "no"


def test_it_cannot_write_start_programs_or_reach_the_network(tmp_path):
    out = tmp_path / "out"
    boxed(f"ObjC.import('Foundation'); $('x').writeToFileAtomicallyEncodingError('{out}', false, 4, Ref())")
    boxed(
        f"const a = Application.currentApplication(); a.includeStandardAdditions = true; a.doShellScript('touch {out}')"
    )
    assert not out.exists()
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(3)
    came = []

    def wait():
        try:
            came.append(server.accept())
        except OSError:
            pass

    t = threading.Thread(target=wait)
    t.start()
    url = f"http://127.0.0.1:{server.getsockname()[1]}/"
    boxed(f"ObjC.import('Foundation'); $.NSData.dataWithContentsOfURL($.NSURL.URLWithString('{url}'))")
    t.join()
    server.close()
    assert not came


# From files


def test_file_rules_come_first(tmp_path, fake):
    (tmp_path / ".ssh").mkdir()
    for name in (".ssh/key.pdf", "../outside.pdf", "id_rsa.png"):
        with pytest.raises((FileRefused, OSError)):
            (tmp_path / name).write_bytes(b"x") if "outside" not in name else None
            read_text(tmp_path / name, tmp_path)
    assert fake == []


def test_a_pdf_that_cannot_be_read_says_why(tmp_path, fake):
    (tmp_path / "a.pdf").write_bytes(b"locked")
    with pytest.raises(FileRefused, match="a.pdf.*password"):
        read_text(tmp_path / "a.pdf", tmp_path)


def test_a_larger_pdf_is_fine_where_a_larger_text_is_not(tmp_path, fake):
    for n in ("a.pdf", "a.txt"):
        (tmp_path / n).write_bytes(b"0" * 2_000_000)
    assert "first page" in read_text(tmp_path / "a.pdf", tmp_path)
    with pytest.raises(FileRefused, match="larger"):
        read_text(tmp_path / "a.txt", tmp_path)


def test_ask_about_a_pdf(tmp_path, ollama, conf, monkeypatch):  # noqa: F811
    (tmp_path / "bill.pdf").write_bytes(PDF)
    monkeypatch.chdir(tmp_path)
    r = go.invoke(cli.app, ["ask", "What does the service cost?", "-f", "bill.pdf"])
    assert r.exit_code == 0, r.output
    assert "[page 2]\nSecond page." in ollama[-1].context and "180 euros" in ollama[-1].context
    assert ollama[-1].tier == Tier.private and ollama[-1].has_untrusted and "\f" not in ollama[-1].context


# In the index


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "mine").mkdir()
    return tmp_path / "mine"


def test_an_index_reads_each_pdf_once(folder, fake, conf):  # noqa: F811
    idx = Index(Session().store)
    (folder / "a.pdf").write_bytes(b"one")
    assert idx.update(folder)["indexed"] == 1 and idx.update(folder)["unchanged"] == 1
    assert len(fake) == 1
    (folder / "a.pdf").write_bytes(b"two")
    assert idx.update(folder)["indexed"] == 1 and len(fake) == 2
    assert idx.search(folder, "hedges") == [("a.pdf", 2, "second page about hedges")]


def test_pictures_wait_for_a_yes(folder, fake, conf):  # noqa: F811
    idx = Index(Session().store)
    for i in range(3):
        (folder / f"{i}.png").write_bytes(b"photo %d" % i)
    assert idx.update(folder)["pictures"] == 3 and fake == []
    assert idx.update(folder, pictures=True)["indexed"] == 3
    assert idx.update(folder) == {"indexed": 0, "unchanged": 3, "skipped": 0, "removed": 0, "pictures": 0}


def test_what_was_read_is_kept_when_a_long_index_is_stopped(folder, monkeypatch, conf):  # noqa: F811
    def read(data, name):
        if name.endswith("b.pdf"):
            raise KeyboardInterrupt
        return "giraffes"

    monkeypatch.setattr(reader, "read", read)
    for n in "abc":
        (folder / f"{n}.pdf").write_bytes(b"x")
    s = Session()
    with pytest.raises(KeyboardInterrupt):
        Index(s.store).update(folder)
    s.close()
    assert Index(Session().store).search(folder, "giraffes")


def test_a_page_is_called_a_page(folder, conf):  # noqa: F811
    assert (place("a.pdf", 2), place("a.md", 2), place("a.png", 1), place("mail from Mei", 0)) == (
        "a.pdf, page 2",
        "a.md:2",
        "a.png",
        "mail from Mei",
    )
    (folder / "bill.pdf").write_bytes(PDF)
    r = go.invoke(cli.app, ["index", str(folder)])
    assert r.exit_code == 0, r.output
    assert "bill.pdf, page 2" in go.invoke(cli.app, ["find", "hedge"]).output
    assert recall.passages(Session(), "hedge")[0][:2] == ("bill.pdf", 2)


def test_words_are_enough_while_ollama_is_closed(folder, conf):  # noqa: F811
    (folder / "bill.pdf").write_bytes(PDF)
    r = go.invoke(cli.app, ["index", str(folder)])
    assert r.exit_code == 0 and "stays by keyword" in r.output and "Ollama is not running" in r.output
    r = go.invoke(cli.app, ["docs", "hedge", "--in", str(folder), "--search"])
    assert r.exit_code == 0 and "bill.pdf, page 2" in r.output


# On the dashboard


async def upload(site, data, name="a.pdf", **h):
    return await site.client.post("/chat/read", content=data, headers={**site.good, "x-file-name": name, **h})


async def test_attach_a_pdf_in_chat(ollama, conf):  # noqa: F811
    site = Site()
    r = await upload(site, PDF, "my%20bill.pdf")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["name"] == "my bill.pdf" and "[page 2]\nSecond page." in got["text"]
    await site.send(prompt="cost?", files=[got])
    assert "180 euros" in ollama[-1].context


async def test_a_file_that_is_only_looked_at_is_kept_nowhere(conf, fake):  # noqa: F811
    s = Session()
    before = list(s.store.db.iterdump())
    await upload(Site(), b"secret words")
    assert list(s.store.db.iterdump()) == before


@pytest.mark.parametrize(
    "name,want",
    [("id_rsa.pdf", 422), ("a.txt", 422), ("", 422), ("a.exe", 422), ("%00.pdf", 200), ("../../x.pdf", 200)],
)
async def test_names_are_checked(conf, fake, name, want):  # noqa: F811
    r = await upload(Site(), b"x", name)
    assert r.status_code == want and (want == 200) == bool(fake)
    if want == 200:
        assert "/" not in r.json()["name"] and "\0" not in r.json()["name"]


async def test_a_locked_pdf_says_so_in_chat(conf, fake):  # noqa: F811
    r = await upload(Site(), b"locked")
    assert r.status_code == 422 and "password" in r.text


async def test_only_this_page_may_send_large_files(conf, fake):  # noqa: F811
    site = Site()
    big = b"0" * (guard.MAX_BODY + 1)
    assert (await upload(site, big)).status_code == 200
    assert (await site.post("/chat/send", content=big)).status_code == 413
    assert (await upload(site, b"0" * (reader.MAX_BYTES + 1))).status_code == 413
    for bad in ({"cookie": ""}, {"origin": "http://evil.example"}, {"x-csrf-token": "x"}):
        assert (await upload(site, b"x", **bad)).status_code in (401, 403)
    assert ORIGIN and json.dumps(fake).count("a.pdf") == 1
