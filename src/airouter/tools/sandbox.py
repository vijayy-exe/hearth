from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from ..fileguard import BLOCKED, FileRefused, check_path
from ..secrets import scrubbed_env
from .approvals import Approval

SANDBOX = "/usr/bin/sandbox-exec"


@dataclass
class Result:
    code: int
    output: str
    truncated: bool = False
    timed_out: bool = False


def _profile(net: bool = False) -> str:
    home = Path.home()
    secret = "".join(f' (subpath "{home / b}")' for b in BLOCKED)
    rules = [
        "(version 1)",
        "(allow default)",
        '(deny file-write*)(allow file-write* (subpath (param "CWD")) (subpath (param "TMP")) (subpath "/dev"))',
        f"(deny file-read* file-write*{secret})",
        '(deny file-read* file-write* (regex #"/\\.env($|\\.|/)"))',
        '(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc"))',
        "(deny appleevent-send)",
    ]
    return "".join(rules + ([] if net else ["(deny network*)"]))


def execute(
    argv: list[str], cwd: Path, env: dict[str, str], timeout: float, cap: int, stdin: bytes | None = None
) -> Result:
    """Run argv in its own process group, stop it at the timeout or the output cap."""
    try:
        p = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as e:
        return Result(127, str(e))
    fired = threading.Event()

    def kill() -> None:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def expire() -> None:
        fired.set()
        kill()

    timer = threading.Timer(timeout, expire)
    timer.start()
    try:
        if stdin is not None and p.stdin:
            try:
                p.stdin.write(stdin)
                p.stdin.close()
            except BrokenPipeError:
                pass
        assert p.stdout
        data = p.stdout.read(cap + 1)
        truncated = len(data) > cap
        kill_now = truncated
        if kill_now:
            kill()
        p.wait()
    finally:
        timer.cancel()
        kill()  # no background children survive the call
    return Result(p.returncode, data[:cap].decode("utf-8", "replace"), truncated, fired.is_set())


def run_shell(argv: list[str], cwd: Path, approval: Approval, timeout: float = 60, cap: int = 200_000) -> Result:
    """Approved argv only: no shell string, no network, writes only inside cwd, no secrets in env."""
    cwd = cwd.resolve()
    approval.spend("shell", {"argv": argv, "cwd": str(cwd)})
    return _sandboxed(argv, cwd, timeout, cap)


def _sandboxed(argv: list[str], cwd: Path, timeout: float, cap: int, stdin: bytes | None = None) -> Result:
    if not Path(SANDBOX).exists():
        return Result(126, "sandbox-exec is missing, refusing to run without a sandbox")
    with tempfile.TemporaryDirectory(prefix="hearth-") as tmp:
        real = str(Path(tmp).resolve())
        wrapped = [SANDBOX, "-D", f"CWD={cwd}", "-D", f"TMP={real}", "-p", _profile(), "--", *argv]
        return execute(wrapped, cwd, {**scrubbed_env(), "TMPDIR": real}, timeout, cap, stdin)


def patch_paths(patch: str) -> list[str]:
    """Every path a unified diff names. Quoted names are refused rather than decoded."""
    found = set()
    for line in patch.splitlines():
        for head in ("--- ", "+++ ", "rename from ", "rename to ", "copy from ", "copy to "):
            if line.startswith(head):
                name = line[len(head) :].split("\t")[0].strip()
                if name.startswith('"'):
                    raise FileRefused("patch uses quoted file names")
                if name != "/dev/null":
                    found.add(name[2:] if head in ("--- ", "+++ ") and name[:2] in ("a/", "b/") else name)
    if not found:
        raise FileRefused("no files named in patch")
    return sorted(found)


def apply_patch(patch: str, cwd: Path, approval: Approval, blocked: list[str] | None = None) -> Result:
    """Apply the approved bytes with git apply, after checking every path."""
    cwd = cwd.resolve()
    for name in patch_paths(patch):
        check_path(Path(name), cwd, blocked)
    approval.spend("file_write", {"patch": patch, "cwd": str(cwd)})
    return _sandboxed(["git", "apply", "--whitespace=nowarn", "-"], cwd, 30, 50_000, patch.encode())
