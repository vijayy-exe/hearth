"""Optional encryption at rest with SQLCipher. The key lives in the Keychain, never on disk."""

from __future__ import annotations

import os
import re
import secrets as rnd
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlcipher3 import dbapi2 as cipher

LOCKED = (sqlite3.OperationalError, cipher.OperationalError)
ERRORS = (sqlite3.Error, cipher.Error)
PLAIN = b"SQLite format 3\0"


class CryptoError(Exception):
    pass


def new_key() -> str:
    return rnd.token_hex(32)


def _pragma(key: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise CryptoError("the database key in the Keychain is damaged")
    return f"\"x'{key}'\""


def is_encrypted(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    with path.open("rb") as f:
        return f.read(16) != PLAIN


def connect(path: str | Path, key: str | None = None) -> Any:
    if key is None:
        return sqlite3.connect(str(path), timeout=15)
    db = cipher.connect(str(path), timeout=15)
    db.execute(f"PRAGMA key={_pragma(key)}")
    try:
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except cipher.DatabaseError as e:
        db.close()
        if isinstance(e, cipher.OperationalError):
            raise
        raise CryptoError("the database key does not fit this database") from e
    return db


def _counts(db: Any) -> dict[str, int]:
    names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    return {n: db.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0] for n in names}


@contextmanager
def exclusive(path: Path, key: str | None) -> Iterator[Any]:
    """Hold the database so that no other process can use it, or refuse at once."""
    db = cipher.connect(str(path), timeout=2, isolation_level=None)
    try:
        if key:
            db.execute(f"PRAGMA key={_pragma(key)}")
        try:  # leaving WAL mode only works when no other process has the file open
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA locking_mode=EXCLUSIVE")
            db.execute("BEGIN EXCLUSIVE")
            db.execute("COMMIT")
        except cipher.OperationalError as e:
            raise CryptoError("another Hearth process is using the database, close it and try again") from e
        yield db
    finally:
        db.close()


def drop_sidecars(path: Path) -> None:
    for side in ("-wal", "-shm", "-journal"):
        Path(f"{path}{side}").unlink(missing_ok=True)


def sound(path: Path, key: str | None) -> bool:
    """True when the file opens with this key and passes SQLite's own check."""
    try:
        db = connect(path, key)
    except (CryptoError, *ERRORS):
        return False
    try:
        return db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    except ERRORS:
        return False
    finally:
        db.close()


def convert(path: Path, old: str | None, new: str | None) -> None:
    """Rewrite the database under another key, or none. The original stays until the copy is checked."""
    tmp = path.with_suffix(".converting")
    tmp.unlink(missing_ok=True)
    try:
        with exclusive(path, old) as db:
            before = _counts(db)
            os.close(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            db.execute(f"ATTACH DATABASE ? AS target KEY {_pragma(new) if new else chr(39) * 2}", (str(tmp),))
            db.execute("SELECT sqlcipher_export('target')").fetchone()
            db.execute("DETACH DATABASE target")
            copy = connect(tmp, new)
            try:
                same = _counts(copy) == before
            finally:
                copy.close()
            if not same or not sound(tmp, new) or is_encrypted(tmp) != bool(new):
                raise CryptoError("the converted copy did not match, nothing was changed")
            os.replace(tmp, path)
            drop_sidecars(path)
    finally:
        tmp.unlink(missing_ok=True)
