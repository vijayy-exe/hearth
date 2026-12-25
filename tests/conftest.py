import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import airouter.providers.gemini as gem
import airouter.providers.openai_compat as oai


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test touches the real database, config or Keychain."""
    monkeypatch.setenv("AIROUTER_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("AIROUTER_CONFIG", raising=False)
    for mod in (gem, oai):
        monkeypatch.setattr(mod, "get_secret", lambda name: "test-value")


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
