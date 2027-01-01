"""Commands for what earlier conversations give to new ones."""

from __future__ import annotations

import re

import typer

from . import context
from .config import PROJECT_CONFIG, find_config_dir, set_policy
from .session import Session, app, clean, fail
from .store import graph

memory_app = typer.Typer(help="Notes from earlier chats, for questions in new ones.", invoke_without_command=True)
app.add_typer(memory_app, name="memory")


def enabled(s: Session) -> bool:
    return s.save and bool(s.policy.get("memory", {}).get("enabled", True))


def switch(s: Session, on: bool) -> None:
    folder = find_config_dir()
    if folder == PROJECT_CONFIG:
        raise ValueError("this copy still uses the shipped defaults. Run ask init first, it makes your own settings")
    set_policy(folder / "policy.toml", {"memory.enabled": on})
    s.store.audit(f"notes from earlier chats {'on' if on else 'off'}")


def _there(s: Session, ref: str) -> str:
    if not re.fullmatch(r"(?:answer|note):[0-9]{1,15}", ref) or not context.label(s.store.db, ref):
        raise ValueError("there is no such answer or note")
    return ref


def decide(s: Session, action: str, ref: str, new: str = "") -> str:
    """Pin, unpin, or say that something newer took its place. Only a person calls this, never a model."""
    db, ref = s.store.db, _there(s, ref)
    if action == "pin":
        graph.join(db, graph.ME, "pinned", ref)
        note = "Pinned. It is kept for good, and found before others."
    elif action == "unpin":
        graph.cut(db, graph.ME, "pinned", ref)
        note = "No longer pinned."
    elif action == "replaced":
        if _there(s, new) == ref:
            raise ValueError("something cannot replace itself")
        graph.cut(db, ref, "replaces", new)  # the other way round was a mistake, then
        graph.join(db, new, "replaces", ref)
        note = "Noted. From now on only the newer one is used, unless you ask about the past."
    elif action == "restore":
        db.execute("DELETE FROM edge WHERE kind='replaces' AND dst=?", (ref,))
        note = "Both are used again."
    else:
        raise ValueError("no such action")
    db.commit()
    return note


@memory_app.callback()
def status(ctx: typer.Context) -> None:
    """Show whether it is on, and what is pinned or replaced."""
    if ctx.invoked_subcommand:
        return
    s = Session()
    if not s.save:
        typer.echo("off, since history is off in Settings")
    elif enabled(s):
        typer.echo("on. Private questions get fitting notes from your earlier private chats, on this Mac only.")
        typer.echo(
            "For a public question, add --memory. It then gets notes from public chats only. Turn off: ask memory off"
        )
    else:
        typer.echo("off. Turn it on with: ask memory on")
    db = s.store.db
    for ref in sorted(graph.pinned(db)):
        typer.echo(f"pinned    {ref.replace(':', ' ')}  {_title(s, ref)}")
    for old, new in sorted(graph.replaced(db).items()):
        typer.echo(f"replaced  {old.replace(':', ' ')}, by {new.replace(':', ' ')}  {_title(s, new)}")


def _title(s: Session, ref: str) -> str:
    kind, _, n = ref.partition(":")
    q = "SELECT text FROM notes" if kind == "note" else "SELECT json_extract(request,'$.prompt') FROM answers"
    row = s.store.db.execute(f"{q} WHERE id=?", (int(n),)).fetchone()
    return clean(" ".join(row[0].split())[:80]) if row else "deleted"


def _act(action: str, ref: int, note: bool, new: int | None = None) -> None:
    s, kind = Session(), "note" if note else "answer"
    try:
        typer.echo(decide(s, action, f"{kind}:{ref}", f"{kind}:{new}"))
    except ValueError as e:
        raise fail(str(e)) from e


NOTE = typer.Option(False, "--note", help="The number is from: ask note")


@memory_app.command()
def on() -> None:
    """Give private questions fitting notes from earlier private chats."""
    _switch(True)


@memory_app.command()
def off() -> None:
    """Every chat stands alone again."""
    _switch(False)


def _switch(value: bool) -> None:
    try:
        switch(Session(), value)
    except (OSError, ValueError) as e:
        raise fail(str(e)) from e
    typer.echo("on" if value else "off. Nothing was deleted")


@memory_app.command()
def pin(number: int = typer.Argument(..., help="From: ask history"), note: bool = NOTE) -> None:
    """Keep an answer for good, and find it before others."""
    _act("pin", number, note)


@memory_app.command()
def unpin(number: int, note: bool = NOTE) -> None:
    """Let it go with the others again."""
    _act("unpin", number, note)


@memory_app.command()
def replaced(old: int, new: int, note: bool = NOTE) -> None:
    """Say that NEW took the place of OLD, so that only NEW is used."""
    _act("replaced", old, note, new)


@memory_app.command()
def restore(old: int, note: bool = NOTE) -> None:
    """Take that back, and use both again."""
    _act("restore", old, note)


@memory_app.command()
def rebuild() -> None:
    """Make the links again from the saved answers. What you pinned or replaced stays."""
    typer.echo(f"{graph.rebuild(Session().store.db)} links")


@memory_app.command()
def measure() -> None:
    """Measure on made up chats what a model would be given. Nothing of yours is used, and no model."""
    from . import membench
    from .evals import EVAL_DIR
    from .types import ModelEntry

    m = ModelEntry(id="ollama/any", provider="ollama", tiers=[], quality=3)
    names = ["tune", "sealed", "second"]
    paths = {n: EVAL_DIR / "context" / f"{n}.toml" for n in names}
    typer.echo(f"{'questions':10}{'right text':>11}{'tokens':>8}{'out of date':>13}{'not needed':>12}{'slowest':>9}")
    for n in names:
        r = membench.run(paths[n], [paths[x] for x in names if x != n], membench.card_for(m, context.Settings()))
        size = sum(r.chars) / max(1, len(r.chars)) / 4
        typer.echo(f"{n:10}{r.share:>11.0%}{size:>8.0f}{len(r.stale):>13}{len(r.needless):>12}{max(r.ms):>6.0f} ms")
