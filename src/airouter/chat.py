"""Interactive chat in the terminal."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from pathlib import Path

import typer

from . import facts, feedback
from .cli import open_project, project_notes, tidy
from .cli_quality import show_check
from .fileguard import FileRefused
from .policy.engine import check
from .providers.base import ProviderError, user_text
from .session import Session, app, clean
from .talk import HISTORY_CHARS, TalkError, export_markdown, replace_last, window
from .types import Request, Tier

HELP = """/file PATH   attach a file to your next message
/cd PATH     change the folder that files are read from
/public      new conversation, free cloud models allowed
/internal    new conversation, this Mac or checked no train providers
/private     new conversation, this Mac only
/long TEXT   ask about attached files that are too long to read at once
/web TEXT    ask with facts from Wikipedia, in a public conversation, once ask web on was run
/up /down    rate the last answer
/flag WHY    mark the last answer bad, for review with: ask flags
/edit TEXT   ask your last question again, reworded
/check [ID]  let a second model check the last answer, a certain model if you name one
/again [ID]  answer your last question again, with another model if you name one
/save FILE   write this conversation to a markdown file
/model ID    pin a model, /model alone goes back to automatic
/think       turn slower reasoning on or off
/new         clear the conversation
/quit        leave"""


@app.command()
def chat(project: str = typer.Option(None, "--project")):
    """Interactive chat."""
    try:
        import readline  # noqa: F401  line editing and history for input()
    except ImportError:
        pass
    s = Session()
    p = open_project(s, project)
    root, tier = Path(p.folder) if p else Path.cwd(), p.tier if p else s.default
    extra = p.roots() if p else []
    cid, last = uuid.uuid4().hex, None  # last is the request behind the newest answer
    history: list[dict[str, str]] = []
    attached: list[str] = []
    names: list[str] = []  # of the attached files
    model: str | None = None
    think = untrusted = False
    typer.echo("\nHearth. Private by default: answers come from this Mac. /help for commands.")
    for mid, left in s.billing():
        typer.echo(f"{mid}: billing check {'overdue' if left is None or left < 0 else f'in {left} days'}")
    print()
    with asyncio.Runner() as runner:
        try:
            stale = [m for m in s.allow if m.local and m.enabled and check(m, Tier.private, s.max_age)]
            have = runner.run(s.ollama.installed())
            if stale:
                good, _ = runner.run(s.review())
                typer.echo(f"Renewed the review date for {len(good)} installed local models.")
            if not any(m.local and m.enabled and m.name in have for m in s.allow):
                typer.echo("No allowlisted local model is installed. Run: ask doctor")
        except (ProviderError, OSError) as e:
            typer.echo(f"{e}\n")
        s.warm(tier)
        while True:
            try:
                line = input(f"{tier.value} > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                tidy(s)
                return
            if not line:
                continue
            cmd, _, arg = line.partition(" ")
            arg = arg.strip()
            if cmd in ("/quit", "/exit"):
                tidy(s)
                return
            if cmd in ("/new", "/public", "/internal", "/private"):
                # A tier change always clears history, so private turns cannot travel to a cloud model.
                history, attached, names, untrusted, last = [], [], [], False, None
                cid = uuid.uuid4().hex
                tier = Tier(cmd[1:]) if cmd != "/new" else tier
                typer.echo(f"New {tier.value} conversation.")
                s.warm(tier, model or "")
                continue
            if cmd == "/file":
                try:
                    attached.append(s.read(Path(arg).expanduser(), root, *extra))
                    names.append(Path(arg).name)
                    typer.echo(f"Attached {arg} to your next message.")
                except (FileRefused, OSError) as e:
                    typer.echo(f"refused: {e}")
                continue
            if cmd == "/cd":
                new = (root / Path(arg).expanduser()).resolve()
                if new.is_dir():
                    root = new
                typer.echo(f"Files are read from {root}")
                continue
            if cmd == "/model":
                model = arg or None
                typer.echo(f"Model: {model or 'automatic'}")
                s.warm(tier, model or "")
                continue
            if cmd == "/think":
                think = not think
                typer.echo(f"Reasoning {'on' if think else 'off'}")
                continue
            if cmd in ("/up", "/down", "/flag"):
                try:
                    typer.echo(feedback.mark(s.store, cmd[1:], arg))
                except feedback.NothingToMark as e:
                    typer.echo(str(e))
                continue
            if cmd == "/check":
                row = s.store.db.execute("SELECT max(id) FROM answers WHERE chat=? AND replaced=0", (cid,)).fetchone()
                if not row[0]:
                    typer.echo(
                        "There is no answer to check yet." if s.save else "History is off, so no answer was kept."
                    )
                    continue
                with contextlib.suppress(typer.Exit, KeyboardInterrupt):  # what went wrong is said already
                    show_check(s, row[0], arg or None, runner)
                continue
            if cmd == "/save":
                try:
                    typer.echo(f"wrote {export_markdown(s.store, cid, Path(arg).expanduser())}")
                except (TalkError, OSError) as e:
                    typer.echo(str(e))
                continue
            redo = cmd in ("/edit", "/again")
            if redo:
                if not last or (cmd == "/edit" and not arg):
                    typer.echo("There is nothing to ask again." if not last else "Use: /edit NEW QUESTION")
                    continue
                req = last.model_copy(update={"prompt": arg} if cmd == "/edit" else {"model": arg or model})
            long = cmd == "/long" and bool(arg)
            web = cmd == "/web" and bool(arg)
            if long or web:
                line = arg
            if not redo and not long and not web and cmd.startswith("/") and "/" not in cmd[1:]:
                typer.echo(HELP)
                continue
            if not redo:
                req = Request(
                    prompt=line,
                    context="\n\n".join(attached),
                    history=window(history, line, HISTORY_CHARS),
                    notes=project_notes(p, tier),
                    prefer=p.prefer if p else [],
                    tier=tier,
                    model=model,
                    think=think,
                    long=long,
                    untrusted=untrusted,
                    chat=cid,
                    project=p.name if p else "",
                    used=[f"file:{n}" for n in names],
                )
            pages: list[facts.Page] = []
            try:
                if web:
                    req, pages = runner.run(facts.add(s, req))
                answer = runner.run(s.show(req, not redo))
            except ProviderError as e:
                typer.echo(f"\nerror: {clean(str(e))}\n")
                continue
            except KeyboardInterrupt:
                typer.echo("\nstopped\n")
                continue
            print("".join(f"{p.url}\n" for p in pages))
            if redo:
                replace_last(s.store, cid)
            last = req
            untrusted = untrusted or bool(req.context)
            kept = "(a long text, read in pieces)" if req.long else req.context
            history = [
                *(history[:-2] if redo else history),
                {"role": "user", "content": user_text(req.prompt, kept)},
                {"role": "assistant", "content": answer},
            ]
            attached, names = [], []
