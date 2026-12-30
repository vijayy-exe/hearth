import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from airouter import config

# The shipped defaults have no dates and no cloud model on. Tests use a copy that a person has just reviewed.
SHIPPED = config.PROJECT_CONFIG
REVIEWED = Path(tempfile.mkdtemp(prefix="hearth-config")) / "config"
atexit.register(shutil.rmtree, REVIEWED.parent, ignore_errors=True)
shutil.copytree(SHIPPED, REVIEWED)
_today = date.today().isoformat()
_all, _ = config.load_allowlist(SHIPPED)
config.set_fields(REVIEWED / "allowlist.toml", {m.id for m in _all if m.local}, {"reviewed": _today})
_groq = {"groq/openai/gpt-oss-120b"}
config.set_fields(REVIEWED / "allowlist.toml", _groq, {"reviewed": _today, "billing_confirmed": _today})
config.set_fields(REVIEWED / "allowlist.toml", _groq, {"enabled": True})
if "live" not in sys.argv:  # no test may lean on the Ollama of the Mac it runs on
    _p = REVIEWED / "providers.toml"
    _p.write_text(_p.read_text().replace("127.0.0.1:11434", "127.0.0.1:1"))
config.PROJECT_CONFIG = REVIEWED
os.environ["HOME"] = str(REVIEWED.parent)  # never the real home folder, whatever a test forgets

import airouter.providers.gemini as gem
import airouter.providers.openai_compat as oai
from airouter import cli, cli_data, daemon, jobs, secrets, session
from airouter.assistant import connect
from airouter.providers.ollama import OllamaProvider


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test touches the real database, config or Keychain."""
    monkeypatch.setenv("AIROUTER_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("AIROUTER_CONFIG", raising=False)
    for mod in (gem, oai):
        monkeypatch.setattr(mod, "get_secret", lambda name: "test-value")
    chain: dict[str, str] = {}
    for mod in (session, cli_data, cli, secrets):
        monkeypatch.setattr(mod, "get_secret", chain.get, raising=False)
    monkeypatch.setattr(cli_data, "set_secret", chain.__setitem__)
    monkeypatch.setattr(cli_data, "delete_secret", lambda n: chain.pop(n, None))
    monkeypatch.setattr(secrets, "set_secret", chain.__setitem__)
    monkeypatch.setattr(secrets, "delete_secret", lambda n: chain.pop(n, None))
    monkeypatch.setattr(secrets, "SERVICE", "hearth-tests")  # if a fake is missed, real items are still out of reach
    monkeypatch.setattr(jobs, "notify", lambda *a: None)
    monkeypatch.setattr(jobs, "say", lambda text: None)
    monkeypatch.setattr(
        connect, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a test reached real mail"))
    )
    monkeypatch.setattr(OllamaProvider, "load", lambda self, m: None)  # no test fills the memory of this Mac
    monkeypatch.setattr(jobs, "spawn_worker", lambda: None)
    monkeypatch.setattr(daemon, "dashboard_port", lambda policy: 0)
    return chain


@pytest.fixture
def server():
    """A real HTTP server on localhost. Set .reply to (status, headers, chunks, delay)."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers.get("content-length", 0))
            srv.seen.append((self.path, dict(self.headers), json.loads(self.rfile.read(size))))
            status, headers, chunks, delay = srv.reply
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            for c in chunks:
                time.sleep(delay)
                try:
                    self.wfile.write(c.encode())
                    self.wfile.flush()
                except OSError:
                    return

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.seen, srv.reply = [], (200, {}, [], 0)
    srv.url = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()
