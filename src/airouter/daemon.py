"""Background process on a Unix socket. It answers questions, runs the job queue and makes backups.

It has no operation that writes files, runs commands or approves anything.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import fcntl
import hashlib
import hmac
import json
import logging
import logging.handlers
import os
import socket
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import typer

from . import jobs, secrets
from .config import find_config_dir
from .providers.base import ProviderError
from .session import Session, data_dir
from .store import backup
from .types import Request

TOKEN = "HEARTH_DAEMON_TOKEN"
LABEL = "com.hearth.agent"
IDLE = 900.0
TICK = 20.0
LINE = 4_000_000
log = logging.getLogger("hearth")


def socket_path() -> Path:
    return data_dir() / "hearth.sock"


def code_id() -> str:
    """Changes when Hearth's code or its config folder does, so an old daemon is never used by newer code."""
    h = hashlib.sha256(str(find_config_dir()).encode())
    for p in sorted(q for q in Path(__file__).parent.rglob("*") if q.suffix in (".py", ".html", ".css", ".js", ".svg")):
        st = p.stat()
        h.update(f"{p}{st.st_mtime_ns}{st.st_size}".encode())
    return h.hexdigest()[:16]


class PrivateLog(logging.handlers.RotatingFileHandler):
    def _open(self):
        old = os.umask(0o077)  # also applies to the file made after each rotation
        try:
            return super()._open()
        finally:
            os.umask(old)


def setup_log() -> Path:
    """One megabyte a file, three old files. Questions and answers are never logged."""
    folder = data_dir() / "logs"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / "daemon.log"
    if not any(isinstance(h, PrivateLog) for h in log.handlers):
        handler = PrivateLog(path, maxBytes=1_000_000, backupCount=3)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
    return path


def launchd_socket(name: bytes) -> socket.socket | None:
    """A socket launchd opened for us, when it started us."""
    try:
        activate = ctypes.CDLL(None).launch_activate_socket
    except (AttributeError, OSError):
        return None
    fds, n = ctypes.POINTER(ctypes.c_int)(), ctypes.c_size_t()
    if activate(name, ctypes.byref(fds), ctypes.byref(n)) != 0 or n.value < 1:
        return None
    return socket.socket(fileno=fds[0])


def open_socket(path: Path) -> socket.socket:
    if len(str(path).encode()) > 100:
        raise OSError(f"the socket path is too long: {path}")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.unlink(missing_ok=True)  # we hold the lock, so whoever made it is gone
    s = socket.socket(socket.AF_UNIX)
    old = os.umask(0o177)
    try:
        s.bind(str(path))
    finally:
        os.umask(old)
    s.listen(16)
    return s


class Daemon:
    def __init__(self, token: str, idle: float = IDLE, tick: float = TICK):
        self.token, self.idle, self.tick = token, idle, tick
        self.code, self.started = code_id(), time.time()
        self.last_use, self.active = time.time(), 0
        self.stop = asyncio.Event()
        self.served = 0
        self.awake = False  # a reminder or the brief is due soon
        self.extra: dict[str, object] = {}  # added to health by the dashboard
        self.login: Callable[[], str] | None = None  # makes a one time dashboard link

    def health(self) -> dict:
        s = Session()
        try:
            counts = dict(s.store.db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
        finally:
            s.close()
        kept = backup.listing(s.backup_dir)
        return {
            "ok": True,
            "pid": os.getpid(),
            "uptime": round(time.time() - self.started),
            "served": self.served,
            "active": self.active,
            "jobs": counts,
            "last_backup": kept[0].stat().st_mtime if kept else None,
            **self.extra,
        }

    async def handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        async def send(**msg: object) -> None:
            w.write(json.dumps(msg).encode() + b"\n")
            await w.drain()

        self.active += 1
        try:
            hello = json.loads(await asyncio.wait_for(r.readline(), 5))
            if not hmac.compare_digest(str(hello.get("token", "")).encode(), self.token.encode()):
                log.warning("refused a client with a wrong token")
                await send(ok=False, error="wrong token")
                return
            if hello.get("code") != self.code:
                log.info("newer code asked for us, stopping")
                await send(ok=False, error="old code")
                self.stop.set()
                return
            await send(ok=True)
            msg = json.loads(await asyncio.wait_for(r.readline(), 10))
            op = msg.get("op")
            if op == "health":
                await send(**self.health())
            elif op == "stop":
                await send(ok=True)
                self.stop.set()
            elif op == "login" and self.login:
                await send(url=self.login())
            elif op == "ask":
                await self.ask(Request.model_validate(msg["req"]), bool(msg.get("cache", True)), r, send)
            else:
                await send(error="unknown operation")
        except (ConnectionError, TimeoutError, ValueError, KeyError) as e:
            log.info("client dropped: %s", e.__class__.__name__)
        except Exception:
            log.exception("request failed")
            with contextlib.suppress(ConnectionError):
                await send(error="the daemon hit a problem, see: ask daemon logs")
        finally:
            self.active -= 1
            self.last_use = time.time()
            w.close()

    async def ask(self, req: Request, cache: bool, r: asyncio.StreamReader, send) -> None:
        self.served += 1

        async def work() -> None:
            says: asyncio.Queue[str] = asyncio.Queue()
            s = None
            try:
                s = Session()  # fresh each time, so config edits count at once
                async for chunk in s.answer(req, cache, say=says.put_nowait):
                    while not says.empty():
                        await send(say=says.get_nowait())
                    await send(chunk=chunk)
                await send(done=True)
            except ProviderError as e:
                await send(error=str(e))
            except typer.Exit:
                await send(error="Hearth's settings have a problem, run: ask doctor")
            finally:
                if s:
                    s.close()

        task = asyncio.create_task(work())
        gone = asyncio.create_task(r.read(1))  # the client sends nothing more, so any result means it left
        await asyncio.wait({task, gone}, return_when=asyncio.FIRST_COMPLETED)
        if not task.done():
            task.cancel()
        gone.cancel()
        with contextlib.suppress(asyncio.CancelledError, ConnectionError):
            await task

    def upkeep(self) -> bool:
        """Jobs and the daily backup. Returns True while there is a reason to stay."""
        s = Session()
        try:
            if jobs.due(s.store) and not jobs.worker_running(data_dir() / "worker.lock"):
                log.info("starting a job worker")
                jobs.spawn_worker()
            if made := s.backup():
                log.info("backup written: %s", made.name)
            return jobs.pending(s.store)
        finally:
            s.close()

    async def ticker(self) -> None:
        while not self.stop.is_set():
            try:
                busy = self.upkeep()
            except typer.Exit:
                busy = False
            except Exception:
                log.exception("upkeep failed")
                busy = False
            if not busy and not self.awake and not self.active and time.time() - self.last_use > self.idle:
                log.info("idle, stopping")
                self.stop.set()
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.stop.wait(), self.tick)

    async def assist(self) -> None:
        """Reminders, mail and the daily brief, in a thread, since Mail can take a while to answer."""
        from . import assistant

        while not self.stop.is_set():
            try:
                self.awake = await asyncio.to_thread(assistant.tick, datetime.now())
            except typer.Exit:
                pass
            except Exception:
                log.exception("assistant failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.stop.wait(), self.tick)

    def web(self, sock: socket.socket | None):
        """The dashboard server, or None when it is off or its port is taken."""
        from .web.app import serve_on

        s = Session()
        port = dashboard_port(s.policy)
        s.close()
        if not port:
            return None
        if not sock:
            sock = socket.socket()
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                sock.close()
                log.warning("port %d is taken, so there is no dashboard", port)
                self.extra["dashboard"] = f"port {port} is taken"
                return None
        if sock.getsockname()[0] != "127.0.0.1":  # never serve another interface, whatever handed us the socket
            raise OSError("the dashboard socket is not on 127.0.0.1")
        return serve_on(self, sock)

    async def run(self, sock: socket.socket, web: socket.socket | None = None) -> None:
        server = await asyncio.start_unix_server(self.handle, sock=sock, limit=LINE)
        log.info("started, pid %d", os.getpid())
        tick = asyncio.create_task(self.ticker())
        help_ = asyncio.create_task(self.assist())
        site = self.web(web)
        site_task = asyncio.create_task(site.serve()) if site else None
        await self.stop.wait()
        server.close()
        if site and site_task:
            site.should_exit = True
            await asyncio.wait({site_task}, timeout=6)
        for _ in range(50):  # let answers in progress finish, up to five seconds
            if not self.active:
                break
            await asyncio.sleep(0.1)
        tick.cancel()
        help_.cancel()
        log.info("stopped")


def serve(idle: float = IDLE, tick: float = TICK) -> int:
    """Run until idle or told to stop. Only one daemon runs per data folder."""
    setup_log()
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    given, web = launchd_socket(b"ask"), launchd_socket(b"http")
    with (folder / "daemon.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log.info("another daemon is running")
            return 0
        try:
            sock = given or open_socket(socket_path())
            asyncio.run(Daemon(secrets.ensure_secret(TOKEN), idle, tick).run(sock, web))
        except Exception:
            log.exception("daemon crashed")
            return 1  # launchd starts it again
        finally:
            if not given:
                socket_path().unlink(missing_ok=True)
    return 0


def dashboard_port(policy: dict) -> int:
    """0 when the dashboard is off."""
    d = policy.get("dashboard", {})
    return int(d.get("port", 8377)) if d.get("enabled", True) else 0


def plist(port: int = 0) -> dict:
    """launchd opens the socket and starts us on first use, after a crash, at login and once an hour for upkeep."""
    env = {k: os.environ[k] for k in ("AIROUTER_DATA", "AIROUTER_CONFIG") if k in os.environ}
    sockets: dict = {"ask": {"SockPathName": str(socket_path()), "SockPathMode": 0o600}}
    if port:  # so that a bookmark works while the daemon sleeps
        sockets["http"] = {"SockNodeName": "127.0.0.1", "SockServiceName": str(port), "SockFamily": "IPv4"}
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "airouter", "daemon", "run"],
        "EnvironmentVariables": {**env, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"},
        "Sockets": sockets,
        "RunAtLoad": True,
        "StartInterval": 3600,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Interactive",
        "Umask": 0o077,
    }
