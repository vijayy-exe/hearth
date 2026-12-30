"""Commands for the daemon, its launchd agent, and backups."""

from __future__ import annotations

import asyncio
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

import typer

from . import client, daemon, secrets
from .config import db_path
from .session import Session, app, clean, confirm, data_dir, fail
from .store import backup, crypto

daemon_app = typer.Typer(help="The background process.", no_args_is_help=True)
backup_app = typer.Typer(help="Daily copies of the database.", no_args_is_help=True)
app.add_typer(daemon_app, name="daemon")
app.add_typer(backup_app, name="backup")


def agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{daemon.LABEL}.plist"


def health() -> dict | None:
    try:
        return asyncio.run(client.call("health"))
    except client.Unavailable:
        return None


def start() -> bool:
    """Start it detached and wait until it answers."""
    if health():
        return True
    secrets.ensure_secret(daemon.TOKEN)
    subprocess.Popen(
        [sys.executable, "-m", "airouter", "daemon", "run"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(60):
        time.sleep(0.15)
        if health():
            return True
    return False


def stop() -> bool:
    try:
        asyncio.run(client.call("stop"))
        return True
    except client.Unavailable:
        return False


@daemon_app.command("run")
def daemon_run(idle: float = typer.Option(daemon.IDLE, "--idle", help="Stop after this many quiet seconds")):
    """Run in the foreground. launchd uses this."""
    raise typer.Exit(daemon.serve(idle))


@daemon_app.command("start")
def daemon_start():
    """Start it in the background now. It stops by itself after 15 quiet minutes."""
    if not start():
        raise fail("it did not start, see: ask daemon logs")
    typer.echo("running")


@daemon_app.command("stop")
def daemon_stop():
    typer.echo("stopped" if stop() else "was not running")


@daemon_app.command("status")
def daemon_status():
    h = health()
    if not h:
        typer.echo("not running. Questions still work, they are answered in the terminal process.")
    else:
        typer.echo(f"running, pid {h['pid']}, up {h['uptime']}s, {h['served']} questions answered")
    typer.echo(f"launchd agent: {'installed' if agent_path().exists() else 'not installed'}")


@daemon_app.command("logs")
def daemon_logs(n: int = typer.Option(40, "-n")):
    path = data_dir() / "logs" / "daemon.log"
    typer.echo(clean("\n".join(path.read_text().splitlines()[-n:])) if path.exists() else "no log yet")


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], check=False, capture_output=True, text=True, timeout=30)


def install_agent() -> None:
    """Write the agent and load it. Running it again replaces the old one."""
    secrets.ensure_secret(daemon.TOKEN)
    stop()
    load_agent(agent_path(), daemon.plist(daemon.dashboard_port(Session().policy)))


def load_agent(path: Path, plist: dict) -> None:
    """Add a login item and start it. An older one with that name is replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.touch(0o600)
    path.write_bytes(plistlib.dumps(plist))
    launchctl("bootout", f"gui/{os.getuid()}/{plist['Label']}")
    for _ in range(20):  # launchd needs a moment to forget the old one
        r = launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
        if r.returncode == 0:
            return
        time.sleep(0.25)
    path.unlink()
    raise RuntimeError(f"launchd refused the agent: {r.stderr.strip()}")


def unload_agent(path: Path) -> bool:
    launchctl("bootout", f"gui/{os.getuid()}/{path.stem}")
    found = path.exists()
    path.unlink(missing_ok=True)
    return found


def remove_agent() -> bool:
    found = unload_agent(agent_path())
    daemon.socket_path().unlink(missing_ok=True)
    return found


@daemon_app.command("install")
def daemon_install():
    """Let macOS start Hearth at login and whenever it is needed."""
    if not confirm(
        f"Add a login item: {agent_path()}\nmacOS starts Hearth at login, on use, and hourly for jobs and backups."
    ):
        raise fail("nothing changed")
    try:
        install_agent()
    except (OSError, RuntimeError) as e:
        raise fail(str(e)) from e
    typer.echo("installed")


@daemon_app.command("uninstall")
def daemon_uninstall():
    """Remove the login item. Your data stays."""
    typer.echo("removed" if remove_agent() else "was not installed")


@app.command()
def dashboard(link: bool = typer.Option(False, "--link", help="Print the one time link instead of opening it")):
    """Open the dashboard in your browser."""
    if not start():
        raise fail("the background process did not start, see: ask daemon logs")
    got = asyncio.run(client.call("login"))
    if not (url := got.get("url")):
        why = (health() or {}).get("dashboard", "it is turned off in config/policy.toml")
        raise fail(f"no dashboard: {why}")
    if link:
        typer.echo(url)
    else:
        subprocess.run(["open", url], check=False)
        typer.echo("opened in your browser")


@backup_app.command("now")
def backup_now():
    """Make or refresh today's backup."""
    try:
        typer.echo(f"wrote {Session().backup(force=True)}")
    except (OSError, crypto.CryptoError, *crypto.ERRORS) as e:
        raise fail(str(e)) from e


@backup_app.command("list")
def backup_list():
    for p in backup.listing(Session().backup_dir):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))
        kind = "encrypted" if crypto.is_encrypted(p) else "not encrypted"
        typer.echo(f"{p.name:34} {when}  {p.stat().st_size / 1e6:.1f} MB  {kind}")


@backup_app.command("restore")
def backup_restore(
    name: str = typer.Argument(None, help="Name from: ask backup list. The newest daily one if left out"),
):
    """Replace the database with a backup, after you confirm. The current one is kept for undo."""
    s = Session()
    folder, key = s.backup_dir, s.db_key
    s.close()
    kept = backup.listing(folder)
    chosen = next((p for p in kept if (p.name == name if name else backup.DAILY.fullmatch(p.name))), None)
    if not chosen:
        raise fail("no such backup, see: ask backup list")
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(chosen.stat().st_mtime))
    if not confirm(
        f"Replace your history, notes, jobs and logs with {chosen.name} from {when}.\nThe current ones are copied first."
    ):
        raise fail("nothing changed")
    stop()
    try:
        undo = backup.restore(db_path(), chosen, key)
    except (OSError, crypto.CryptoError, *crypto.ERRORS) as e:
        raise fail(str(e)) from e
    Session().store.audit(f"restored {chosen.name}")
    typer.echo("restored" + (f". To undo: ask backup restore {undo.name}" if undo else ""))
