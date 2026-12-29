from __future__ import annotations

import hashlib
import math
import os
import re
from array import array
from collections.abc import Awaitable, Callable
from pathlib import Path

from . import reader
from .fileguard import FileRefused, as_text, read_bytes
from .providers.base import ProviderError
from .store.db import Store
from .types import Request, Tier

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(root TEXT, path TEXT, hash TEXT, PRIMARY KEY(root, path));
CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(text, path, root UNINDEXED, line UNINDEXED,
  tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS vectors(chunk INTEGER PRIMARY KEY, model TEXT, vec BLOB);
"""
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "dist", "build", "target", "Library"}
SKIP_SUFFIX = {".lock", ".min.js", ".map", ".svg"}
STOP = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "do",
    "does",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "my",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "was",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "with",
    "you",
}
MAX_FILES = 5000
CHUNK_CHARS = 1500
# Some embedding models expect a different prefix for questions and passages.
PREFIX = {
    "nomic-embed-text": ("search_query: ", "search_document: "),
    "embeddinggemma": ("task: search result | query: ", "title: none | text: "),
    "qwen3-embedding": ("Instruct: Find passages that answer the question\nQuery: ", ""),
}
Embed = Callable[[list[str]], Awaitable[list[list[float]]]]


def chunk(text: str) -> list[tuple[int, str]]:
    """Split on line boundaries into pieces of about CHUNK_CHARS, keeping the first line number."""
    out: list[tuple[int, str]] = []
    buf: list[str] = []
    size, start = 0, 1
    for n, line in enumerate(text.splitlines(), 1):
        for piece in [line[i : i + CHUNK_CHARS] for i in range(0, len(line), CHUNK_CHARS)] or [""]:
            if buf and size + len(piece) > CHUNK_CHARS:
                out.append((start, "\n".join(buf)))
                buf, size, start = [], 0, n
            buf.append(piece)
            size += len(piece) + 1
    if buf:
        out.append((start, "\n".join(buf)))
    return [(n, t) for n, t in out if t.strip()]


def walk(root: Path):
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(names):
            if not name.startswith(".") and not any(name.endswith(s) for s in SKIP_SUFFIX):
                yield Path(base) / name


class Index:
    def __init__(self, store: Store):
        self.db = store.db
        self.db.executescript(SCHEMA)

    def _drop(self, root: str, path: str) -> None:
        ids = [r[0] for r in self.db.execute("SELECT rowid FROM chunks WHERE root=? AND path=?", (root, path))]
        self.db.executemany("DELETE FROM vectors WHERE chunk=?", [(i,) for i in ids])
        self.db.executemany("DELETE FROM chunks WHERE rowid=?", [(i,) for i in ids])
        self.db.execute("DELETE FROM files WHERE root=? AND path=?", (root, path))

    def update(self, folder: Path, blocked: list[str] | None = None, pictures: bool = False) -> dict[str, int]:
        """Bring the index in step with the folder. Unchanged files are skipped, missing ones dropped.

        A picture takes about a second, so new ones are only counted unless a person asks for them."""
        real = folder.resolve()
        root = str(real)
        known = dict(self.db.execute("SELECT path,hash FROM files WHERE root=?", (root,)))
        seen: set[str] = set()
        n = {"indexed": 0, "unchanged": 0, "skipped": 0, "removed": 0, "pictures": 0}
        for p in walk(real):
            if len(seen) >= MAX_FILES:
                n["skipped"] += 1
                continue
            rel = str(p.relative_to(real))
            try:
                if reader.is_picture(p.name) and not pictures and rel not in known:
                    n["pictures"] += 1
                    continue
                data = read_bytes(p, real, blocked)
                h = hashlib.sha256(data).hexdigest()
                if known.get(rel) == h:
                    seen.add(rel)
                    n["unchanged"] += 1
                    continue
                text = as_text(data, p)
            except (FileRefused, OSError):
                n["skipped"] += 1
                continue
            seen.add(rel)
            self._drop(root, rel)
            slow = reader.reads(p.name)
            parts = (
                [(i, t) for i, page in enumerate(text.split(reader.BREAK), 1) for _, t in chunk(page)]
                if slow
                else chunk(text)
            )
            self.db.executemany(
                "INSERT INTO chunks(text,path,root,line) VALUES(?,?,?,?)",
                [(t, rel, root, line) for line, t in parts],
            )
            self.db.execute("INSERT INTO files VALUES(?,?,?)", (root, rel, h))
            n["indexed"] += 1
            if slow:
                self.db.commit()  # keeps what is done, and lets other processes write meanwhile
        for gone in set(known) - seen:
            self._drop(root, gone)
            n["removed"] += 1
        self.db.commit()
        return n

    async def embed_missing(self, folder: Path, model: str, embed: Embed) -> int:
        rows = self.db.execute(
            "SELECT rowid,text FROM chunks WHERE root=? AND rowid NOT IN (SELECT chunk FROM vectors WHERE model=?)",
            (str(folder.resolve()), model),
        ).fetchall()
        for i in range(0, len(rows), 16):
            batch = rows[i : i + 16]
            for (rowid, _), v in zip(batch, await embed([prefixes(model)[1] + t for _, t in batch]), strict=True):
                size = math.sqrt(sum(x * x for x in v)) or 1.0
                blob = array("f", [x / size for x in v]).tobytes()
                self.db.execute("INSERT OR REPLACE INTO vectors VALUES(?,?,?)", (rowid, model, blob))
            self.db.commit()
        return len(rows)

    async def query_vector(self, question: str, model: str, embed: Embed) -> list[float]:
        return (await embed([prefixes(model)[0] + question]))[0]

    def search(
        self, folder: Path, query: str, k: int = 6, vector: list[float] | None = None, model: str = ""
    ) -> list[tuple[str, int, str]]:
        """Keyword search, merged with vector search by reciprocal rank when a query vector is given."""
        root = str(folder.resolve())
        words = [w for w in re.findall(r"\w+", query.lower()) if w not in STOP]
        ranks: dict[int, float] = {}
        if words:
            match = " OR ".join(f'"{w}"' for w in words)
            q = "SELECT rowid FROM chunks WHERE chunks MATCH ? AND root=? ORDER BY bm25(chunks) LIMIT 30"
            for i, (rowid,) in enumerate(self.db.execute(q, (match, root))):
                ranks[rowid] = 1 / (60 + i)
        if vector:
            size = math.sqrt(sum(x * x for x in vector)) or 1.0
            unit = [x / size for x in vector]
            scored = []
            q = "SELECT v.chunk,v.vec FROM vectors v JOIN chunks c ON c.rowid=v.chunk WHERE c.root=? AND v.model=?"
            for rowid, blob in self.db.execute(q, (root, model)):
                scored.append((sum(a * b for a, b in zip(unit, array("f", blob))), rowid))
            for i, (_, rowid) in enumerate(sorted(scored, reverse=True)[:30]):
                ranks[rowid] = ranks.get(rowid, 0) + 1 / (60 + i)
        best = sorted(ranks, key=lambda r: -ranks[r])[:k]
        return [self.db.execute("SELECT path,line,text FROM chunks WHERE rowid=?", (r,)).fetchone() for r in best]


def prefixes(model: str) -> tuple[str, str]:
    return PREFIX.get(model.split(":")[0], ("", ""))


async def rerank(
    question: str, hits: list[tuple[str, int, str]], ask: Callable[[Request], Awaitable[str]]
) -> list[tuple[str, int, str]]:
    """Let the chat model reorder passages. Only its numbers are used, and nothing is dropped."""
    listing = "\n\n".join(f"({i}) {' '.join(t.split())[:500]}" for i, (_, _, t) in enumerate(hits, 1))
    prompt = f"Question: {question}\nWhich numbered passages help answer it? Reply with their numbers only, best first."
    try:
        got = await ask(Request(prompt=prompt, context=listing, tier=Tier.private, task="summary"))
    except ProviderError:
        return hits
    order = [int(n) - 1 for n in re.findall(r"\d+", got)]
    first = [i for i in dict.fromkeys(order) if 0 <= i < len(hits)]
    return [hits[i] for i in [*first, *(i for i in range(len(hits)) if i not in first)]]


def place(path: str, line: int) -> str:
    """Where a passage is, as a person would say it. Line is a page in a PDF, and 0 for things that are not files."""
    if not line or reader.is_picture(path):
        return path
    return f"{path}, page {line}" if reader.reads(path) else f"{path}:{line}"


def as_context(hits: list[tuple[str, int, str]]) -> str:
    return "\n\n".join(f"[{place(path, line)}]\n{text}" for path, line, text in hits)
