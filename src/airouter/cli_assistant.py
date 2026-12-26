"""Commands for the assistant: today, reminders, and connecting Mail and Calendar."""

from __future__ import annotations

from datetime import datetime

import typer

from .assistant import desk, reminders, write
from .config import PROJECT_CONFIG, find_config_dir, set_policy
from .session import Session, app, clean, confirm, fail

WHAT = (
    "Connect the assistant to the Mail, Calendar and Reminders apps on this Mac.\n"
    "It reads the last {days} days of the inbox and sent mail, events up to two weeks ahead, and open reminders.\n"
    "A copy stays on this Mac, in a file only you can open. Only models on this Mac read it.\n"
    "It cannot send, change or delete anything. macOS will ask you as well, once for each app."
)


def when_text(ts: float | None, now: datetime) -> str:
    if not ts:
        return "no date"
    t = datetime.fromtimestamp(ts)
    days = (t.date() - now.date()).days
    return f"{ {0: 'today', 1: 'tomorrow'}.get(days, f'{t:%a %d %b}') } {t:%H:%M}"


def switch(s: Session, on: bool) -> None:
    folder = find_config_dir()
    if folder == PROJECT_CONFIG:
        raise ValueError("this copy still uses the shipped defaults. Run ask init first, it makes your own settings")
    set_policy(folder / "policy.toml", {"assistant.enabled": on})
    s.store.audit(f"assistant {'connected' if on else 'disconnected'}")
    if not on:
        desk.forget()


def report(s: Session) -> list[str]:
    d = desk.Desk(s)
    try:
        got = f"{len(d.mails())} mails, {len(d.events())} events, {len(d.todos())} reminders"
        return [got, *(f"{k.capitalize()}: {v}" for k, v in d.get("problems", {}).items())]
    finally:
        d.close()


@app.command()
def assistant(action: str = typer.Argument("status", help="status, connect, refresh or off")):
    """Let Hearth read Mail, Calendar and Reminders on this Mac. It can never send or change anything."""
    s = Session()
    on = desk.settings(s)["enabled"]
    try:
        if action == "status":
            typer.echo("connected" if on else "not connected. To connect: ask assistant connect")
            if on:
                typer.echo("\n".join(report(s)))
        elif action == "connect":
            if not confirm(WHAT.format(days=desk.settings(s)["mail_days"])):
                raise fail("nothing changed")
            switch(s, True)
            s = Session()
            typer.echo("Answer the questions macOS shows now. Keep the Mail app open.")
            if why := desk.refresh(s, ask=True):
                raise fail(why)
            typer.echo("\n".join([*report(s), "See your day with: ask today"]))
        elif action == "refresh":
            if why := desk.refresh(s, ask=True):
                raise fail(why)
            typer.echo("\n".join(report(s)))
        elif action == "off":
            switch(s, False)
            typer.echo("disconnected, and the copy of your mail and calendar is deleted")
        else:
            raise fail("use: ask assistant connect, refresh, off or status", 2)
    except (OSError, ValueError) as e:
        raise fail(str(e)) from e


@app.command()
def today():
    """Your day: meetings, mail that needs you, promises and reminders."""
    s, now = Session(), datetime.now()
    if desk.settings(s)["enabled"] and (why := desk.refresh(s)):
        typer.echo(why, err=True)
    d = desk.Desk(s)
    try:
        v = write.view(s, d, now)
    finally:
        d.close()
    if not v["connected"]:
        typer.echo("Mail and Calendar are not connected. To connect: ask assistant connect\n", err=True)
    else:
        typer.echo(clean(v["brief"]) + "\n")
    typer.echo(clean(write.facts(v)))


@app.command()
def remind(
    text: list[str] = typer.Argument(None, help='For example: call Ravi tomorrow 5pm, or "water plants every Monday"'),
    done: int = typer.Option(None, "--done", help="Finish the reminder with this number"),
):
    """Add a reminder in plain words, or list them."""
    s, now = Session(), datetime.now()
    if done is not None:
        reminders.done(s.store, done, now)
    elif text:
        rid = reminders.add(s.store, " ".join(text), now)
        r = next(x for x in reminders.open_(s.store) if x["id"] == rid)
        typer.echo(clean(f"{r['text']}, {when_text(r['due'], now)}" + (f", every {r['every']}" if r["every"] else "")))
        return
    rows = reminders.open_(s.store)
    for r in rows:
        typer.echo(clean(f"{r['id']:>3}  {when_text(r['due'], now):18} {r['text']}"))
    if not rows:
        typer.echo("no reminders")
