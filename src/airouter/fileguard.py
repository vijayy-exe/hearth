from __future__ import annotations

from pathlib import Path

from . import reader

# Always blocked, whatever policy.toml says.
BLOCKED = [
    ".ssh",
    ".env",
    ".aws",
    ".gnupg",
    ".netrc",
    ".kube",
    ".docker",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    "id_rsa",
    "id_ed25519",
    ".config/gh",
    ".config/gcloud",
    "Library/Keychains",
    "Library/Cookies",
    "Library/Safari",
    "Library/Messages",
    "Library/Mail",
] + [
    "Library/Application Support/Google/Chrome",
    "Library/Application Support/Firefox",
    "Library/Application Support/BraveSoftware",
    "Library/Application Support/Arc",
]
MAX_BYTES = 1_000_000


class FileRefused(Exception):
    pass


def _is_blocked(path: Path, blocked: list[str]) -> str | None:
    parts = [p.lower() for p in path.parts]
    for rule in blocked:
        want = [w.lower() for w in Path(rule).parts]
        for i in range(len(parts) - len(want) + 1):
            window = parts[i : i + len(want)]
            if window[:-1] == want[:-1] and (window[-1] == want[-1] or window[-1].startswith(want[-1] + ".")):
                return rule
    return None


def check_path(path: Path, root: Path, blocked: list[str] | None = None) -> Path:
    """Resolve symlinks first, then require the real path to be inside root and not blocked."""
    root = root.resolve()
    asked = path if path.is_absolute() else root / path
    real = asked.resolve()
    if real != root and root not in real.parents:
        raise FileRefused(f"{path} is outside {root}")
    rules = [*BLOCKED, *(blocked or [])]
    if rule := _is_blocked(real, rules) or _is_blocked(asked, rules):
        raise FileRefused(f"{path} matches blocked path {rule}")
    return real


def read_bytes(path: Path, root: Path, blocked: list[str] | None = None, max_bytes: int = MAX_BYTES) -> bytes:
    if reader.reads(path.name):
        max_bytes = reader.MAX_BYTES
    real = check_path(path, root, blocked)
    if not real.is_file():
        raise FileRefused(f"{path} is not a file")
    with real.open("rb") as f:
        data = f.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise FileRefused(f"{path} is larger than {max_bytes} bytes")
    return data


def as_text(data: bytes, path: Path) -> str:
    """The text of a file that was read. PDFs and pictures come with a form feed between pages."""
    if reader.reads(path.name):
        try:
            return reader.read(data, path.name)
        except reader.Unreadable as e:
            raise FileRefused(f"{path} cannot be read, {e}") from e
    if b"\0" in data:
        raise FileRefused(f"{path} is not a text file")
    return data.decode("utf-8", errors="replace")


def read_text(path: Path, root: Path, blocked: list[str] | None = None, max_bytes: int = MAX_BYTES) -> str:
    return as_text(read_bytes(path, root, blocked, max_bytes), path)
