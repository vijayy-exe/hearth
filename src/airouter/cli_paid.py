"""Paid models: see them, turn them on and off, and set the monthly limit."""

from __future__ import annotations

import math
import sys
from datetime import date

import typer

from . import secrets
from .config import PROJECT_CONFIG, add_shipped, find_config_dir, paid_catalogue, set_fields, set_policy
from .policy.engine import cost, find_model
from .session import Session, app, confirm, fail
from .types import ModelEntry

MOST = 10_000


def price(m: ModelEntry) -> str:
    return f"${m.price_in:g} in and ${m.price_out:g} out for a million tokens"


def before(m: ModelEntry) -> str:
    """What to know before turning this one on."""
    held = cost(m, 0, m.max_output + m.max_thinking)
    more = (
        f"{m.vendor} sets no limit on thinking, so Hearth sets aside at least ${held:.2f} of your monthly limit for each "
        "question, and gives back what was not used."
    )
    return " ".join(x for x in (more if m.max_thinking else "", m.note) if x)


def show(s: Session) -> None:
    limit = s.policy["paid"]["monthly_limit"]
    typer.echo(f"${s.store.spent():.2f} of ${limit:.2f} used this month." if limit else "Off. No monthly limit is set.")
    for m in paid_catalogue():
        key = "key saved" if secrets.get_secret(m.key_name) else "no key"
        typer.echo(f"{'on ' if m.enabled else 'off'} {m.aliases[0]:10} {m.name:22} {price(m)}, {key}")
    typer.echo('\nTurn one on: ask paid on claude\nUse it:      ask "question" --public --model claude')


def set_limit(s: Session, raw: str | None) -> None:
    try:
        value = float(raw or "")
    except ValueError:
        value = math.nan
    if not (0 <= value <= MOST):  # false for nan too
        raise fail(f"give a number of US dollars a month from 0 to {MOST}, for example: ask paid limit 5", 2)
    old = s.policy["paid"]["monthly_limit"]
    if value > old and not confirm(
        f"Allow up to ${value:.2f} a month on all paid models together, instead of ${old:.2f}.\n"
        "The vendors charge your account. Hearth counts on this Mac only, so also set a limit in their consoles."
    ):
        raise fail("nothing changed")
    set_policy(find_config_dir() / "policy.toml", {"paid.monthly_limit": value})
    s.store.audit(f"paid monthly limit {value:.2f}")
    typer.echo(f"monthly limit ${value:.2f}" if value else "monthly limit 0, paid models are off")


def turn_on(s: Session, m: ModelEntry) -> None:
    from .cli import set_key

    person = sys.stdin.isatty()
    if not secrets.get_secret(m.key_name):
        if not person:
            raise fail(f"first save your API key, in a terminal: ask set-key {m.key_name}")
        typer.echo(f"{m.name} needs your own API key. A subscription, such as Claude or ChatGPT, is a different thing.")
        set_key(m.key_name, typer.prompt("Paste it once, nothing will show, then press Return", hide_input=True))
    if not s.policy["paid"]["monthly_limit"]:
        if not person:
            raise fail("first set the most you want to spend a month in US dollars, for example: ask paid limit 5")
        set_limit(s, typer.prompt("Most to spend a month on all paid models, in US dollars"))
        s = Session()
    limit = s.policy["paid"]["monthly_limit"]
    know = f"{text}\n" if (text := before(m)) else ""
    if not confirm(
        f"Turn on {m.id}\nPrice: {price(m)}. Check that it is still right: {m.price_url}\n"
        f"It charges your account, up to ${limit:.2f} a month for all paid models together.\n"
        f"{know}"
        "It answers only public questions, and only when you pick it. The vendor receives that text and may keep it."
    ):
        raise fail("nothing changed")
    path = find_config_dir() / "allowlist.toml"
    add_shipped(path, m.id)
    set_fields(path, {m.id}, {"reviewed": date.today().isoformat()})
    set_fields(path, {m.id}, {"enabled": True})
    s.store.audit(f"paid model on {m.id}")
    typer.echo(f'{m.id} is on. Use it with: ask "question" --public --model {m.aliases[0]}')


@app.command()
def paid(
    action: str = typer.Argument("show", help="show, on, off or limit"),
    value: str = typer.Argument(None, help="A model for on and off, US dollars for limit"),
):
    """Claude, OpenAI, Gemini and Grok through your own API key, with a monthly limit. Off by default."""
    s = Session()
    if action == "show":
        return show(s)
    if action not in ("on", "off", "limit") or value is None:
        raise fail("use: ask paid on claude, ask paid off claude, or ask paid limit 5", 2)
    if find_config_dir() == PROJECT_CONFIG:
        raise fail("this copy still uses the shipped defaults. Run ask init first, it makes your own settings", 2)
    try:
        if action == "limit":
            return set_limit(s, value)
        models = paid_catalogue()
        m = next((x for x in models if x.id == find_model(value, models)), None)
        if not m:
            raise fail(f"no paid model {value}. Choose from: {', '.join(x.aliases[0] for x in models)}", 2)
        if action == "on":
            return turn_on(s, m)
        set_fields(find_config_dir() / "allowlist.toml", {m.id}, {"enabled": False})
        s.store.audit(f"paid model off {m.id}")
        typer.echo(f"{m.id} is off")
    except (OSError, ValueError) as e:
        raise fail(str(e)) from e
