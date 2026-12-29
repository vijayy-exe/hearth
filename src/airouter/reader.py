"""Text from PDFs, scans, photos and screenshots, with what macOS already has. Nothing is downloaded or sent.

Such a file can come from anyone, so it is opened by a process of its own that has no network, cannot write, cannot start
programs, and cannot read anything in the home folder. It gets the bytes of this one file and gives back text.
"""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

from .secrets import scrubbed_env

PDF = (".pdf",)
PICTURES = (".png", ".jpg", ".jpeg", ".heic", ".heif", ".tif", ".tiff", ".webp", ".bmp", ".gif")
MAX_BYTES = 25_000_000
MAX_PAGES = 500
SECONDS = 60  # for looking at scanned pages, about one second each
CHARS = 1_000_000
SCRIPT = Path(__file__).with_name("reader.js")
BREAK = "\f"  # between pages
BOX = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (literal "/dev/null"))
(deny file-read* (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp") (subpath "/private/var/tmp")
  (subpath "/private/var/folders"))
(deny process-exec*)
(allow process-exec* (literal "/usr/bin/osascript"))
(deny appleevent-send)
(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc")
  (global-name "com.apple.pasteboard.1") (global-name "com.apple.coreservices.launchservicesd"))
"""
WHY = {
    "locked": "it has a password. Open it in Preview, export a copy without one, and use that",
    "broken": "it is damaged or not what its name says",
}
_turns = threading.Semaphore(2)  # each one takes memory


class Unreadable(Exception):
    pass


def reads(name: str) -> bool:
    return name.lower().endswith(PDF + PICTURES)


def is_picture(name: str) -> bool:
    return name.lower().endswith(PICTURES)


def command(kind: str) -> list[str]:
    script = ["/usr/bin/osascript", "-l", "JavaScript", "-e", SCRIPT.read_text()]
    return ["/usr/bin/sandbox-exec", "-p", BOX, *script, kind, str(MAX_PAGES), str(SECONDS), str(CHARS)]


def read(data: bytes, name: str) -> str:
    """The text, with BREAK between pages. Says in the text itself when pages were left out."""
    if len(data) > MAX_BYTES:
        raise Unreadable(f"it is larger than {MAX_BYTES // 1_000_000} MB")
    kind = "picture" if is_picture(name) else "pdf"
    if kind == "pdf" and b"%PDF" not in data[:1024]:
        raise Unreadable(WHY["broken"])
    with _turns:
        try:
            r = subprocess.run(
                command(kind), input=data, capture_output=True, timeout=SECONDS + 60, check=False, cwd="/", env=scrubbed_env()
            )  # fmt: skip
            got = json.loads(r.stdout)
        except subprocess.TimeoutExpired as e:
            raise Unreadable("it took too long to read") from e
        except (OSError, ValueError) as e:
            raise Unreadable(WHY["broken"]) from e
    if why := got.get("error"):
        raise Unreadable(WHY.get(why, WHY["broken"]))
    pages = [str(p).replace("\0", "").replace(BREAK, "\n").strip() for p in got["pages"]]
    if got["left"]:
        pages.append(f"[{got['left']} more pages were not read]")
    return BREAK.join(pages)[: CHARS * 2]


def whole(text: str) -> str:
    """For a model: one text, with the page numbers in it."""
    if BREAK not in text:
        return text
    return "\n\n".join(f"[page {i}]\n{p}" for i, p in enumerate(text.split(BREAK), 1) if p)
