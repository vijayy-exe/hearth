"""Install, update and remove Hearth itself."""

from __future__ import annotations

import asyncio
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import time
from datetime import date
from importlib import metadata
from pathlib import Path
from urllib.parse import unquote, urlparse

import typer

from . import cli_menu, config, menubar, migrate, secrets
from . import cli_service as service
from .assistant import gmail
from .config import data_dir, find_config_dir, load_allowlist, load_toml, set_fields
from .policy.engine import find_model
from .providers.base import ProviderError
from .session import DB_KEY, Session, app, clean, confirm, fail
from .store import crypto, upkeep
from .types import ModelEntry

SECRETS = [service.daemon.TOKEN, "HEARTH_DASHBOARD_TOKEN", DB_KEY, gmail.LOGIN]


def say(ok: bool | None, text: str) -> None:
    typer.echo(f"{'·' if ok is None else '✓' if ok else '✕'} {clean(text)}")


def yes(question: str) -> bool:
    """A question in a real terminal. Without one, the answer is no."""
    return sys.stdin.isatty() and typer.confirm(question, default=False)


def ram_gb() -> int:
    r = subprocess.run(["sysctl", "-n", "hw.memsize"], check=False, capture_output=True, text=True)
    return round(int(r.stdout or 0) / 2**30)


def suggested(ram: int) -> list[tuple[str, str]]:
    """Models to pull with their download size, from `ollama list` on 2026-12-25. Measured on 8 GB only."""
    small = [("qwen3.5:2b", "3.1 GB"), ("nomic-embed-text", "274 MB")]
    return small if ram < 8 else [("qwen3.5:4b", "4.0 GB"), *small]


def copy_config() -> list[str]:
    """Copy shipped settings that are not there yet. Existing files are never changed."""
    target = config.user_config()
    source = find_config_dir()  # an older folder keeps its choices
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    made = []
    for f in sorted(config.PROJECT_CONFIG.glob("*.toml")):
        if not (target / f.name).exists():
            shutil.copyfile(source / f.name if (source / f.name).exists() else f, target / f.name)
            made.append(f.name)
    return made


def ollama_up(s: Session) -> set[str] | None:
    for attempt in range(20):
        try:
            return asyncio.run(_installed(s))
        except ProviderError:
            if attempt == 0 and subprocess.run(["open", "-ga", "Ollama"], check=False, capture_output=True).returncode:
                return None
            time.sleep(0.5)
    return None


async def _installed(s: Session) -> set[str]:
    return await s.ollama.installed()


@app.command()
def init(check: bool = typer.Option(False, "--check", help="Only look, change nothing")):
    """Set Hearth up on this Mac. Safe to run again."""
    if platform.system() != "Darwin":
        raise fail("Hearth needs macOS. It uses the Keychain, launchd and the macOS sandbox")
    ram = ram_gb()
    say(True, f"macOS {platform.mac_ver()[0]}, {platform.machine()}, {ram} GB of memory")
    if ram < 8:
        say(False, "Less than 8 GB. Hearth was measured on 8 GB, so expect small models only")
    if check:
        say((config.user_config() / "allowlist.toml").exists(), f"settings in {find_config_dir()}")
        say(None, f"data in {data_dir()}")
        have = ollama_up(Session())
        say(have is not None, "Ollama is running" if have is not None else "Ollama is not running")
        say(service.agent_path().exists(), "starts by itself when needed")
        return

    old = data_dir()
    if old.name == "ai-router" and old.exists() and old.parent == Path.home() / ".local" / "share":
        service.stop()
        try:
            moved = migrate.move_data(old.parent, secrets.get_secret(DB_KEY))
        except (crypto.CryptoError, *crypto.ERRORS, OSError) as e:
            raise fail(f"your data was not moved: {e}") from e
        if moved:
            say(True, f"moved your data to {moved}")
    made = copy_config()
    say(True, f"settings in {config.user_config()}" + (f", added {', '.join(made)}" if made else ""))
    s = Session()
    say(True, f"data in {data_dir()}")

    have = ollama_up(s)
    if have is None:
        say(False, "Ollama is not running. Install it from https://ollama.com, open it, then run this again")
    else:
        for name, size in suggested(ram):
            if {name, f"{name}:latest"} & have:
                say(True, f"{name} is pulled")
            elif yes(f"Download {name} ({size}) from ollama.com?"):
                done = subprocess.run(["ollama", "pull", name], check=False).returncode == 0
                say(done, f"{name} {'is pulled' if done else 'could not be pulled'}")
            else:
                say(None, f"skipped {name}. Later: ollama pull {name}")
        good, _ = asyncio.run(s.review())
        say(bool(good), f"{len(good)} local models ready" if good else "no local model is ready")

    cloud_setup()
    say(None, "Have an API account at Claude, OpenAI, Gemini or Grok? See: ask paid")
    if service.agent_path().exists() or yes("Start Hearth at login and when it is used? This adds a login item."):
        try:
            service.install_agent()
            say(True, "macOS starts Hearth when it is needed")
        except (OSError, RuntimeError) as e:
            say(False, str(e))
    else:
        say(None, "no login item. Later: ask daemon install")
    say(None, "Open the dashboard with: ask dashboard. Check everything with: ask doctor")
    if sys.stdin.isatty() and yes("Open the dashboard now?"):
        service.dashboard(link=False)


def cloud_setup() -> None:
    """Offer each cloud model that is off. Hearth works without any of them."""
    waiting = [m for m in config.cloud_catalogue(paid=False) if not m.enabled]
    if not waiting or not yes("Set up a free cloud model for questions you mark public?"):
        say(None, "cloud models unchanged. Hearth works without them")
        return
    for m in waiting:
        if yes(f"Use {m.id}?"):
            ok, text = turn_on(m)
            say(ok or None, text)


def turn_on(m: ModelEntry) -> tuple[bool, str]:
    """Ask for what a free cloud model needs. Nothing changes until the last yes."""
    from .cli import set_key

    if m.note:
        typer.echo(m.note)
    for name in m.needs:
        if secrets.get_secret(name):
            continue
        if not sys.stdin.isatty():
            return False, f"first store its key, in a terminal: ask set-key {name}"
        set_key(name, typer.prompt(f"Paste {name} once, nothing will show, then press Return", hide_input=True))
    limit = typer.prompt("Free requests a day, from the vendor's own limits page", type=int, default=m.daily_limit)
    where = m.billing_url or "the vendor's billing page"
    if limit < 1 or not confirm(f"{m.id}\nYou looked at {where} today. No payment method, and the plan is free."):
        return False, f"{m.id} stays off"
    path, stamp = find_config_dir() / "allowlist.toml", date.today().isoformat()
    config.add_shipped(path, m.id)
    set_fields(path, {m.id}, {"reviewed": stamp, "billing_confirmed": stamp})
    set_fields(path, {m.id}, {"daily_limit": limit})
    set_fields(path, {m.id}, {"enabled": True})
    Session().store.audit(f"enabled {m.id}, billing confirmed off")
    return True, f"{m.id} is on, for public questions only"


@app.command()
def cloud(name: str = typer.Argument(None, help="Short name of the free model to turn on, for example cloudflare")):
    """List the free cloud models, or turn one on."""
    models = config.cloud_catalogue(paid=False)
    if not name:
        for m in models:
            typer.echo(f"{'on ' if m.enabled else 'off'} {m.short:12} {m.name.split('/')[-1]}")
        typer.echo("\nTurn one on: ask cloud cloudflare. They answer public questions only.")
        return
    mid = find_model(name, models)
    picked = next((m for m in models if m.id == mid), None)
    if not picked:
        raise fail(f"no free cloud model called {name}. See: ask cloud")
    if config.find_config_dir() == config.PROJECT_CONFIG and not config.CHECKOUT:
        raise fail("first run: ask init")
    ok, text = turn_on(picked)
    if not ok:
        raise fail(text)
    say(True, text)


def origin() -> Path | None:
    """The folder or archive this copy was installed from."""
    raw = metadata.distribution("hearth").read_text("direct_url.json")
    url = urlparse(json.loads(raw)["url"]) if raw else None
    return Path(unquote(url.path)) if url and url.scheme == "file" else None


def verified(archive: Path, sha256: str) -> None:
    want = sha256.strip().lower()
    side = archive.with_name(archive.name + ".sha256")
    if not want and side.exists():
        want = side.read_text().split()[0].lower()
    if not want:
        raise ValueError(f"give the expected checksum with --sha256, or put {side.name} beside the file")
    if hashlib.sha256(archive.read_bytes()).hexdigest() != want:
        raise ValueError("the checksum does not match, nothing was installed")


@app.command()
def update(
    source: Path = typer.Argument(None, help="A Hearth folder or a release .tar.gz. The original one if left out"),
    sha256: str = typer.Option("", "--sha256", help="Expected checksum of a release file"),
):
    """Install a newer Hearth from this Mac. It never downloads Hearth itself."""
    if config.CHECKOUT:
        raise fail(f"this runs straight from {config.ROOT}, so changes there count at once")
    source = (source or origin() or Path()).expanduser().resolve()
    try:
        if source.is_file():
            verified(source, sha256)
        elif (
            not (source / "pyproject.toml").exists()
            or load_toml(source / "pyproject.toml")["project"]["name"] != "hearth"
        ):
            raise ValueError(f"{source} is not a Hearth folder")
    except (ValueError, OSError, KeyError) as e:
        raise fail(str(e)) from e
    if not confirm(f"Install Hearth from {source}. The database is backed up first."):
        raise fail("nothing changed")
    Session().backup(force=True)
    service.stop()
    r = subprocess.run([uv(), "tool", "install", "--force", "--reinstall-package", "hearth", str(source)], check=False)
    if r.returncode:
        raise fail("the install failed, the message above says why")
    typer.echo("Updated. Run ask init to add new settings, and see CHANGELOG.md for what changed")
    if menubar.installed():
        typer.echo("For the menu bar item of this version: ask menu on")


def uv() -> str:
    if not (found := shutil.which("uv")):
        raise fail("uv is not on your PATH")
    return found


@app.command()
def uninstall():
    """Remove the login item, and after asking, your data, settings and keys."""
    if not confirm("Remove Hearth's login item and stop it. You are asked about your data next."):
        raise fail("nothing changed")
    folder = data_dir()
    service.stop()
    found = [service.remove_agent(), cli_menu.remove()]
    say(True, "login item removed" if any(found) else "there was no login item")
    if confirm(f"Delete for ever: all questions, answers, notes, backups and logs in {folder}. This cannot be undone."):
        upkeep.wipe(folder)
        for name in ("backups", "logs"):
            shutil.rmtree(folder / name, ignore_errors=True)
        for name in ("worker.lock", "daemon.lock"):
            (folder / name).unlink(missing_ok=True)
        left = [p.name for p in folder.iterdir()] if folder.exists() else []
        if not left and folder.exists():
            folder.rmdir()
        say(True, "data deleted" + (f", left alone: {', '.join(left)}" if left else ""))
        for name in SECRETS:
            secrets.delete_secret(name)
    else:
        say(None, f"kept {folder}")
    allow, _ = load_allowlist()
    keys = sorted({k for m in allow if not m.local for k in m.needs})
    keys = [k for k in keys if secrets.get_secret(k)]
    if keys and confirm(f"Delete these API keys from the Keychain: {', '.join(keys)}. They stay valid at the vendor."):
        for k in keys:
            secrets.delete_secret(k)
        say(True, "keys deleted")
    say(None, f"your settings stay in {find_config_dir()}")
    if config.CHECKOUT:
        say(None, f"Hearth itself is the folder {config.ROOT}")
    else:
        typer.echo("Last step, removes the program: uv tool uninstall hearth")
