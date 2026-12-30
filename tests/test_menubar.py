"""The menu bar item and the shortcut. The last test runs the real app, on GitHub and with HEARTH_WINDOW=1."""

import asyncio
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from test_web import Site
from typer.testing import CliRunner

from airouter import cli, cli_service, config, daemon, menubar, secrets
from airouter.types import Usage

go = CliRunner()
SOURCE = menubar.SOURCE.read_text()
CODE = re.sub(r"//.*", "", SOURCE)


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """No test adds a login item or compiles unless it says so."""
    ran = []

    def launchctl(*args):
        ran.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(cli_service, "launchctl", launchctl)
    monkeypatch.setattr(menubar, "launch_agents", lambda: tmp_path / "agents")
    app = config.data_dir() / menubar.NAME
    monkeypatch.setattr(menubar, "build", lambda: app.mkdir(parents=True, exist_ok=True) or app)
    return ran


def agent(tmp_path):
    return plistlib.loads((tmp_path / "agents/com.hearth.menu.plist").read_bytes())


# The shortcut


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("control+command+h", (4, 0x1100, "⌃⌘H")),
        ("Cmd + Ctrl + H", (4, 0x1100, "⌃⌘H")),
        ("option+space", (49, 0x800, "⌥Space")),
        ("shift+command+space", (49, 0x300, "⇧⌘Space")),
        ("control+option+1", (18, 0x1800, "⌃⌥1")),
        ("control+f5", (96, 0x1000, "⌃F5")),
    ],
)
def test_shortcut(text, want):
    assert menubar.shortcut(text) == want


@pytest.mark.parametrize(
    "text",
    ["h", "shift+h", "command+c", "command+q", "option+e", "control+c", "shift+option+a", "command+space", "space", "", "+",
     "control+command", "control+command+hh", "control+command+h+j", "hyper+h", "control+command+é", "command+command+h"],
)  # fmt: skip
def test_a_key_that_other_apps_need_is_refused(text):
    with pytest.raises(ValueError, match=r"."):
        menubar.shortcut(text)


# On and off


def test_nothing_happens_without_a_yes(mac, monkeypatch, tmp_path):
    monkeypatch.setattr(menubar, "build", lambda: pytest.fail("built something"))
    r = go.invoke(cli.app, ["menu", "on"])  # no terminal, so no yes
    assert r.exit_code == 1 and not mac and not (tmp_path / "agents").exists()


def test_on_tells_what_it_adds(mac, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr("airouter.cli_menu.confirm", lambda t: asked.append(t) or True)
    r = go.invoke(cli.app, ["menu", "on"])
    assert r.exit_code == 0 and "⌃⌘H" in r.output
    assert "login item" in asked[0] and "⌃⌘H" in asked[0] and "no permission" in asked[0]
    assert [a[0] for a in mac] == ["bootout", "bootstrap"]
    p = agent(tmp_path)
    app = config.data_dir() / "Hearth.app/Contents/MacOS/Hearth"
    assert p["ProgramArguments"] == [str(app), "4", str(0x1100), "⌃⌘H", sys.executable, "-m", "airouter"]
    assert p["KeepAlive"] == {"SuccessfulExit": False} and p["RunAtLoad"]
    assert p["EnvironmentVariables"]["AIROUTER_DATA"] == str(config.data_dir())


def test_the_key_can_be_changed_and_is_kept(mac, monkeypatch, tmp_path):
    monkeypatch.setattr("airouter.cli_menu.confirm", lambda t: True)
    go.invoke(cli.app, ["menu", "on", "--key", "option+space"])
    go.invoke(cli.app, ["menu", "on"])  # after an update, say
    assert agent(tmp_path)["ProgramArguments"][1:4] == ["49", "2048", "⌥Space"]
    r = go.invoke(cli.app, ["menu", "on", "--key", "command+c"])
    assert r.exit_code == 2 and agent(tmp_path)["ProgramArguments"][3] == "⌥Space"


def test_off_leaves_nothing(mac, monkeypatch, tmp_path):
    monkeypatch.setattr("airouter.cli_menu.confirm", lambda t: True)
    go.invoke(cli.app, ["menu", "on"])
    assert "on, ⌃⌘H" in go.invoke(cli.app, ["menu"]).output
    r = go.invoke(cli.app, ["menu", "off"])
    assert (
        r.exit_code == 0
        and not list((tmp_path / "agents").iterdir())
        and not (config.data_dir() / "Hearth.app").exists()
    )
    assert mac[-1][0] == "bootout" and go.invoke(cli.app, ["menu"]).output.startswith("off")


def test_uninstall_removes_it_too(mac, monkeypatch, tmp_path):
    monkeypatch.setattr("airouter.cli_menu.confirm", lambda t: True)
    monkeypatch.setattr("airouter.cli_setup.service.agent_path", lambda: tmp_path / "none.plist")
    go.invoke(cli.app, ["menu", "on"])
    monkeypatch.setattr("airouter.cli_setup.confirm", lambda t: "login item" in t.lower(), raising=False)
    go.invoke(cli.app, ["uninstall"])
    assert not (tmp_path / "agents/com.hearth.menu.plist").exists()


def test_a_refused_login_item_is_not_left_behind(mac, monkeypatch, tmp_path):
    monkeypatch.setattr("airouter.cli_menu.confirm", lambda t: True)
    monkeypatch.setattr(cli_service, "launchctl", lambda *a: subprocess.CompletedProcess(a, 5, "", "no"))
    monkeypatch.setattr(cli_service.time, "sleep", lambda s: None)
    r = go.invoke(cli.app, ["menu", "on"])
    assert r.exit_code == 1 and not list((tmp_path / "agents").iterdir())


def test_without_the_compiler_no_apple_window_pops_up(monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(str(args[0]))
        return subprocess.CompletedProcess(args, 2, "", "")

    monkeypatch.setattr(menubar.subprocess, "run", run)
    with pytest.raises(menubar.MenuError, match="xcode-select --install"):
        menubar.build()
    assert calls == ["/usr/bin/xcode-select"]


# What the app may do


def test_the_app_can_not_watch_keys_or_other_apps():
    for word in ("addGlobalMonitor", "addLocalMonitor", "CGEvent", "AXIsProcess", "AXUIElement", "IOHID", "NSPasteboard", "CGWindow",
                 "ScreenCapture", "NSAppleScript", "URLSession", "NSEvent.keyEvent", "/bin/sh", "system("):  # fmt: skip
        assert word not in CODE, word
    assert CODE.count("RegisterEventHotKey(") == 1 and CODE.count("Process()") == 1
    assert '["dashboard", "--link"]' in CODE  # the only words that it adds to Hearth's own command
    assert ".nonPersistent()" in CODE and "isInspectable" not in CODE


def test_the_login_item_holds_no_secret(mac, monkeypatch, tmp_path, isolated):
    monkeypatch.setattr("airouter.cli_menu.confirm", lambda t: True)
    isolated[daemon.TOKEN] = "topsecret"
    go.invoke(cli.app, ["menu", "on"])
    p = tmp_path / "agents/com.hearth.menu.plist"
    assert b"topsecret" not in p.read_bytes() and p.stat().st_mode & 0o077 == 0


# The page


async def test_the_small_page(isolated):
    site = Site()
    r = await site.get("/quick")
    assert r.status_code == 200 and 'class="quick"' in r.text and 'id="prompt"' in r.text
    assert 'class="quick"' not in (await site.get("/")).text
    assert (await site.client.get("/quick")).status_code == 401  # the same guard as every page


async def test_a_login_link_leads_only_to_pages_of_hearth(isolated):
    for go_to, want in (("quick", "/quick"), ("", "/today"), ("//evil.example", "/today"), ("/audit", "/today")):
        site = Site()
        code = site.auth.link().split("code=")[1]
        r = await site.client.get("/login", params={"code": code, "go": go_to})
        assert (r.status_code, r.headers["location"]) == (303, want)


# The real thing


WINDOW = bool(os.environ.get("CI") or os.environ.get("HEARTH_WINDOW"))  # it takes the keyboard for a moment


def test_the_app_compiles_and_starts_nothing_by_itself(isolated, tmp_path):
    main, swiftc = tmp_path / "main.swift", None
    if WINDOW:  # at the same time, since compiling is the slow part
        extra = (Path(__file__).parent / "menubar_test.swift").read_text()
        assert SOURCE.endswith("app.run()\n")
        main.write_text(
            SOURCE.removesuffix("app.run()\n") + extra + "\nMainActor.assumeIsolated { startTest() }\napp.run()\n"
        )
        swiftc = subprocess.Popen(["/usr/bin/swiftc", "-Onone", "-o", tmp_path / "Test", main])
    app = menubar.build()
    exe = app / "Contents/MacOS/Hearth"
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == "com.hearth.menu" and info["LSUIElement"] is True
    assert not [k for k in info if k.endswith("UsageDescription")]  # it asks for nothing
    signed = subprocess.run(
        ["/usr/bin/codesign", "-dv", "--entitlements", "-", app], capture_output=True, text=True, check=True
    )
    assert "runtime" in signed.stderr and "<key>" not in signed.stdout  # hardened, and no entitlement
    for args in (
        [],
        ["4", "256", "x"],
        ["4", "0", "x", "/bin/echo"],
        ["a", "256", "x", "/bin/echo"],
        ["4", "256", "x", "echo"],
    ):
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=10, check=False)
        assert r.returncode == 0 and "ask menu on" in r.stderr, args
    before = exe.stat().st_mtime_ns
    assert menubar.build() == app and exe.stat().st_mtime_ns == before  # not compiled again
    if swiftc:
        assert swiftc.wait(120) == 0
        asyncio.run(window(tmp_path / "Test"))


async def window(exe):
    """Press the key, type a question, and try to get out of the page."""
    folder = Path(tempfile.mkdtemp(prefix="hearth", dir="/tmp"))
    old = os.environ["AIROUTER_DATA"]
    os.environ["AIROUTER_DATA"] = str(folder)
    m = pytest.MonkeyPatch()

    async def installed(self):
        return {"qwen3.5:4b", "qwen3.5:2b"}

    async def stream(self, entry, req):
        yield f"You said {req.prompt}. [a page](https://example.com/x)"
        yield Usage(tokens_in=9, tokens_out=9)

    m.setattr("airouter.session.OllamaProvider.installed", installed)
    m.setattr("airouter.session.OllamaProvider.stream", stream)
    m.setattr(daemon, "dashboard_port", lambda p: 1)
    web = socket.socket()
    web.bind(("127.0.0.1", 0))
    d = daemon.Daemon(secrets.ensure_secret(daemon.TOKEN))
    run = asyncio.create_task(d.run(daemon.open_socket(daemon.socket_path()), web))
    try:
        while not d.login:
            await asyncio.sleep(0.02)
        (folder / "link").write_text(d.login())
        (folder / "hearth.sh").write_text(f'echo "$@" >> {folder}/args; cat {folder}/link\n')
        p = await asyncio.create_subprocess_exec(
            exe,
            "4",
            str(0x1100),
            "⌃⌘H",
            "/bin/sh",
            str(folder / "hearth.sh"),
            stdout=asyncio.subprocess.PIPE,
            env={**os.environ, "HEARTH_ARGS": str(folder / "args")},
        )
        out, _ = await asyncio.wait_for(p.communicate(), 60)
        got = dict(json.loads(line) for line in out.decode().splitlines())
        print(json.dumps(got, indent=1))
        assert got.pop("error", None) is None
        assert (folder / "args").read_text() == "dashboard --link\n" * 2  # at first, and after it was stopped
        assert got["registered"] and got["focused"] and got["path"] == "/quick"
        assert got["typed"] == "hi" and got["selected"] == "hi" and "You said hi" in got["answer"]
        assert got["outside"] == ["https://example.com/x"]  # by a click only, and in the browser of the person
        assert got["still"] == "/quick" and got["frames"] == 0
        assert got["links while it runs"] == 1 and got["starts it again"]
        assert got["asks first"]  # OK is yes, Cancel is no
        assert got["fits"] and got["new"] == "/quick"
        assert got["escape hides"] and got["comes back"] and got["same page"] and got["key hides"] and got["let go"]
    finally:
        d.stop.set()
        await run
        m.undo()
        os.environ["AIROUTER_DATA"] = old
        shutil.rmtree(folder, ignore_errors=True)
