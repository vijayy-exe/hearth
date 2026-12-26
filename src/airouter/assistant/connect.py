"""The small helper app that reads Mail, Calendar and Reminders. macOS asks the account holder before each one.

It is an app of its own, so the permission is Hearth's and not the terminal's, and it can be taken back in System
Settings under Privacy & Security. It is made on this Mac from helper.js, with tools that come with macOS.
"""

from __future__ import annotations

import hashlib
import json
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..config import data_dir
from ..secrets import scrubbed_env

SCRIPT = Path(__file__).parent / "helper.js"
BUNDLE = "com.hearth.assistant"
NAME = "Hearth Assistant.app"
ONLY = "Hearth reads this on your Mac to plan your day. It never changes it and never sends it anywhere."
USES: tuple[str, ...] = (
    "NSCalendarsFullAccessUsageDescription",
    "NSRemindersFullAccessUsageDescription",
    "NSCalendarsUsageDescription",
)
USES += ("NSRemindersUsageDescription", "NSAppleEventsUsageDescription")


class HelperError(Exception):
    pass


def _tool(*args: str | Path) -> None:
    r = subprocess.run(args, capture_output=True, text=True, check=False, timeout=60, env=scrubbed_env())
    if r.returncode:
        raise HelperError(f"{Path(str(args[0])).name} failed: {r.stderr.strip()[:200]}")


def build() -> Path:
    """Make the app, only when helper.js or its texts changed, since macOS asks again for a changed app."""
    app = data_dir() / NAME
    version = hashlib.sha256(SCRIPT.read_bytes() + ONLY.encode()).hexdigest()[:16]
    plist = app / "Contents/Info.plist"
    if plist.exists() and plistlib.loads(plist.read_bytes()).get("HearthVersion") == version:
        return app
    data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=data_dir()) as tmp:
        made = Path(tmp) / NAME
        _tool("/usr/bin/osacompile", "-l", "JavaScript", "-o", made, SCRIPT)
        p = made / "Contents/Info.plist"
        info = {k: v for k, v in plistlib.loads(p.read_bytes()).items() if not k.endswith("UsageDescription")}
        info |= dict.fromkeys(USES, ONLY)
        info |= {"CFBundleIdentifier": BUNDLE, "CFBundleName": "Hearth Assistant", "LSUIElement": True}
        p.write_bytes(plistlib.dumps(info | {"HearthVersion": version}))
        _tool("/usr/bin/codesign", "--force", "-s", "-", made)
        shutil.rmtree(app, ignore_errors=True)
        made.rename(app)
    return app


def run(job: dict, timeout: float = 90) -> dict:
    """Run the helper once. Its files live in a folder only this user can open, and are deleted at once."""
    app = build()
    with tempfile.TemporaryDirectory(dir=data_dir()) as tmp:
        (Path(tmp) / "job.json").write_text(json.dumps(job))
        state = "failed"
        try:
            _tool_open(app, tmp, timeout)
        except subprocess.TimeoutExpired:
            state = "slow"
        try:
            got = json.loads((Path(tmp) / "out.json").read_text())
        except (OSError, ValueError) as e:
            late = "Mail or Calendar took too long to answer"
            raise HelperError(late if state == "slow" else "the helper app gave no answer") from e
        # Each part is written as soon as it is read, so one that hangs or crashes does not lose the others
        return {k: {"state": state} for k in ("calendar", "reminders", "mail") if job.get(k)} | got


def _tool_open(app: Path, folder: str, timeout: float) -> None:
    args = ["/usr/bin/open", "-W", "-g", "-j", "-n", str(app), "--args", "--hearth", folder]
    subprocess.run(args, capture_output=True, check=False, timeout=timeout, env=scrubbed_env())
