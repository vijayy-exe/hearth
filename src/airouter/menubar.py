"""The menu bar item and a shortcut from any app: a small app, compiled on this Mac from menubar.swift.

macOS tells it about one key combination and nothing else, so it needs no permission. It shows Hearth's own page.
"""

from __future__ import annotations

import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import data_dir
from .secrets import scrubbed_env

SOURCE = Path(__file__).parent / "menubar.swift"
LABEL = "com.hearth.menu"
NAME = "Hearth.app"
KEY = "control+command+h"
MODIFIERS = {"control": (0x1000, "⌃"), "option": (0x800, "⌥"), "shift": (0x200, "⇧"), "command": (0x100, "⌘")}
ALIASES = {"ctrl": "control", "cmd": "command", "alt": "option", "opt": "option"}
# The numbers macOS gives to the keys, by their place on a US keyboard
KEYS = dict(zip("asdfhgzxcv", range(10), strict=True)) | dict(zip("bqweryt123465", range(11, 24), strict=True))
KEYS |= {
    "9": 25,
    "7": 26,
    "8": 28,
    "0": 29,
    "o": 31,
    "u": 32,
    "i": 34,
    "p": 35,
    "l": 37,
    "j": 38,
    "k": 40,
    "n": 45,
    "m": 46,
}
KEYS |= {"space": 49, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101}
KEYS |= {"f10": 109, "f11": 103, "f12": 111}


class MenuError(Exception):
    pass


def shortcut(text: str) -> tuple[int, int, str]:
    """Its key number, its modifiers and how it is shown. A combination that other apps need is refused."""
    *held, key = [ALIASES.get(p, p) for p in re.split(r"\s*\+\s*", text.strip().lower())]
    if key not in KEYS or not set(held) <= set(MODIFIERS) or len(set(held)) != len(held):
        raise ValueError("write it like control+command+h or option+space")
    strong = set(held) - {"shift"}
    if not strong or (len(key) == 1 and len(strong) < 2):
        raise ValueError(
            "other apps need that one. Use two of control, option and command, or one with space or F1 to F12"
        )
    if key == "space" and held == ["command"]:
        raise ValueError("command+space opens Spotlight")
    shown = "".join(sign for name, (_, sign) in MODIFIERS.items() if name in held)
    return KEYS[key], sum(MODIFIERS[name][0] for name in held), shown + (key.upper() if key != "space" else "Space")


def launch_agents() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def agent_path() -> Path:
    return launch_agents() / f"{LABEL}.plist"


def installed() -> list[str]:
    """How the login item starts the app, or nothing."""
    try:
        return plistlib.loads(agent_path().read_bytes())["ProgramArguments"]
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException):
        return []


def version() -> str:
    return hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:16]


def built() -> str:
    try:
        return plistlib.loads((data_dir() / NAME / "Contents/Info.plist").read_bytes()).get("HearthVersion", "")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return ""


def _tool(*args: str | Path) -> None:
    r = subprocess.run(args, capture_output=True, text=True, check=False, timeout=300, env=scrubbed_env())
    if r.returncode:
        raise MenuError(f"{Path(str(args[0])).name} failed: {r.stderr.strip()[:200]}")


def build() -> Path:
    """Compile the app, only when its source changed."""
    app = data_dir() / NAME
    if built() == version():
        return app
    # Without Apple's tools, swiftc would open a window that offers to install them
    if subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, check=False).returncode:
        raise MenuError("this needs Apple's free command line tools. Install them with: xcode-select --install")
    data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=data_dir()) as tmp:
        made = Path(tmp) / NAME
        (made / "Contents/MacOS").mkdir(parents=True)
        _tool(
            "/usr/bin/swiftc",
            "-O",
            "-o",
            made / "Contents/MacOS/Hearth",
            SOURCE,
        )
        info = {
            "CFBundleIdentifier": LABEL,
            "CFBundleName": "Hearth",
            "CFBundleExecutable": "Hearth",
            "CFBundlePackageType": "APPL",
            "LSUIElement": True,  # no icon in the Dock
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},  # the page comes from 127.0.0.1
            "HearthVersion": version(),
        }
        (made / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        _tool("/usr/bin/codesign", "--force", "-o", "runtime", "-s", "-", made)
        shutil.rmtree(app, ignore_errors=True)
        made.rename(app)
    return app


def plist(app: Path, key: tuple[int, int, str]) -> dict:
    code, modifiers, label = key
    env = {k: os.environ[k] for k in ("AIROUTER_DATA", "AIROUTER_CONFIG") if k in os.environ}
    run = [str(app / "Contents/MacOS/Hearth"), str(code), str(modifiers), label, sys.executable, "-m", "airouter"]
    return {
        "Label": LABEL,
        "ProgramArguments": run,
        "EnvironmentVariables": {**env, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"},
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # after a crash, not after Quit
        "LimitLoadToSessionType": "Aqua",
        "ProcessType": "Interactive",
        "Umask": 0o077,
    }
