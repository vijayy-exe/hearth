from __future__ import annotations

import os
import subprocess

SERVICE = "ai-router"
SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


def get_secret(name: str) -> str | None:
    """macOS Keychain first, env var fallback for dev only. Never log the value."""
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return os.environ.get(name)


def _quote(s: str) -> str:
    if any(c in s for c in "\r\n\0"):
        raise ValueError("value must be a single line")
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def set_secret(name: str, value: str) -> None:
    """Pass the value on stdin, because command arguments are visible to other processes."""
    cmd = f"add-generic-password -U -s {SERVICE} -a {_quote(name)} -w {_quote(value)}\n"
    out = subprocess.run(["security", "-i"], input=cmd, check=False, capture_output=True, text=True, timeout=30)
    if out.returncode != 0 or out.stderr.strip():
        raise RuntimeError("Keychain refused the key")


def scrubbed_env() -> dict[str, str]:
    """Environment for subprocesses with anything that looks like a secret removed."""
    return {k: v for k, v in os.environ.items() if not any(b in k.upper() for b in SECRET_WORDS)}


def delete_secret(name: str) -> None:
    subprocess.run(
        ["security", "delete-generic-password", "-s", SERVICE, "-a", name], check=False, capture_output=True, timeout=10
    )
