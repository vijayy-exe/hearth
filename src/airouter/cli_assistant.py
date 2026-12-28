"""Commands for the assistant: today, reminders, and connecting Mail and Calendar."""

from __future__ import annotations

import time
from datetime import datetime

import typer

from . import secrets
from .assistant import desk, gmail, reminders, write
from .config import PROJECT_CONFIG, find_config_dir, set_policy
from .session import Session, app, clean, confirm, fail

WHAT = (
    "Connect the assistant to the Mail, Calendar and Reminders apps on this Mac.\n"
    "It reads the last {days} days of the inbox and sent mail, events up to two weeks ahead, and open reminders.\n"
    "A copy stays on this Mac, in a file only you can open. Only models on this Mac read it.\n"
    "It cannot send, change or delete anything. macOS will ask you as well, once for each app."
)

GMAIL = (
    "Read mail straight from Gmail, without the Mail app.\n"
    "This makes Hearth connect to imap.gmail.com with an app password, which you make in your Google account at\n"
    "https://myaccount.google.com/apppasswords. That needs 2-Step Verification.\n"
    "The password is kept in the Keychain. It opens all of your mail, so do not share it. You can revoke it there.\n"
    "Hearth reads the last {days} days of inbox and sent mail. It has no code to send, change or delete any.\n"
    "A copy stays on this Mac, and only models on this Mac read it."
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
        if desk.settings(s)["gmail"]:
            set_policy(folder / "policy.toml", {"assistant.gmail": False})
        secrets.delete_secret(gmail.LOGIN)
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


@app.command("gmail")
def gmail_command(action: str = typer.Argument("status", help="status, on or off")):
    """Read mail straight from Gmail, without the Mail app. Hearth can only read it."""
    s = Session()
    cfg = desk.settings(s)
    policy = find_config_dir() / "policy.toml"
    if action not in ("status", "on", "off"):
        raise fail("use: ask gmail on, off or status", 2)
    if action == "status":
        on = cfg["enabled"] and cfg["mail"] and cfg["gmail"]
        typer.echo("mail comes straight from Gmail" if on else "off. To read Gmail directly: ask gmail on")
        return
    if policy.parent == PROJECT_CONFIG:
        raise fail("this copy still uses the shipped defaults. Run ask init first, it makes your own settings")
    if action == "off":
        # Mail is off as well then, since a yes to Gmail was not a yes to the Mail app
        set_policy(policy, {"assistant.gmail": False, "assistant.mail": False})
        secrets.delete_secret(gmail.LOGIN)
        d = desk.Desk(s)
        d.db.execute("DELETE FROM items WHERE kind='mail'")
        d.db.commit()
        d.close()
        s.store.audit("gmail disconnected")
        typer.echo("off. The saved password and the copy of your mail are deleted")
        typer.echo("The app password still exists at Google. Remove it at https://myaccount.google.com/apppasswords")
        typer.echo("To read mail from the Mail app instead, turn on Mail on the Settings page")
        return
    if not confirm(GMAIL.format(days=cfg["mail_days"])):
        raise fail("nothing changed")
    address = typer.prompt("Gmail address", default="", show_default=False).strip()
    if not gmail.ADDRESS.fullmatch(address):
        raise fail("not saved: that is not an email address")
    password = "".join(typer.prompt("App password, nothing will show", hide_input=True).split())
    if not gmail.PASSWORD.fullmatch(password):
        raise fail("not saved: an app password has 16 letters. It is not the password of your Google account")
    try:
        gmail.leave(gmail.sign_in((address, password)))
    except gmail.GmailError as e:
        raise fail(f"not saved. {desk.STATES[str(e)]}") from None
    try:
        secrets.set_secret(gmail.LOGIN, f"{address} {password}")
        # Only mail, unless the rest was connected before
        rest = {} if cfg["enabled"] else {"assistant.calendar": False, "assistant.reminders": False}
        set_policy(policy, {"assistant.enabled": True, "assistant.mail": True, "assistant.gmail": True, **rest})
    except (RuntimeError, ValueError, OSError) as e:
        raise fail(str(e)) from None
    s.store.audit("gmail connected")
    s, began = Session(), time.monotonic()
    d = desk.Desk(s)
    d.put("refused", False)
    d.close()
    if why := desk.refresh(s):
        typer.echo(why)
    typer.echo("\n".join([f"connected, read in {time.monotonic() - began:.1f} seconds", *report(s)]))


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
