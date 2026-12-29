"""Reads mail straight from Gmail, without the Mail app. It only reads, and it talks to one server.

Mailboxes are opened with EXAMINE and texts are taken with PEEK, so nothing changes, not even what counts as read.
"""

from __future__ import annotations

import contextlib
import email
import imaplib
import re
import ssl
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.message import Message
from email.utils import getaddresses
from html.parser import HTMLParser

from .. import secrets
from .think import ROBOT

HOST = "imap.gmail.com"
LOGIN = "GMAIL_LOGIN"  # in the Keychain: the address, a space, the app password
MOST = 1000  # mails from each of inbox and sent, the newest
SECONDS = 60  # for texts in one read. What is left comes in the next one
SIZE = 64_000  # bytes of one mail, the text comes before attachments
AT_ONCE = 50
LINE = 300  # mails named in one request, since a server may refuse a very long line
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
PASSWORD = re.compile(r"[a-z]{16}")  # how Google makes app passwords
HEADERS = "FROM TO REPLY-TO SUBJECT MESSAGE-ID LIST-ID LIST-UNSUBSCRIBE PRECEDENCE AUTO-SUBMITTED"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
Login = tuple[str, str]


class GmailError(Exception):
    """Holds a state from desk.STATES. Never what the server said, since that can name the account."""


def server() -> imaplib.IMAP4:
    return imaplib.IMAP4_SSL(HOST, 993, ssl_context=ssl.create_default_context(), timeout=15)


def saved() -> Login | None:
    address, _, password = (secrets.get_secret(LOGIN) or "").partition(" ")
    return (address, password) if PASSWORD.fullmatch(password) and ADDRESS.fullmatch(address) else None


def sign_in(login: Login) -> imaplib.IMAP4:
    if not ADDRESS.fullmatch(login[0]):  # imaplib sends it as it is
        raise GmailError("signin")
    try:
        c = server()
    except (OSError, imaplib.IMAP4.error):
        raise GmailError("offline") from None
    try:
        c.login(*login)
        return c
    except (OSError, imaplib.IMAP4.error) as e:
        leave(c)
        no = re.search(r"authenticationfailed|credentials|password|web ?login", str(e), re.IGNORECASE)
        raise GmailError("signin" if no and not isinstance(e, OSError) else "offline") from None


def leave(c: imaplib.IMAP4) -> None:
    with contextlib.suppress(OSError, imaplib.IMAP4.error):
        c.shutdown()


def fetch(c: imaplib.IMAP4, uids: list[int], what: str) -> dict[int, tuple[bytes, bytes]]:
    """For each mail, what the server said about it and the part of the mail that was asked for."""
    rows: list[list[bytes]] = []
    for i in range(0, len(uids), LINE):
        kind, data = c.uid("FETCH", ",".join(map(str, uids[i : i + LINE])), f"(UID {what})")
        if kind != "OK":
            raise imaplib.IMAP4.error("not read")
        for x in data:
            if isinstance(x, tuple):
                rows.append([x[0], x[1]])
            elif isinstance(x, bytes) and rows and not re.match(rb"\d+ \(", x):
                rows[-1][0] += b" " + x  # what follows a mail's text
            elif isinstance(x, bytes):
                rows.append([x, b""])
    found = ((re.search(rb"\bUID (\d+)", a), a, b) for a, b in rows)
    return {int(m[1]): (a, b) for m, a, b in found if m}


class Box:
    """One mailbox on a connection of its own, so that inbox and sent mail are read side by side."""

    def __init__(self, login: Login, sent: bool):
        self.login, self.sent, self.items, self.left = login, sent, [], []  # type: ignore[var-annotated]
        self.c: imaplib.IMAP4 | None = None

    def look(self, days: int, known: set[str]) -> None:
        """All recent mails, with the headers of the new ones."""
        self.c = c = sign_in(self.login)
        name = "INBOX"
        if self.sent:
            lines = [x for x in c.list()[1] if isinstance(x, bytes)]
            names = [m[1] for x in lines if (m := re.match(rb'\([^)]*\\Sent\b[^)]*\) (?:"[^"]*"|NIL) (.+)', x))]
            if not names:
                return
            name = names[0].decode("ascii", "replace")  # its name depends on the language
        if c.select(name, readonly=True)[0] != "OK":
            raise GmailError("failed")
        first = datetime.now() - timedelta(days=days)
        day = first - timedelta(days=1)  # the server's days begin at another hour
        kind, data = c.uid("SEARCH", "SINCE", f"{day.day}-{MONTHS[day.month - 1]}-{day.year}")
        if kind != "OK":
            raise GmailError("failed")
        uids = sorted(int(x) for x in (data[0] or b"").split())[-MOST:]
        new = {}
        for uid, (said, _) in fetch(c, uids, "X-GM-MSGID FLAGS INTERNALDATE").items():
            number, when = re.search(rb"X-GM-MSGID (\d+)", said), imaplib.Internaldate2tuple(said)
            if not number or not when or (ts := time.mktime(when)) < first.timestamp():
                continue
            flags = {x.decode("ascii", "replace").lower() for x in imaplib.ParseFlags(said)}
            item = {"id": ("gs" if self.sent else "g") + number[1].decode(), "box": "gmail", "ts": ts, "text": None}
            item |= {"read": "\\seen" in flags, "flagged": "\\flagged" in flags, "replied": "\\answered" in flags}
            self.items.append(item)
            if item["id"] in known:
                item["known"] = True
            else:
                new[uid] = item | {"sent": self.sent}
                self.items[-1] = new[uid]
        for uid, (_, raw) in fetch(c, list(new), f"BODY.PEEK[HEADER.FIELDS ({HEADERS})]").items():
            if uid in new:
                new[uid] |= headers(raw)
        # People first, then lists, each from the newest
        self.left = sorted(new.items(), key=lambda x: (robot(x[1]), -x[1]["ts"]))

    def texts(self) -> None:
        """The next few texts."""
        some, self.left = dict(self.left[:AT_ONCE]), self.left[AT_ONCE:]
        if not some or not self.c:
            return
        for uid, (_, raw) in fetch(self.c, list(some), f"BODY.PEEK[]<0.{SIZE}>").items():
            if uid in some:
                some[uid] |= {"text": words(raw)[:4000], "tried": True}


def robot(item: dict) -> bool:
    return bool(item.get("bulk") or ROBOT.match(item.get("address", "")))


def read(login: Login, days: int, known: set[str], live: Callable[[dict], None]) -> dict:
    """What desk.fill takes in. Live gets the mails as soon as they are listed, before their texts."""
    began = time.monotonic()
    boxes = [Box(login, sent=False), Box(login, sent=True)]

    def part() -> dict:
        return {"state": "ok", "whole": True, "items": [dict(x) for b in boxes for x in b.items]}

    with ThreadPoolExecutor(len(boxes)) as pool:
        try:
            list(pool.map(lambda b: b.look(days, known), boxes))
            listed = time.monotonic()
            if any(b.left for b in boxes):
                live(part())
            with contextlib.suppress(OSError, imaplib.IMAP4.error):  # the rest comes in the next read
                while any(b.left for b in boxes) and time.monotonic() < began + SECONDS:
                    list(pool.map(Box.texts, boxes))
        except (OSError, imaplib.IMAP4.error):
            raise GmailError("offline") from None
        finally:
            for b in boxes:
                if b.c:
                    leave(b.c)
    took = {"listed": round(listed - began, 2), "all": round(time.monotonic() - began, 2)}
    return part() | {"took": took}


# What a mail says. All of it was written by others, so nothing in here may fail on it.


def headers(raw: bytes) -> dict:
    m = email.message_from_bytes(raw)
    name, address = (people(m, "From") or [("", "")])[0]
    how = f"{m.get('Precedence', '')} {m.get('Auto-Submitted', '')}".lower()
    return {
        "name": name,
        "address": address,
        "to": [a for _, a in people(m, "To") if a][:100],
        "reply_to": (people(m, "Reply-To") or [("", "")])[0][1],
        "subject": decoded(m.get("Subject", "")),
        "mid": " ".join(str(m.get("Message-ID", "")).split()),
        "bulk": bool(m.get("List-Id") or m.get("List-Unsubscribe") or re.search(r"\b(?:bulk|list|auto-\w+)\b", how)),
    }


def people(m: Message, header: str) -> list[tuple[str, str]]:
    # Split first and decode after, so that a name cannot pretend to be an address
    return [(decoded(n), a) for n, a in getaddresses([str(x) for x in m.get_all(header, [])])]


def decoded(value: object) -> str:
    text = str(value)
    with contextlib.suppress(Exception):
        text = str(make_header(decode_header(text)))
    return " ".join(text.encode("utf-8", "replace").decode().split())


def words(raw: bytes) -> str:
    """The text of a mail, which may be cut off anywhere."""
    page = ""
    for p in email.message_from_bytes(raw).walk():
        kind = p.get_content_type()
        if kind not in ("text/plain", "text/html") or p.get_content_disposition() == "attachment":
            continue
        body = p.get_payload(decode=True)
        if not isinstance(body, bytes):
            continue
        try:
            text = body.decode(p.get_content_charset() or "utf-8", "replace")
        except (LookupError, ValueError):
            text = body.decode("utf-8", "replace")
        if kind == "text/plain" and text.strip():
            return tidy(text)
        if kind == "text/html" and not page:
            page = text
    reader = Page()
    with contextlib.suppress(AssertionError, ValueError):
        reader.feed(page)
    return tidy("".join(reader.out))


def tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\xa0", " ").replace("\0", "")
    return re.sub(r"\n[ \t]*(?:\n[ \t]*)+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


class Page(HTMLParser):
    """Only the words of a page. Nothing in it is run or loaded."""

    HIDDEN = ("style", "script", "title")
    LINES = ("p", "div", "br", "tr", "li", "h1", "h2", "h3", "table", "blockquote")

    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self.hidden = ""

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden = tag
        elif tag in self.LINES:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = ""
        elif tag in self.LINES:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.out.append(" ".join(data.split()) + " " if data.strip() else " ")
