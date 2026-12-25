"""Work with saved conversations: search, ask again, compare, export."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .providers.base import user_text
from .store.db import Store
from .types import Request, Tier

HISTORY_CHARS = 12_000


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


def carry_on(store: Store, chat: str) -> tuple[Tier | None, list[dict[str, str]], bool]:
    """Tier, history and whether untrusted text was read, to continue a saved conversation."""
    row = store.db.execute(
        "SELECT tier,request,answer FROM answers WHERE chat=? AND chat!='' AND replaced=0 ORDER BY id DESC LIMIT 1",
        (chat,),
    ).fetchone()
    if not row:
        return None, [], False
    req = Request.model_validate(json.loads(row[1]))
    turn = [
        {
            "role": "user",
            "content": user_text(req.prompt, "(a long text, read in pieces)" if req.long else req.context),
        },
        {"role": "assistant", "content": row[2]},
    ]
    return Tier(row[0]), trim([*req.history, *turn]), req.untrusted or req.long or bool(req.context)


def trim(history: list[dict[str, str]]) -> list[dict[str, str]]:
    while history and sum(len(h["content"]) for h in history) > HISTORY_CHARS:
        history = history[2:]
    return history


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
