"""The real dashboard in headless Chrome, with a fake model. Talks to Chrome over a pipe, so nothing is installed."""

import asyncio
import base64
import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from airouter import config, daemon, facts, secrets, session
from airouter.types import Decision, Request, Usage

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
pytestmark = pytest.mark.skipif(not Path(CHROME).exists(), reason="Chrome is not installed")


class Chrome:
    async def __aenter__(self):
        self.dir = tempfile.mkdtemp(prefix="hearth-chrome")
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        saved = {n: os.dup(n) if _open(n) else None for n in (3, 4)}
        in_r, out_w, self.w, r = (_high(x) for x in (in_r, out_w, in_w, out_r))
        os.dup2(in_r, 3)
        os.dup2(out_w, 4)
        args = ["--headless=new", "--remote-debugging-pipe", "--no-first-run", "--disable-background-networking"]
        args += ["--use-mock-keychain", "--window-size=1280,800", f"--user-data-dir={self.dir}", "about:blank"]
        null = asyncio.subprocess.DEVNULL
        self.p = await asyncio.create_subprocess_exec(CHROME, *args, stdout=null, stderr=null, pass_fds=(3, 4))
        for n, old in saved.items():
            if old is None:
                os.close(n)
            else:
                os.dup2(old, n)
                os.close(old)
        os.close(in_r)
        os.close(out_w)
        self.reader = asyncio.StreamReader(limit=50_000_000)
        loop = asyncio.get_running_loop()
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(self.reader), os.fdopen(r, "rb"))
        self.n, self.problems, self.requests = 0, [], []
        target = (await self.call("Target.createTarget", url="about:blank"))["targetId"]
        self.session = None
        self.session = (await self.call("Target.attachToTarget", targetId=target, flatten=True))["sessionId"]
        for d in ("Page", "Runtime", "Log", "Network"):
            await self.call(f"{d}.enable")
        return self

    async def __aexit__(self, *a):
        self.p.kill()
        await self.p.wait()
        os.close(self.w)
        shutil.rmtree(self.dir, ignore_errors=True)

    session = None

    async def call(self, method, **params):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params}
        if self.session:
            msg["sessionId"] = self.session
        os.write(self.w, json.dumps(msg).encode() + b"\0")
        while True:
            got = json.loads((await asyncio.wait_for(self.reader.readuntil(b"\0"), 20))[:-1])
            if got.get("id") == self.n:
                assert "error" not in got, got
                return got["result"]
            self.note(got)

    def note(self, e):
        m, p = e.get("method"), e.get("params", {})
        if m == "Runtime.exceptionThrown":
            self.problems.append(p["exceptionDetails"].get("exception", {}).get("description", "exception"))
        elif m == "Log.entryAdded" and p["entry"]["level"] == "error":
            self.problems.append(p["entry"]["text"])
        elif m == "Network.requestWillBeSent":
            self.requests.append(p["request"]["url"])

    async def js(self, code):
        r = await self.call("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        assert "exceptionDetails" not in r, r
        return r["result"].get("value")

    async def until(self, code, seconds=8):
        for _ in range(int(seconds / 0.05)):
            if await self.js(f"document.readyState === 'complete' && !!({code})"):
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"never true: {code}\n{await self.js('document.body.innerText')}\n{self.problems}")

    async def go(self, url):
        await self.call("Page.navigate", url=url)
        await self.until(
            f"location.href.startsWith({url.split('?')[0]!r}) || {'login' in url!r}".replace("True", "true").replace(
                "False", "false"
            )
        )

    async def shot(self, name):
        if folder := os.environ.get("HEARTH_SHOTS"):
            data = (await self.call("Page.captureScreenshot"))["data"]
            Path(folder, f"{name}.png").write_bytes(base64.b64decode(data))


def _open(n):
    try:
        os.fstat(n)
        return True
    except OSError:
        return False


def _high(fd):
    """Move a descriptor out of the way of 3 and 4."""
    import fcntl

    new = fcntl.fcntl(fd, fcntl.F_DUPFD, 20)
    os.close(fd)
    return new


async def test_dashboard_in_a_real_browser(isolated, monkeypatch, tmp_path):
    folder = Path(tempfile.mkdtemp(prefix="hearth", dir="/tmp"))
    monkeypatch.setenv("AIROUTER_DATA", str(folder))
    shutil.copytree(config.PROJECT_CONFIG, tmp_path / "conf")
    monkeypatch.setenv("AIROUTER_CONFIG", str(tmp_path / "conf"))

    async def installed(self):
        return {"qwen3.5:4b", "qwen3.5:2b"}

    async def stream(self, entry, req):
        for c in ("A **bold** answer", " <img src=x onerror=document.title='pwned'>", f" to {req.prompt}"):
            yield c
            await asyncio.sleep(0.02)
        yield Usage(tokens_in=9, tokens_out=9)

    async def add(s, req):  # Wikipedia is tested in test_facts.py
        assert facts.enabled(s) and req.tier == "public"
        return req, [
            facts.Page("Wikipedia: Sky <b>", "https://en.wikipedia.org/wiki/Sky"),
            facts.Page("Bad", "javascript:1"),
        ]

    monkeypatch.setattr(facts, "add", add)
    monkeypatch.setattr("airouter.session.OllamaProvider.installed", installed)
    monkeypatch.setattr("airouter.session.OllamaProvider.stream", stream)
    import socket

    web = socket.socket()
    web.bind(("127.0.0.1", 0))
    monkeypatch.setattr(daemon, "dashboard_port", lambda p: 1)
    d = daemon.Daemon(secrets.ensure_secret(daemon.TOKEN))
    run = asyncio.create_task(d.run(daemon.open_socket(daemon.socket_path()), web))
    try:
        while not d.login:
            await asyncio.sleep(0.05)
        base = f"http://127.0.0.1:{web.getsockname()[1]}"
        async with Chrome() as c:
            await c.go(d.login())
            await c.until("document.querySelector('.welcome')")  # the assistant, before anything is connected
            await c.js("document.querySelector('[hx-post=\"/today/sample\"]').click()")
            await c.until("document.querySelectorAll('.mail').length > 2")
            await c.js("document.querySelector('#find').click()")
            await c.js(
                "const w=document.querySelector('#palette-text'); w.value='why is the sky blue'; w.dispatchEvent(new Event('input'))"
            )
            await c.js("document.querySelector('#palette-list li').click()")
            await c.until("document.querySelector('#prompt')?.value === 'why is the sky blue'")
            await c.shot("chat-empty")
            shot = base64.b64encode((Path(__file__).parent / "files/shot.png").read_bytes()).decode()
            await c.js(  # a screenshot from the clipboard
                f"const b=Uint8Array.from(atob('{shot}'), (x) => x.charCodeAt(0)), d=new DataTransfer();"
                "d.items.add(new File([b], 'image.png', {type: 'image/png'}));"
                "document.querySelector('#prompt').dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true}))"
            )
            await c.until("document.querySelector('#files button')")
            assert "from image.png" in await c.js("document.querySelector('#flash').textContent")
            await c.shot("chat-attached")
            await c.js("document.querySelector('#files button').click()")
            await c.js(
                "const p=document.querySelector('#prompt'); p.value='hello there'; p.dispatchEvent(new Event('input'));"
                "p.dispatchEvent(new Event('input')); document.querySelector('#ask').requestSubmit()"
            )
            await c.until("document.querySelector('.reply .tools')")
            assert sum(u.endswith("/chat/warm") for u in c.requests) == 1  # once, not for each letter
            assert await c.js("document.querySelector('.reply .body strong').textContent") == "bold"
            assert not await c.js("document.querySelector('.reply img')") and "pwned" not in await c.js(
                "document.title"
            )
            assert await c.js("document.querySelector('#tier').disabled && location.search.startsWith('?c=')")
            await c.js("document.querySelector('.reply [data-do=why]').click()")
            await c.until("document.querySelector('#drawer table')")
            await c.shot("chat")
            await c.js("document.querySelector('.reply [data-do=check]').click()")  # by the other model, only now
            await c.until("document.querySelector('.checked[data-verdict]')")
            assert await c.js("document.querySelector('.checked strong').textContent") == "qwen3.5:2b is not sure"
            assert not await c.js("document.querySelector('.checked img')")
            assert await c.js("document.querySelector('#stop').hidden && !document.querySelector('#send').hidden")
            await c.js("document.querySelector('#drawer').hidden = true")
            await c.shot("checked")
            await c.js("document.querySelector('.reply [data-do=up]').click()")
            await c.until("document.querySelector('.reply [data-do=up]').getAttribute('aria-pressed') === 'true'")
            await c.js(
                "document.querySelector('#model').value='ollama/qwen3.5:2b'; document.querySelector('[data-do=compare]').click()"
            )
            await c.until("document.querySelectorAll('.pair .tools').length === 2")
            await c.shot("compare")
            for page in (
                "overview",
                "activity",
                "approvals",
                "models",
                "search",
                "jobs",
                "evals",
                "audit",
                "settings",
                "docs",
            ):
                await c.go(f"{base}/{page}")
                if page == "overview":
                    await c.until("document.querySelector('.health table')")
                assert await c.js("document.documentElement.scrollWidth <= innerWidth"), f"{page} scrolls sideways"
                await c.shot(page)
            await c.go(f"{base}/search")
            await c.js(
                "const w=document.querySelector('#prompt'); w.value='spring budg'; w.dispatchEvent(new Event('input'))"
            )
            await c.until("document.querySelectorAll('#found mark').length > 2")  # while typing, without a reload
            assert await c.js("document.querySelector('#prompt').value === 'spring budg' && !location.search")
            await c.shot("search-found")
            await c.js("document.querySelector('#ask-all').click()")
            await c.until("document.querySelector('#prompt')?.value === 'spring budg'")
            assert await c.js("document.querySelector('[name=folder]').value") == "@all"
            await c.go(base)
            assert not await c.js("document.querySelector('[name=folder] [value=\"@web\"]')")  # off until turned on
            await c.go(f"{base}/settings")
            await c.js("window.confirm = () => true; document.querySelector('[hx-post=\"/settings/web/on\"]').click()")
            await c.until("document.querySelector('[hx-post=\"/settings/web/off\"]')")
            await c.js("document.querySelector('[hx-post=\"/settings/web/off\"]').scrollIntoView()")
            await c.shot("settings-web")
            await c.go(base)
            await c.until("document.querySelector('#prompt')")
            await c.js(
                "const f=document.querySelector('[name=folder]'); f.value='@web'; f.dispatchEvent(new Event('change', {bubbles: true}))"
            )
            assert await c.js("document.querySelector('#tier').value") == "public"
            assert "also go to Wikipedia" in await c.js("document.querySelector('#tier-note').textContent")
            await c.shot("web-chosen")
            await c.js(
                "document.querySelector('#prompt').value='why is the sky blue'; document.querySelector('#ask').requestSubmit()"
            )
            await c.until("document.querySelector('.reply .sources a')")
            assert await c.js("document.querySelector('.sources').textContent") == "Sources: Wikipedia: Sky <b>, Bad"
            assert await c.js("[...document.querySelectorAll('.sources a')].map((a) => [a.href, a.rel, a.target])") == [
                ["https://en.wikipedia.org/wiki/Sky", "noopener noreferrer", "_blank"],
                ["", "", ""],
            ]
            assert "also go to Wikipedia" in await c.js(
                "document.querySelector('#tier-note').textContent"
            )  # still chosen
            await c.shot("web-answer")
            s = session.Session()  # notes from earlier chats
            for said, chat in (
                ("The chess club meets on Tuesdays in the old mill", "a" * 32),
                ("The chess club moved from Tuesdays to Thursdays <i>", "b" * 32),
            ):
                made = Decision(tier="private", task="chat", candidates=[])
                s.store.save_answer("ask", "ollama/x", Request(prompt=said, chat=chat, tier="private"), made, "Noted.")
            s.close()
            await c.go(base)
            await c.until("document.querySelector('#memory')?.checked")
            await c.js(
                "{const t=document.querySelector('#tier'); t.value='public'; t.dispatchEvent(new Event('change'))}"
            )
            assert not await c.js("document.querySelector('#memory').checked")  # a person has to say so for these
            await c.js(
                "{const t=document.querySelector('#tier'); t.value='private'; t.dispatchEvent(new Event('change'))}"
            )
            await c.js(
                "document.querySelector('#prompt').value='When does the chess club meet?'; document.querySelector('#ask').requestSubmit()"
            )
            await c.until("document.querySelectorAll('.memory li').length === 2")
            await c.js("document.querySelector('.memory').open = true")
            assert not await c.js("document.querySelector('.memory li i')")
            await c.shot("memory")
            await c.js("document.querySelector('.memory [data-do=pin]').click()")
            await c.until("document.querySelector('.memory [data-do=unpin]')")
            await c.js("document.querySelector('.memory [data-do=replaced]').click()")
            await c.until("!document.querySelector('.memory [data-do=replaced]')")
            await c.js("document.querySelectorAll('.memory [data-do=leave-out]')[1].click()")
            await c.until("document.querySelector('.memory')?.textContent.includes('1 held back')")  # the replaced one
            assert not await c.js("document.querySelector('.memory li')")
            await c.js("location.reload()")
            await c.until("document.querySelector('#forget') && document.querySelector('.memory')")
            await c.js("document.querySelector('.memory').open = true")
            await c.shot("memory-again")
            await c.js("window.confirm = () => true; document.querySelector('#forget').click()")
            await c.until("document.querySelector('#empty') && !location.search")
            await c.go(f"{base}/models")
            await c.js(
                "window.confirm = () => true; document.querySelector('form[hx-post=\"/models/disable\"] button').click()"
            )
            await c.until("!document.querySelector('#flash').hidden")
            assert "is off" in await c.js("document.querySelector('#flash').textContent")
            await c.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "dark"}])
            await c.go(f"{base}/overview")
            await c.until("document.querySelector('.health table')")
            await c.shot("overview-dark")
            assert c.problems == []
            assert all(u.startswith((base, "about:", "data:")) for u in c.requests), c.requests
    finally:
        d.stop.set()
        await asyncio.wait_for(run, 10)
        shutil.rmtree(folder)
