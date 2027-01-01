"""Commands for saved conversations and projects."""

from __future__ import annotations

import asyncio
import shutil
import textwrap
import time
from pathlib import Path

import typer

from . import projects, talk
from .providers.base import ProviderError
from .session import Session, app, clean, confirm, fail
from .types import Request, Tier

project_app = typer.Typer(help="Folders with their own tier, models and notes.", no_args_is_help=True)
app.add_typer(project_app, name="project")


@app.command()
def history(
    words: list[str] = typer.Argument(None, help="Words to search for, or one answer number to show"),
    n: int = typer.Option(20, "-n"),
    save: Path = typer.Option(None, "--save", help="With a number: write that whole conversation as markdown"),
):
    """Search past questions and answers."""
    s = Session()
    if words and len(words) == 1 and words[0].isdigit():
        try:
            a = talk.get(s.store, int(words[0]))
            if save:
                typer.echo(f"wrote {talk.export_markdown(s.store, a['chat'], save)}")
                return
        except (talk.TalkError, OSError) as e:
            raise fail(str(e)) from e
        typer.echo(clean(f"{a['model']}, {a['tier']}\n\n{a['request'].prompt}\n\n{a['answer']}"))
        return
    for a in talk.search(s.store, " ".join(words or []), n):
        when = time.strftime("%m-%d %H:%M", time.localtime(a["ts"]))
        mark = {1: "+", -1: "-"}.get(a["rating"], " ")
        typer.echo(clean(f"{a['id']:>5}{mark} {when} {a['tier']:8} {' '.join(a['prompt'].split())[:90]}"))


@app.command()
def forget(answer: int = typer.Argument(..., help="The number of any answer in it, from: ask history")):
    """Delete one whole conversation from this Mac."""
    s = Session()
    try:
        a = talk.get(s.store, answer)
        n = s.store.db.execute("SELECT count(*) FROM answers WHERE chat=?", (a["chat"],)).fetchone()[0]
        about = f"{n} question{'s' * (n != 1)} with {'its answer' if n == 1 else 'their answers'}"
        show = f"Delete this conversation, {about}. This cannot be undone.\n  {a['request'].prompt[:200]}"
        if not confirm(show):
            raise fail("nothing was deleted")
        talk.forget(s.store, a["chat"])
    except talk.TalkError as e:
        raise fail(str(e)) from e
    typer.echo("deleted. Backups keep a copy until they are replaced, after about a week")


@app.command()
def again(
    answer: int = typer.Argument(None, help="Answer number, the last one if left out"),
    model: str = typer.Option(None, "--model"),
    prompt: str = typer.Option(None, "--prompt", help="Reworded question"),
):
    """Ask a saved question again, reworded or with another model. The privacy tier stays."""
    s = Session()
    try:
        asyncio.run(s.show(talk.again(s.store, answer, model, prompt), use_cache=False))
    except (talk.TalkError, ProviderError) as e:
        raise fail(str(e)) from e


def side_by_side(left: tuple[str, str], right: tuple[str, str], width: int) -> str:
    if width < 100:
        return "\n\n".join(f"== {t}\n{b}" for t, b in (left, right))
    col = (width - 3) // 2

    def wrap(title: str, body: str) -> list[str]:
        return [title, "-" * col] + [w for ln in body.splitlines() for w in textwrap.wrap(ln, col) or [""]]

    a, b = wrap(*left), wrap(*right)
    a, b = a + [""] * (len(b) - len(a)), b + [""] * (len(a) - len(b))
    return "\n".join(f"{x:<{col}} | {y}" for x, y in zip(a, b, strict=True))


@app.command()
def compare(
    prompt: str,
    models: str = typer.Option(..., "--models", help="Two allowlist ids, separated by a comma"),
    public: bool = typer.Option(False, "--public"),
):
    """Ask two models the same question, one after the other, and show both answers."""
    s, ids = Session(), [m.strip() for m in models.split(",")]
    if len(ids) != 2 or ids[0] == ids[1]:
        raise fail("name two different models", 2)

    async def go() -> list[tuple[str, str]]:
        out = []
        for mid in ids:
            req = Request(prompt=prompt, model=mid, tier=Tier.public if public else Tier.private)
            began = time.time()
            text = "".join([c async for c in s.answer(req, False)])
            aid = talk.get(s.store)["id"] if s.save else "unsaved"
            out.append((f"{mid} [{aid}] {time.time() - began:.1f}s", clean(text)))
        return out

    try:
        a, b = asyncio.run(go())
    except ProviderError as e:
        raise fail(str(e)) from e
    typer.echo(side_by_side(a, b, shutil.get_terminal_size().columns))
    typer.echo("\nRate one with: ask thumbs up --id NUMBER")


@project_app.command("add")
def project_add(
    name: str,
    folder: Path,
    tier: Tier = typer.Option(Tier.private, "--tier"),
    allow: list[Path] = typer.Option([], "--allow", help="Another folder files may come from"),
    prefer: list[str] = typer.Option([], "--prefer", help="Preferred model id"),
):
    """Add a project, or change it. Notes are kept."""
    s = Session()
    known = {m.id for m in s.allow}
    if odd := [m for m in prefer if m not in known]:
        raise fail(f"{odd[0]} is not in the allowlist", 2)
    try:
        old = {p.name: p.notes for p in projects.every(s.store)}
        more = [str(f.expanduser().resolve()) for f in allow]
        where = str(folder.expanduser().resolve())
        p = projects.Project(name=name, folder=where, tier=tier, folders=more, prefer=prefer, notes=old.get(name, ""))
        projects.save(s.store, p)
    except projects.ProjectError as e:
        raise fail(str(e)) from e
    typer.echo(f'saved. Use it with: ask --project {name} "question"')


@project_app.command("list")
def project_list():
    for p in projects.every(Session().store):
        typer.echo(
            f"{p.name:16} {p.tier.value:8} {p.folder}" + (f"  prefers {', '.join(p.prefer)}" if p.prefer else "")
        )


@project_app.command("note")
def project_note(name: str, text: str = typer.Argument(None, help="Leave out to show the notes"), clear: bool = False):
    """Background that goes with every question in the project, up to the project's own tier."""
    s = Session()
    try:
        p = projects.load(s.store, name)
        if text or clear:
            p.notes = "" if clear else f"{p.notes}\n{text}".strip()
            projects.save(s.store, p)
    except projects.ProjectError as e:
        raise fail(str(e)) from e
    typer.echo(clean(p.notes) or "no notes")


@project_app.command("remove")
def project_remove(name: str):
    """Forget a project's settings and notes. The folder is not touched."""
    try:
        projects.remove(Session().store, name)
    except projects.ProjectError as e:
        raise fail(str(e)) from e
    typer.echo("removed")
