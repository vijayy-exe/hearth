"""Every request passes here first. Nothing behind it needs to remember a security check."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import deque
from http.cookies import CookieError, SimpleCookie

from .. import reader

COOKIE = "hearth_session"
MAX_BODY = 4_000_000
HEADERS = [
    (
        b"content-security-policy",
        (
            b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
            b"form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        ),
    ),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
]


class Limit:
    """At most n events in a sliding window."""

    def __init__(self, n: int, seconds: float = 60):
        self.n, self.seconds = n, seconds
        self.times: deque[float] = deque()

    def ok(self) -> bool:
        now = time.monotonic()
        while self.times and now - self.times[0] > self.seconds:
            self.times.popleft()
        if len(self.times) >= self.n:
            return False
        self.times.append(now)
        return True


class Auth:
    """One time login links, the session cookie, and the CSRF token made from it."""

    def __init__(self, token: str, origin: str):
        self.token, self.origin = token, origin
        self.codes: dict[str, float] = {}
        self.logins, self.approvals = Limit(10), Limit(20)

    @property
    def csrf(self) -> str:
        return hmac.new(self.token.encode(), b"csrf", hashlib.sha256).hexdigest()

    def link(self) -> str:
        code = secrets.token_urlsafe(32)
        self.codes = {c: t for c, t in self.codes.items() if t > time.monotonic()}
        self.codes[code] = time.monotonic() + 60
        return f"{self.origin}/login?code={code}"

    def redeem(self, code: str) -> bool:
        return self.codes.pop(code, 0) > time.monotonic()

    def signed_in(self, cookie: str) -> bool:
        try:
            got = SimpleCookie(cookie).get(COOKIE)
        except CookieError:
            return False
        return got is not None and hmac.compare_digest(got.value.encode(), self.token.encode())


class Guard:
    def __init__(self, app, auth: Auth):
        self.app, self.auth = app, auth
        self.host = auth.origin.removeprefix("http://")

    def refuse(self, scope) -> tuple[int, str] | None:
        pairs = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in scope["headers"]]
        h = dict(pairs)
        path, method = scope["path"], scope["method"]
        if [v for k, v in pairs if k == "host"] != [self.host]:  # stops DNS rebinding
            return 421, "wrong host"
        if method not in ("GET", "POST"):
            return 405, "method not allowed"
        if h.get("sec-fetch-site", "none") not in ("none", "same-origin"):
            return 403, "requests from other sites are refused"
        if path == "/login" and method == "GET":
            return None if self.auth.logins.ok() else (429, "too many attempts, wait a minute")
        if path.startswith("/static/") and method == "GET":
            return None
        if not self.auth.signed_in(h.get("cookie", "")):
            return 401, "Signed out. In a terminal, run: ask dashboard"
        if method == "POST":
            if h.get("origin") != self.auth.origin:
                return 403, "wrong origin"
            if not hmac.compare_digest(h.get("x-csrf-token", "").encode("latin-1"), self.auth.csrf.encode()):
                return 403, "missing or wrong CSRF token, reload the page"
            if not h.get("content-length", "").isdigit():
                return 411, "length required"
            if int(h["content-length"]) > (reader.MAX_BYTES if path == "/chat/read" else MAX_BODY):
                return 413, "too large"
            if path.startswith("/approvals/") and not self.auth.approvals.ok():
                return 429, "too many approvals in a minute, wait a little"
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":  # no websockets
            return

        async def with_headers(msg):
            if msg["type"] == "http.response.start":
                names = {k.lower() for k, _ in msg["headers"]}
                cache = b"max-age=3600" if scope["path"].startswith("/static/") else b"no-store"
                extra = [*HEADERS, *([] if b"cache-control" in names else [(b"cache-control", cache)])]
                msg = {**msg, "headers": [*msg["headers"], *extra]}
            await send(msg)

        if no := self.refuse(scope):
            body = no[1].encode()
            head = [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode())]
            await with_headers({"type": "http.response.start", "status": no[0], "headers": head})
            await with_headers({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, with_headers)
