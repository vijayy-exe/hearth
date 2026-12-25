"""Commands about your data and your accounts: tiers, billing, encryption, retention, export, wipe."""

from __future__ import annotations

import fcntl
from datetime import date, timedelta
from pathlib import Path

import typer

from . import cli_service as service
from .assistant import desk
from .config import db_path, find_config_dir, set_fields
from .policy.engine import check
from .secrets import delete_secret, get_secret, set_secret
from .session import DB_KEY, Session, app, confirm, data_dir, fail
from .store import backup, crypto, upkeep
from .store.db import Store
from .types import Tier

MEANING = {
    Tier.private: "This Mac only. The default.",
    Tier.internal: "This Mac first, then cloud models whose no train policy a person checked in the last 90 days.",
    Tier.public: "Anything enabled. The vendor may keep or use what you send.",
}


@app.command()
def tiers():
    """What each privacy tier means and which models may serve it now."""
    s = Session()
    for t, text in MEANING.items():
        typer.echo(f"{t.value}: {text}")
        for m in s.allow:
            why = check(m, t, s.max_age)
            if not why:
                typer.echo(f"  ok  {m.id}")
            elif m.enabled:
                typer.echo(f"  no  {m.id}: {why}")


@app.command()
def billing(action: str = typer.Argument("show", help="show or confirm")):
    """Days left on each cloud model, or confirm that billing is still off."""
    s = Session()
    cloud = [m for m in s.allow if m.enabled and not m.local]
    if action == "show":
        for (mid, left), m in zip(s.billing(), cloud, strict=True):
            if left is None or left < 0:
                typer.echo(f"{mid}: OFF until you run: ask billing confirm")
            else:
                typer.echo(
                    f"{mid}: {left} days left, off after {date.today() + timedelta(days=left)}. "
                    f"Last confirmed {m.reviewed if m.paid else m.billing_confirmed}"
                )
        if not cloud:
            typer.echo("No cloud model is enabled.")
        return
    if action != "confirm":
        raise fail("use: ask billing, or: ask billing confirm", 2)
    stamp = date.today().isoformat()
    for m in cloud:
        where = m.billing_url or "the vendor's billing page"
        if m.paid:
            text = (
                f"{m.id} charges your account.\nOpen {m.price_url} and check that the price is still ${m.price_in:g} in "
                f"and ${m.price_out:g} out for a million tokens.\n"
                f"This records that you checked on {stamp} and keeps the model on for {s.max_age} days."
            )
        else:
            text = (
                f"{m.id}\nOpen {where} and check that there is no payment method and the plan is free.\n"
                f"This records that you checked on {stamp} and keeps the model on for {s.max_age} days."
            )
        if not confirm(text):
            typer.echo(f"{m.id}: not confirmed, nothing changed")
            continue
        try:
            path = find_config_dir() / "allowlist.toml"
            set_fields(path, {m.id}, {"reviewed": stamp} if m.paid else {"reviewed": stamp, "billing_confirmed": stamp})
        except (OSError, ValueError) as e:
            raise fail(str(e)) from e
        s.store.audit(f"price checked {m.id}" if m.paid else f"billing confirmed off {m.id}")
        typer.echo(f"{m.id}: confirmed until {date.today() + timedelta(days=s.max_age)}")


@app.command()
def encrypt(off: bool = typer.Option(False, "--off", help="Go back to an unencrypted database")):
    """Encrypt the database and indexed text, with a key kept in the Keychain."""
    path = db_path()
    if not path.exists():
        Session()
    now = crypto.is_encrypted(path)
    if now != off:
        typer.echo(f"already {'encrypted' if now else 'not encrypted'}")
        return
    if off:
        text = "Rewrite the database WITHOUT encryption. Anyone who can read your files can then read it."
    else:
        text = (
            "Encrypt the database. The key goes into your Keychain and exists nowhere else.\n"
            "If you lose the Keychain item HEARTH_DB_KEY, your history cannot be recovered.\n"
            "Copies made before this, such as Time Machine backups, stay unencrypted."
        )
    if not confirm(text):
        raise fail("nothing changed")
    key = get_secret(DB_KEY)
    try:
        if not key:
            if off:
                raise crypto.CryptoError(f"{DB_KEY} is not in the Keychain")
            key = crypto.new_key()
            set_secret(DB_KEY, key)
            if get_secret(DB_KEY) != key:  # never encrypt with a key that cannot be read back
                raise crypto.CryptoError("the Keychain did not return the key it was given")
        service.stop()  # an open dashboard would keep the database in use
        desk.forget()  # the copy of mail is read again, encrypted
        crypto.convert(path, key if off else None, None if off else key)
        Store(path, None if off else key).audit("database decrypted" if off else "database encrypted")
    except (crypto.CryptoError, RuntimeError, *crypto.ERRORS) as e:
        raise fail(str(e)) from e
    typer.echo("done, the database is " + ("no longer encrypted" if off else "encrypted"))
    s = Session()
    s.backup(force=True)
    open_copies = [p for p in backup.listing(s.backup_dir) if not crypto.is_encrypted(p)]
    if not off and open_copies:
        names = ", ".join(p.name for p in open_copies)
        if confirm(f"Older backups are not encrypted: {names}\nDelete them for ever? A new encrypted one was made."):
            for p in open_copies:
                p.unlink()
            typer.echo(f"deleted {len(open_copies)} unencrypted backups")


@app.command()
def retention(now: bool = typer.Option(False, "--now", help="Delete what is past its limit now")):
    """How long each kind of data is kept. Change it in config/policy.toml."""
    s = Session()
    limits = {**upkeep.DEFAULTS, **s.policy.get("retention", {})}
    for k, days in limits.items():
        typer.echo(f"{k.removesuffix('_days'):8} {f'{days} days' if days else 'kept for ever'}")
    if now:
        gone = upkeep.prune(s.store, limits, force=True)
        typer.echo("deleted " + ", ".join(f"{n} {k}" for k, n in gone.items()))


@app.command("export")
def export_cmd(path: Path):
    """Write your history, notes, jobs, evals and logs to one JSON file. The file is NOT encrypted."""
    s = Session()
    try:
        n = upkeep.export(s.store, path)
    except FileExistsError as e:
        raise fail(f"{path} already exists") from e
    except OSError as e:
        raise fail(str(e)) from e
    s.store.audit("exported data")
    typer.echo(f"wrote {path}, readable text: " + ", ".join(f"{v} {k}" for k, v in n.items()))


@app.command()
def wipe():
    """Delete all of Hearth's stored data, after you confirm."""
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not confirm(
        f"Delete for ever: questions, answers, notes, jobs, search index, evals, usage and audit log in {folder}.\n"
        "Kept: settings, API keys in the Keychain, delegate worktrees, exports, and backups in the backups folder.\n"
        "This cannot be undone."
    ):
        raise fail("nothing deleted")
    service.stop()
    with (folder / "worker.lock").open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise fail("a background job is running, try again when it is done") from e
        gone = upkeep.wipe(folder)
    delete_secret(DB_KEY)
    typer.echo("deleted " + (", ".join(gone) or "nothing, there was no data"))
