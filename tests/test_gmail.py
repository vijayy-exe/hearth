"""Mail straight from Gmail: read only, to one server, with a password that stays in the Keychain."""

import asyncio
import base64
import imaplib
import re
import socketserver
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest
from test_web import Site, conf, ollama  # noqa: F401
from typer.testing import CliRunner

from airouter import cli, cli_setup, config, session
from airouter.assistant import connect, desk, gmail, think, tick, write
from airouter.session import Session
from airouter.store import backup

go = CliRunner()
PASSWORD = "abcd" * 4  # made up
READS = {"CAPABILITY", "LOGIN", "LIST", "EXAMINE", "UID", "LOGOUT", "NOOP"}


def letter(subject, sender="Priya Nair <priya@example.com>", text="Can you call me?", html="", **headers):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = sender, "me@example.com", subject, f"<{len(subject)}@x>"
    for k, v in headers.items():
        m[k.replace("_", "-")] = v
    if text:
        m.set_content(text)
    if html:
        (m.add_alternative if text else m.set_content)(html, subtype="html")
    return m.as_bytes()


class Fake(socketserver.ThreadingTCPServer):
    """Speaks enough IMAP. Anything that is not a read is refused and remembered."""

    allow_reuse_address = daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Session_)
        self.box = {"INBOX": {}, '"[Gmail]/Gesendet"': {}}
        self.said, self.bad, self.password, self.delay, self.drop = [], [], PASSWORD, 0, ""
        threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True).start()

    def put(self, box, uid, raw, days=0.0, flags=""):
        self.box[box][uid] = (raw, datetime.now().astimezone() - timedelta(days=days), flags)


class Session_(socketserver.StreamRequestHandler):
    def say(self, x):
        self.wfile.write(x if isinstance(x, bytes) else (x + "\r\n").encode())

    def handle(self):
        s, box = self.server, {}
        self.say("* OK ready")
        while line := self.rfile.readline().decode().rstrip("\r\n"):
            tag, verb, rest = (line + " ").split(" ", 2)
            s.said.append(f"{verb} {rest}".strip())
            if s.drop and s.drop in line:
                return  # the connection is gone
            peek = verb != "UID" or rest.startswith("SEARCH") or not re.search(r"BODY\[|RFC822|STORE|COPY|MOVE", rest)
            if verb not in READS or not peek:
                s.bad.append(line)
                self.say(f"{tag} NO refused")
                continue
            if verb == "LOGIN" and rest.split()[-1].strip('"') != s.password:
                self.say(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)")
                continue
            if verb == "CAPABILITY":
                self.say("* CAPABILITY IMAP4rev1 X-GM-EXT-1")
            elif verb == "LIST":
                self.say('* LIST (\\HasNoChildren) "/" "INBOX"')
                self.say('* LIST (\\HasNoChildren \\Sent) "/" "[Gmail]/Gesendet"')
            elif verb == "EXAMINE":
                box = s.box[rest.strip()]
                self.say(f"* {len(box)} EXISTS")
            elif rest.startswith("SEARCH"):
                since = datetime.strptime(rest.split()[-1], "%d-%b-%Y").date()
                self.say("* SEARCH " + " ".join(str(u) for u, m in box.items() if m[1].date() >= since))
            elif rest.startswith("FETCH"):
                time.sleep(s.delay)
                for n, u in enumerate(int(x) for x in rest.split()[1].split(",")):
                    raw, when, flags = box[u]
                    head = f"* {n + 1} FETCH (X-GM-MSGID {5000 + u} UID {u}"
                    if "FLAGS" in rest:
                        self.say(f'{head} FLAGS ({flags}) INTERNALDATE "{when:%d-%b-%Y %H:%M:%S %z}")')
                        continue
                    if "HEADER" in rest:
                        raw = raw.split(b"\n\n")[0] + b"\n\n"
                    size = re.search(r"<0\.(\d+)>", rest)
                    raw = raw[: int(size[1])] if size else raw
                    self.say(f"{head} BODY[] {{{len(raw)}}}\r\n".encode() + raw + b")\r\n")
            self.say(f"{tag} OK done")


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(gmail, "server", lambda: imaplib.IMAP4("127.0.0.1", f.server_address[1], 5))
    yield f
    f.shutdown()
    f.server_close()
    assert not f.bad, f.bad  # whatever a test does, nothing but reading was asked


@pytest.fixture
def on(conf, isolated, fake):  # noqa: F811
    """A person who has connected Gmail, and nothing else."""
    isolated[gmail.LOGIN] = f"me@example.com {PASSWORD}"
    off = {"assistant.calendar": False, "assistant.reminders": False}
    config.set_policy(conf / "policy.toml", {"assistant.enabled": True, "assistant.gmail": True} | off)
    return fake


def kept():
    s = Session()
    d = desk.Desk(s)
    try:
        return {m.subject: m for m in d.every_mail()}, d.get("problems")
    finally:
        d.close()
        s.close()


def test_mail_comes_straight_from_gmail_and_is_understood(on):
    on.put("INBOX", 1, letter("Too old"), days=40)
    on.put(
        "INBOX",
        2,
        letter("Größe?", "=?utf-8?q?J=C3=B6rg?= <joerg@example.com>", "Paßt das? Kannst du?"),
        2,
        "\\Flagged",
    )
    on.put("INBOX", 3, letter("Sale", "Shop <hi@shop.example>", "", "<style>x{}</style><p>Half&nbsp;price</p><script>bad()</script>",
                              List_Unsubscribe="<https://shop.example>"), 1, "\\Seen")  # fmt: skip
    on.put("INBOX", 4, letter("Trick", Reply_To="thief@evil.example"), 0.1, "\\Answered")
    on.put('"[Gmail]/Gesendet"', 9, letter("Plan", "Me <me@example.com>", "Could you check?"), 4, "\\Seen")
    assert desk.refresh(Session()) == ""
    got, problems = kept()
    assert set(got) == {"Größe?", "Sale", "Trick", "Plan"} and problems == {}
    a = got["Größe?"]
    assert (a.name, a.address, a.read, a.flagged) == (
        "Jörg",
        "joerg@example.com",
        False,
        True,
    ) and "Paßt das?" in a.text
    assert abs(a.ts - (time.time() - 2 * 86400)) < 5
    assert got["Sale"].bulk and "Half price" in got["Sale"].text
    assert "bad" not in got["Sale"].text and "x{" not in got["Sale"].text
    assert got["Trick"].replied and think.careful(got["Trick"])
    assert got["Plan"].sent and got["Plan"].to == ["me@example.com"] and not got["Trick"].sent


def test_later_reads_ask_only_for_what_is_new(on):
    for i in range(1, 121):
        on.put("INBOX", i, letter(f"M{i} hello"), days=i / 20)
    desk.refresh(Session())
    assert len(kept()[0]) == 120  # more than the Mail app could give in time
    on.said.clear()
    raw, when, _ = on.box["INBOX"][5]
    on.box["INBOX"][5] = (raw, when, "\\Seen")
    del on.box["INBOX"][7]
    on.put("INBOX", 200, letter("New one"))
    desk.refresh(Session())
    got, _ = kept()
    assert "New one" in got and "M7 hello" not in got and got["M5 hello"].read and got["M5 hello"].text
    bodies = [x for x in on.said if "BODY" in x]
    assert bodies and all(x.split()[2] == "200" for x in bodies)


def test_a_slow_read_shows_the_mails_first_and_goes_on_later(on, monkeypatch):
    for i in range(1, 61):
        on.put("INBOX", i, letter(f"M{i} hello"), days=i / 20)
    seen = []
    login = ("me@example.com", PASSWORD)
    got = gmail.read(login, 14, set(), lambda part: seen.append(part))
    assert got["whole"] and len(seen[0]["items"]) == 60 and seen[0]["items"][0]["text"] is None
    monkeypatch.setattr(gmail, "SECONDS", -1)
    desk.refresh(Session())
    some, _ = kept()
    assert len(some) == 60 and not any(m.text for m in some.values())
    monkeypatch.setattr(gmail, "SECONDS", 60)
    desk.refresh(Session())
    assert all(m.text for m in kept()[0].values())


def test_strange_mail_does_not_stop_the_read(on):
    big = letter("Big", text="Hello there.\n" + "x" * 300_000)
    photo = letter("Photo", text="").replace(b"\n\n", b"\nContent-Type: image/png\n\n") + base64.b64encode(b"x" * 999)
    broken = b"From: =?bad?z?!!?= <a@b.example>\nSubject: Odd\nContent-Type: text/plain; charset=nope\n\n\xff\xfe hi"
    for i, raw in enumerate((big, photo, broken, b"", letter("Fine")), 1):
        on.put("INBOX", i, raw)
    assert desk.refresh(Session()) == ""
    got, _ = kept()
    assert got["Big"].text.startswith("Hello there.") and "hi" in got["Odd"].text and got["Fine"].text
    assert got["Photo"].text == ""
    on.said.clear()
    desk.refresh(Session())
    assert not any("BODY" in x for x in on.said)  # a mail without words is not asked for again and again


def test_a_refused_password_is_not_tried_again_by_itself(on):
    on.put("INBOX", 1, letter("Kept"))
    desk.refresh(Session())
    on.password = "changed"
    desk.refresh(Session())
    got, problems = kept()
    assert "Kept" in got and "ask gmail on" in problems["mail"] and PASSWORD not in str(problems)
    on.said.clear()
    tick(datetime.now() + timedelta(hours=1))
    desk.refresh(Session())
    assert not on.said  # many wrong tries can lock an account
    on.password = PASSWORD
    desk.refresh(Session(), ask=True)
    assert on.said and kept()[1] == {}


def test_no_connection_keeps_the_last_copy(on, monkeypatch):
    on.put("INBOX", 1, letter("Kept"))
    desk.refresh(Session())
    monkeypatch.setattr(gmail, "server", lambda: (_ for _ in ()).throw(OSError("me@example.com unreachable")))
    desk.refresh(Session())
    got, problems = kept()
    assert "Kept" in got and "could not be reached" in problems["mail"] and "me@example" not in str(problems)


def test_calendar_still_comes_from_the_mac_and_mail_does_not(on, conf, monkeypatch):  # noqa: F811
    config.set_policy(conf / "policy.toml", {"assistant.calendar": True})
    on.put("INBOX", 1, letter("Hi"))
    jobs = []

    def run(job, timeout=0, live=None):
        jobs.append(job)
        if len(jobs) == 2:
            raise connect.HelperError("the helper app gave no answer")
        return {"calendar": {"state": "denied"}}

    monkeypatch.setattr(connect, "run", run)
    desk.refresh(Session())
    got, problems = kept()
    assert "Hi" in got and set(problems) == {"calendar"} and jobs[0]["calendar"] and not jobs[0]["mail"]
    desk.refresh(Session())
    got, problems = kept()
    assert "Hi" in got and "gave no answer" in str(problems) and "mail" not in problems


def test_only_googles_server_over_a_checked_connection():
    src = Path(gmail.__file__).read_text()
    assert gmail.HOST == "imap.gmail.com" and "create_default_context" in src and "IMAP4_SSL(HOST" in src
    for word in ("STORE", "APPEND", "EXPUNGE", "COPY", "MOVE", "smtplib", "CERT_NONE", "check_hostname"):
        assert word not in src, word


def test_setup_saves_the_password_only_in_the_keychain_and_off_removes_it(conf, isolated, fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr("airouter.cli_assistant.confirm", lambda t: True)
    fake.put("INBOX", 1, letter("Hi"))
    typed = "me@example.com\n" + " ".join(["abcd"] * 4) + "\n"  # Google shows it in groups of four
    fake.password = "other"
    r = go.invoke(cli.app, ["gmail", "on"], input=typed)
    assert r.exit_code == 1 and "did not accept" in r.output and not isolated and PASSWORD not in r.output
    fake.password = PASSWORD
    r = go.invoke(cli.app, ["gmail", "on"], input=typed)
    assert r.exit_code == 0 and "1 mails" in r.output and PASSWORD not in r.output, r.output
    text = (conf / "policy.toml").read_text()
    assert isolated[gmail.LOGIN] == f"me@example.com {PASSWORD}" and "me@example" not in text and PASSWORD not in text
    cfg = config.load_policy(conf)["assistant"]
    assert cfg["enabled"] and cfg["gmail"] and not cfg["calendar"]  # a yes to Gmail is not a yes to the calendar
    assert "straight from Gmail" in go.invoke(cli.app, ["gmail"]).output
    assert go.invoke(cli.app, ["gmail", "off"]).exit_code == 0
    assert not isolated and not config.load_policy(conf)["assistant"]["gmail"] and not kept()[0]
    assert gmail.LOGIN in cli_setup.SECRETS  # uninstall deletes it too


def test_disconnecting_the_assistant_forgets_the_password(on, isolated):
    assert go.invoke(cli.app, ["assistant", "off"]).exit_code == 0
    assert gmail.LOGIN not in isolated and not (config.data_dir() / "desk.db").exists()


@pytest.mark.parametrize("address", ["me@example.com LOGOUT", "me", 'a"b@example.com', "ü@example.com", ""])
def test_an_address_cannot_carry_a_command(address, conf, isolated, fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr("airouter.cli_assistant.confirm", lambda t: True)
    r = go.invoke(cli.app, ["gmail", "on"], input=f"{address}\n{PASSWORD}\n")
    assert r.exit_code == 1 and not fake.said and not isolated
    with pytest.raises(gmail.GmailError):  # also when it did not come from the command
        gmail.sign_in((address, PASSWORD))
    isolated[gmail.LOGIN] = f"{address} {PASSWORD}"
    assert not fake.said and not gmail.saved()


async def test_the_page_shows_gmail_and_opens_the_original_there(on, ollama):  # noqa: F811
    on.put("INBOX", 1, letter("Lunch?"))
    site = Site()
    await site.post("/today/refresh")
    for _ in range(100):
        page = (await site.get("/today")).text
        if "Read again" in page:
            break
        await asyncio.sleep(0.02)
    assert "Lunch?" in page and f"https://mail.google.com/mail/#all/{5001:x}" in page
    m = next(iter(kept()[0].values()))
    assert write.message_link(m).startswith("https://mail.google.com/")
    assert "ask gmail" in (await site.get("/settings")).text


@pytest.mark.parametrize("where", ["LOGIN", "LIST", "EXAMINE", "SEARCH", "INTERNALDATE", "HEADER.FIELDS"])
def test_a_connection_that_drops_loses_nothing(where, on):
    on.put("INBOX", 1, letter("Kept"))
    desk.refresh(Session())
    on.put("INBOX", 2, letter("Newer"))
    on.drop = where
    desk.refresh(Session())
    got, problems = kept()
    assert set(got) == {"Kept"} and got["Kept"].text and "could not be reached" in problems["mail"]
    on.drop = ""
    tick(datetime.now())  # not blocked, as it would be after a refused password
    desk.refresh(Session())
    assert set(kept()[0]) == {"Kept", "Newer"} and kept()[1] == {}


def test_a_drop_while_texts_are_read_keeps_the_list(on):
    on.put("INBOX", 1, letter("Hi"))
    on.drop = "BODY.PEEK[]"
    desk.refresh(Session())
    got, problems = kept()
    assert got["Hi"].text == "" and problems == {}
    on.drop = ""
    desk.refresh(Session())
    assert kept()[0]["Hi"].text


def test_changing_between_gmail_and_the_mail_app_mixes_nothing(on, conf, monkeypatch):  # noqa: F811
    on.put("INBOX", 1, letter("From Gmail"))
    apple = {"id": "1", "box": "inbox0", "ts": time.time(), "address": "a@example.com", "subject": "From the app"}
    state = {"mail": {"state": "ok", "whole": False, "items": [apple | {"text": "Hi"}]}}
    monkeypatch.setattr(connect, "run", lambda job, timeout=0, live=None: state)
    for gmail_on, want in ((True, "From Gmail"), (False, "From the app"), (True, "From Gmail")):
        config.set_policy(conf / "policy.toml", {"assistant.gmail": gmail_on})
        desk.refresh(Session())
        assert set(kept()[0]) == {want}


def test_without_a_saved_password_nothing_is_contacted(on, isolated):
    isolated.clear()
    desk.refresh(Session())
    assert not on.said and "ask gmail on" in kept()[1]["mail"]


HOSTILE = [
    letter("a", "\"boss@example.com\" <thief@evil.example>"),
    letter("=?utf-8?b?PHNjcmlwdD5hbGVydCg5KTwvc2NyaXB0Pg==?=", "x <x@evil.example>"),
    letter("html", "x <x@evil.example>", "", "<img src=http://evil.example/p.gif><a href=http://evil.example>Can you?</a>" + "<b" * 9000),
    b"From: a@b.example, c@d.example\nSubject: " + b"x" * 60_000 + b"\n\nCan you?",
    b"Subject: * 1 FETCH (UID 1 FLAGS (\\Flagged))\nFrom: a@b.example\n\n)\r\na1 OK done\r\nCan you?",
    b"From: \0\x1b[2J <a@b.example>\nContent-Type: multipart/mixed; boundary=x\n\n" + b"--x\nContent-Type: multipart/mixed; boundary=x\n\n" * 300,
    b"\n\n",
]  # fmt: skip


async def test_hostile_mail_stays_text(on, ollama):  # noqa: F811
    for i, raw in enumerate(HOSTILE, 1):
        on.put("INBOX", i, raw)
    began = time.time()
    desk.refresh(Session())
    s = Session()
    d = desk.Desk(s)
    mails = d.every_mail()
    d.close()
    s.close()
    assert len(mails) == len(HOSTILE) and not any(m.flagged for m in mails) and time.time() - began < 10
    first = next(m for m in mails if m.subject == "a")
    assert first.address == "thief@evil.example" and "boss@example.com" in think.careful(first)
    page = (await Site().get("/today")).text
    assert "<script>alert" not in page and "http://evil.example/p.gif" not in page and 'href="http://evil' not in page


async def test_mail_from_gmail_is_only_read_by_models_on_this_mac(on, ollama):  # noqa: F811
    on.put("INBOX", 1, letter("Invoice", text="The invoice total is 4200."))
    desk.refresh(Session())
    site = Site()
    await site.send(prompt="how much is the invoice?", folder="@desk")
    assert "4200" in ollama[-1].context
    n = len(ollama)
    assert "private" in str(await site.send(prompt="invoice?", folder="@desk", tier="public")) and len(ollama) == n


def test_password_and_mail_leave_no_trace(on, conf, tmp_path, caplog, capfd):  # noqa: F811
    caplog.set_level(0)
    on.put("INBOX", 1, letter("Hi", text="a very private sentence"))
    desk.refresh(Session())
    on.password = "x"
    desk.refresh(Session())
    on.password, on.drop = PASSWORD, "SEARCH"
    desk.refresh(Session(), ask=True)
    s = Session()
    backup.daily(s.store, tmp_path / "backups", None, force=True)
    s.close()
    said = caplog.text + "".join(capfd.readouterr())
    files = [p for d in (config.data_dir(), conf, tmp_path / "backups") for p in d.rglob("*") if p.is_file()]
    assert any(p.parent.name == "backups" for p in files)
    for secret in (PASSWORD, "me@example.com", "a very private sentence"):
        assert secret not in said
        for p in files:
            if secret.encode() in p.read_bytes():
                assert p.name.startswith("desk.db") and secret != PASSWORD, p  # the copy of the mail itself
    assert (config.data_dir() / "desk.db").stat().st_mode & 0o077 == 0
    assert not session.app.pretty_exceptions_show_locals  # a crash report would show what is being typed


def test_a_busy_inbox_is_read_for_all_of_its_days(on):
    for n in range(1, 701):  # more than 300, the oldest were once left out without a word
        on.put("INBOX", n, letter(f"Mail {n}"), days=13.5 - n / 60)
    assert desk.refresh(Session()) == ""
    mails, problems = kept()
    assert len(mails) == 700 and not problems
    assert all(m.text for m in mails.values())
    lists = [x.split()[2].count(",") + 1 for x in on.said if x.startswith("UID FETCH")]
    assert max(lists) <= 300  # a server may refuse a very long line
