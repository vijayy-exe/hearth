"""Commands for the menu bar item and the shortcut."""

from __future__ import annotations

import shutil
import subprocess

import typer

from . import cli_service as service
from . import menubar
from .config import data_dir
from .session import app, confirm, fail

menu_app = typer.Typer(
    help="A menu bar item, and a shortcut that opens Hearth from any app.", invoke_without_command=True
)
app.add_typer(menu_app, name="menu")


@menu_app.callback()
def menu(ctx: typer.Context):
    if ctx.invoked_subcommand:
        return
    now = menubar.installed()
    typer.echo(f"on, {now[3]} opens Hearth. To turn it off: ask menu off" if now else "off. To turn it on: ask menu on")


@menu_app.command("on")
def menu_on(key: str = typer.Option(None, "--key", help="Such as control+command+h or option+space")):
    """Add the menu bar item and the shortcut, or change its key."""
    now = menubar.installed()
    try:
        chosen = (int(now[1]), int(now[2]), now[3]) if now and not key else menubar.shortcut(key or menubar.KEY)
    except ValueError as e:
        raise fail(str(e), 2) from e
    if not confirm(
        f"Add a login item: {menubar.agent_path()}\n{chosen[2]} then opens Hearth from any app, and Hearth is in the menu "
        "bar.\nIt needs no permission: macOS tells it about that one key only, never what you type elsewhere."
    ):
        raise fail("nothing changed")
    typer.echo("Making the app, a few seconds the first time…", err=True)
    try:
        service.load_agent(menubar.agent_path(), menubar.plist(menubar.build(), chosen))
    except (menubar.MenuError, OSError, RuntimeError, subprocess.TimeoutExpired) as e:
        raise fail(str(e)) from e
    typer.echo(f"on. Press {chosen[2]} in any app")


@menu_app.command("off")
def menu_off():
    """Remove the menu bar item, the shortcut and the login item."""
    typer.echo("off, nothing of it is left" if remove() else "it was off")


def remove() -> bool:
    found = service.unload_agent(menubar.agent_path())
    shutil.rmtree(data_dir() / menubar.NAME, ignore_errors=True)
    return found
