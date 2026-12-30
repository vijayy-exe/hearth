"""Turn facts from the web on and off."""

from __future__ import annotations

import typer

from . import facts
from .config import PROJECT_CONFIG, find_config_dir, set_policy
from .session import Session, app, confirm, fail

WHAT = (
    "Let Hearth look up facts on Wikipedia, for public questions only.\n"
    "It looks only when you ask for it: --web in a terminal, or Wikipedia under Sources in Chat.\n"
    "The words of that question then go to {host}, which also sees your IP address, as any website does.\n"
    "Private and internal questions, files, notes, mail and earlier turns are never sent there.\n"
    "It is free and needs no account. Turn it off at any time with: ask web off"
)


def switch(s: Session, on: bool) -> None:
    folder = find_config_dir()
    if folder == PROJECT_CONFIG:
        raise ValueError("this copy still uses the shipped defaults. Run ask init first, it makes your own settings")
    set_policy(folder / "policy.toml", {"web.enabled": on})
    s.store.audit(f"facts from the web {'on' if on else 'off'}")


@app.command("web")
def web_command(action: str = typer.Argument("status", help="status, on or off")):
    """Facts from Wikipedia for public questions. Off until you turn it on."""
    s = Session()
    host = f"{facts.settings(s)['language']}.wikipedia.org"
    try:
        if action == "status":
            on = facts.enabled(s)
            typer.echo(
                f'on, from {host}. Use it with: ask "QUESTION" --public --web'
                if on
                else "off. To turn it on: ask web on"
            )
        elif action == "on":
            if not confirm(WHAT.format(host=host)):
                raise fail("nothing changed")
            switch(s, True)
            typer.echo('on. Try: ask "How tall is the Eiffel Tower?" --public --web')
        elif action == "off":
            switch(s, False)
            typer.echo("off, nothing is looked up any more")
        else:
            raise fail("use: ask web on, off or status", 2)
    except (OSError, ValueError) as e:
        raise fail(str(e)) from e
