"""Work with saved conversations: search, ask again, compare, export."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .longread import split
from .providers.base import DOCUMENT, user_text
from .store.db import Store
from .types import EXPOSURE, Request, Tier
from .wording import excerpt

HISTORY_CHARS = 12_000
LOCAL_CHARS = 4_000  # of earlier turns for a model on this Mac, which reads all of them again for each question
PIECE = 500  # characters of a long file that are kept or left out together
MIN_FILE = 2_000  # a smaller part of a file says too little
CUT_FILE = 6_000  # what a file that does not fit is cut to. More of it only takes longer to read
SHORTENED = "(This file is long. Here are its beginning and the parts that match the question.)"


class TalkError(Exception):
    pass


def get(store: Store, aid: int | None = None) -> dict:
    """One saved answer, the newest when no id is given."""
    where, args = ("id=?", (aid,)) if aid is not None else ("source!='job' ORDER BY id DESC LIMIT 1", ())
    cur = store.db.execute(f"SELECT * FROM answers WHERE {where}", args)
    row = cur.fetchone()
    if not row:
        raise TalkError(f"no answer {aid}" if aid is not None else "there is no saved answer yet")
    d = dict(zip([c[0] for c in cur.description], row, strict=True))
    d["request"] = Request.model_validate(json.loads(d["request"])).model_copy(update={"tier": Tier(d["tier"])})
    return d


def search(store: Store, words: str = "", limit: int = 20, before: int | None = None) -> list[dict]:
    """Newest first. Every word must appear in the question or the answer."""
    args: list[str | int] = []
    q = "SELECT id,ts,model,tier,task,request,answer,rating,chat FROM answers WHERE replaced=0"
    for w in words.split():
        like = "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        q += " AND (json_extract(request,'$.prompt') LIKE ? ESCAPE '\\' OR answer LIKE ? ESCAPE '\\')"
        args += [like, like]
    if before:
        q += " AND id<?"
        args.append(before)
    names = ("id", "ts", "model", "tier", "task", "prompt", "answer", "rating", "chat")
    rows = store.db.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
    return [{**dict(zip(names, r, strict=True)), "prompt": json.loads(r[5])["prompt"]} for r in rows]


def carry_on(store: Store, chat: str, prompt: str = "") -> tuple[Tier | None, list[dict[str, str]], bool]:
    """Tier, history and whether untrusted text was read, to continue a saved conversation.

    All of it is read again each time, so that a turn from long ago can come back when a question is about it."""
    q = (
        "SELECT tier,json_extract(request,'$.prompt'),json_extract(request,'$.context'),json_extract(request,'$.long'),"
        "json_extract(request,'$.untrusted'),answer FROM answers WHERE chat=? AND chat!='' AND replaced=0 ORDER BY id"
    )
    rows = store.db.execute(q, (chat,)).fetchall()
    if not rows:
        return None, [], False
    turns, untrusted, now = [], False, Tier(rows[-1][0])
    for tier, asked, context, long, marked, answer in rows:
        if EXPOSURE[now] > EXPOSURE[Tier(tier)]:
            continue  # it was asked under a stricter tier than this conversation has now
        untrusted = untrusted or bool(marked or long or context)
        kept = "(a long text, read in pieces)" if long else context or ""
        turns += [{"role": "user", "content": user_text(asked, kept)}, {"role": "assistant", "content": answer}]
    return now, window(turns, prompt, HISTORY_CHARS), untrusted


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 3 or any(c.isdigit() for c in w)}


def parts(text: str, prompt: str, room: int) -> str:
    """The beginning of a long text and the pieces that share rare words with the question, in their order."""
    if len(text) <= room:
        return text
    pieces = split(text, PIECE)
    said = [_words(p) for p in pieces]
    worth = {w: 1 / n for w in _words(prompt) if (n := sum(w in s for s in said))}
    score = [sum(v for w, v in worth.items() if w in s) for s in said]
    left, keep = room - len(SHORTENED) - 2, set()
    for i in sorted(range(len(pieces)), key=lambda i: (i > 0, -score[i], i)):
        need = len(pieces[i]) + 5
        if need <= left:
            keep.add(i)
            left -= need
    out = [SHORTENED]
    for i in sorted(keep):
        out.append(pieces[i] if i - 1 in keep or not i else f"[…]\n{pieces[i]}")
    return "\n".join(out)


def _shorten(content: str, prompt: str, room: int) -> str:
    """A turn whose document has only the parts that fit. The rest of the turn stays as it is."""
    head, _, rest = content.partition(f"{DOCUMENT}\n")
    data, _, tail = rest.partition("\n")  # a JSON string has no line break of its own
    left, text = room - len(content) + len(data), json.loads(data)
    size = left
    while len(cut := json.dumps(parts(text, prompt, size), ensure_ascii=False)) > left and size > PIECE:
        size -= max(len(cut) - left, PIECE // 2)  # quotes and line breaks take more room in JSON
    return f"{head}{DOCUMENT}\n{cut}\n{tail}"


def window(history: list[dict[str, str]], prompt: str, room: int) -> list[dict[str, str]]:
    """What a model reads of a conversation: the newest turn, attached files, then the turns that share words with the
    question, then the short form of the others, newest first. The saved conversation stays whole."""
    if sum(len(h["content"]) for h in history) <= room:
        return history
    turns = [history[i : i + 2] for i in range(0, len(history), 2)]
    size = [sum(len(h["content"]) for h in t) for t in turns]
    last = len(turns) - 1
    keep, files = {last}, HISTORY_CHARS  # files may take more than the room of a model on this Mac
    for i in range(last, -1, -1):
        if DOCUMENT not in turns[i][0]["content"]:
            files -= size[i] if i == last else 0
            continue
        if size[i] > files > MIN_FILE:
            ask, answer = turns[i]
            short = _shorten(ask["content"], prompt, min(CUT_FILE, max(files - len(answer["content"]), MIN_FILE)))
            turns[i] = [{**ask, "content": short}, answer]
            size[i] = len(short) + len(answer["content"])
        if i == last or size[i] <= files:
            keep.add(i)
            files -= size[i]
    asked = _words(prompt)
    said = [_words(" ".join(h["content"] for h in t)) for t in turns]
    common = {w for w in asked if sum(w in s for s in said) > max(2, len(turns) // 2)}  # says little about any one turn
    left = room - sum(size[i] for i in keep)
    for i in sorted(set(range(last)) - keep, key=lambda i: (-len((asked - common) & said[i]), i > 0, -i)):
        if DOCUMENT in turns[i][0]["content"]:
            continue
        fits = (asked - common) & said[i]
        if not fits or size[i] > left // 2:  # what was said then, and the part of the answer that matters
            most = (800, 800) if fits else (400, 160)
            turns[i] = [
                {**h, "content": excerpt(h["content"], sorted(fits), n, True)}
                for h, n in zip(turns[i], most, strict=True)
            ]
            size[i] = sum(len(h["content"]) for h in turns[i])
        if size[i] <= left:
            keep.add(i)
            left -= size[i]
    return [h for i in sorted(keep) for h in turns[i]]


def recent(history: list[dict[str, str]], prompt: str) -> list[dict[str, str]]:
    """What a model on this Mac reads of a long conversation, since it reads slowly."""
    return window(history, prompt, LOCAL_CHARS)


def forget(store: Store, chat: str) -> int:
    """Delete one conversation, and the copies of it that other tables hold. Backups keep theirs until they rotate."""
    db = store.db
    asked = "json_extract(request,'$.prompt')"  # a comparison is kept without a conversation
    q = f"SELECT id,answer FROM answers WHERE chat=?1 OR (chat='' AND {asked} IN (SELECT {asked} FROM answers WHERE chat=?1))"
    rows = db.execute(q, (chat,)).fetchall() if chat else []
    if not rows:
        raise TalkError("no such conversation")
    db.commit()
    db.execute("PRAGMA secure_delete=ON")
    db.executemany("DELETE FROM cache WHERE response=?", [(a,) for _, a in rows])
    db.executemany("DELETE FROM eval_cases WHERE id=?", [(f"flagged-{i}",) for i, _ in rows])
    db.execute("DELETE FROM jobs WHERE json_extract(request,'$.chat')=? AND status!='running'", (chat,))
    db.executemany("DELETE FROM answers WHERE id=?", [(i,) for i, _ in rows])
    db.commit()
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    return len(rows)


def again(store: Store, aid: int | None, model: str | None, prompt: str | None) -> Request:
    """The same question in the same tier. A private question can never be moved to a cloud model this way."""
    old = get(store, aid)
    return old["request"].model_copy(update={"model": model, "prompt": prompt or old["request"].prompt})


def replace_last(store: Store, chat: str) -> None:
    """Hide the answer that the newest one in this conversation took the place of."""
    ids = [
        r[0]
        for r in store.db.execute(
            "SELECT id FROM answers WHERE chat=? AND replaced=0 ORDER BY id DESC LIMIT 2", (chat,)
        )
    ]
    if len(ids) == 2:
        store.db.execute("UPDATE answers SET replaced=1 WHERE id=?", (ids[1],))
        store.db.commit()


def markdown(store: Store, chat: str) -> str:
    rows = store.db.execute(
        "SELECT ts,model,tier,request,answer FROM answers WHERE chat=? AND chat!='' AND replaced=0 ORDER BY id", (chat,)
    ).fetchall()
    if not rows:
        raise TalkError("this conversation has no saved answers")
    out = [f"# Hearth conversation, {time.strftime('%Y-%m-%d %H:%M', time.localtime(rows[0][0]))}"]
    for _, model, tier, raw, answer in rows:
        req = Request.model_validate(json.loads(raw))
        more = f"\n\n*(with {len(req.context):,} characters of attached text)*" if req.context else ""
        out.append(f"## You\n\n{req.prompt}{more}\n\n## {model} ({tier})\n\n{answer}")
    return "\n\n".join(out) + "\n"


def export_markdown(store: Store, chat: str, path: Path) -> Path:
    if path.is_dir() or not path.name:
        raise TalkError("name a file, for example: chat.md")
    text = markdown(store, chat)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as e:
        raise TalkError(f"{path} already exists") from e
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return path
