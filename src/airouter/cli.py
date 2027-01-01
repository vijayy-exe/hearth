from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from importlib import metadata
from pathlib import Path

import typer

from . import checks, facts, projects, recall
from . import jobs as jobq
from .config import find_config_dir
from .fileguard import FileRefused, read_text
from .policy.engine import check
from .providers.base import ProviderError
from .rag import Index, as_context, place
from .router.router import decide
from .secrets import set_secret
from .session import CONTROL, Session, app, clean, data_dir, fail, tier_of
from .store import crypto
from .tools import approvals, delegate, inbox, sandbox
from .types import Request, Tier


def open_project(s: Session, name: str | None) -> projects.Project | None:
    if not name:
        return None
    try:
        p = projects.load(s.store, name)
    except projects.ProjectError as e:
        raise fail(str(e), 2) from e
    if p.tier != Tier.private:
        typer.echo(f"project {p.name} is {p.tier.value} by default", err=True)
    return p


def project_notes(p: projects.Project | None, tier: Tier) -> str:
    if not p or not p.notes:
        return ""
    if not (text := p.notes_for(tier)):
        typer.echo(f"The notes of {p.name} are {p.tier.value}, so they were left out.", err=True)
    return text


def tidy(s: Session) -> None:
    """Small chores after a command, so jobs and backups also happen without the daemon."""
    try:
        s.backup()
        if jobq.due(s.store) and not jobq.worker_running(data_dir() / "worker.lock"):
            jobq.spawn_worker()
    except (OSError, crypto.CryptoError, *crypto.ERRORS) as e:
        typer.echo(f"backup failed: {clean(str(e))}", err=True)


@app.command()
def ask(
    prompt: str = typer.Argument(None),
    file: list[Path] = typer.Option([], "-f", "--file", help="File inside the current directory"),
    private: bool = typer.Option(False, "--private", help="Local only (the default)"),
    internal: bool = typer.Option(False, "--internal", help="This Mac, or cloud models with a checked no train policy"),
    public: bool = typer.Option(False, "--public", help="Allow enabled free cloud models"),
    long: bool = typer.Option(False, "--long", help="Read very long input in pieces on this Mac first"),
    model: str = typer.Option(None, "--model", help="A model id or short name, like claude or gpt"),
    task: str = typer.Option(None, "--task", help="chat, code, reasoning or long"),
    think: bool = typer.Option(False, "--think", help="Let the model reason first (slower)"),
    notes: bool = typer.Option(False, "--notes", help="Include your saved notes"),
    project: str = typer.Option(None, "--project", help="Use a project's tier, folders, models and notes"),
    check_it: bool = typer.Option(False, "--check", help="Then let a second model check the answer"),
    web: bool = typer.Option(False, "--web", help="Look up facts on Wikipedia first, with --public. See: ask web"),
    memory: bool = typer.Option(
        None, "--memory/--no-memory", help="Use fitting notes from earlier chats, or not. See: ask memory"
    ),
    bg: bool = typer.Option(False, "--bg", help="Queue it and return at once"),
    no_cache: bool = typer.Option(False, "--no-cache"),
    why: bool = typer.Option(False, "--why", help="Show the routing decision, call nothing"),
):
    """Ask one question. Piped stdin is added as context."""
    if not prompt:
        raise fail("no prompt", 2)
    s = Session()
    if check_it and (bg or not s.save):
        raise fail(
            "--check needs an answer now, so not --bg" if bg else "--check needs history, turn it on in Settings", 2
        )
    p = open_project(s, project)
    tier = tier_of(private, internal, public) or (p.tier if p else s.default)
    ctx = [] if sys.stdin.isatty() else [sys.stdin.read()]
    try:
        ctx += [s.read(f, Path.cwd(), *(p.roots() if p else [])) for f in file]
    except (FileRefused, OSError) as e:
        raise fail(f"refused: {e}", 2) from e
    saved = [r[0] for r in s.store.db.execute("SELECT text FROM notes ORDER BY id")] if notes else []
    req = Request(
        prompt=prompt,
        context="\n\n".join(c for c in ctx if c.strip()).strip(),
        notes="\n".join([*saved, project_notes(p, tier)]).strip(),
        prefer=p.prefer if p else [],
        tier=tier,
        task=task,
        model=model,
        think=think,
        long=long,
        chat=uuid.uuid4().hex,
        project=p.name if p else "",
        used=[f"file:{f.name}" for f in file],
        memory=memory,
    )
    if why and s.exact(req):
        typer.echo("no model needed, Hearth works this out itself")
        return
    if why:
        typer.echo(decide(req, s.allow, s.max_age, s.store, s.default, s.cloud_first).model_dump_json(indent=2))
        return
    pages: list[facts.Page] = []
    if web:
        try:
            req, pages = asyncio.run(facts.add(s, req))
        except ProviderError as e:
            raise fail(str(e)) from e
    if bg:
        jid = jobq.enqueue(s.store, req)
        jobq.spawn_worker()
        typer.echo(f"job {jid} queued. Read it with: ask jobs {jid}")
        return
    if notice := s.billing_notice():
        typer.echo(notice, err=True)
    try:
        asyncio.run(s.show(req, not no_cache))
        if pages:
            typer.echo("\nSources:\n" + "\n".join(p.url for p in pages))
        if check_it:
            aid = s.store.db.execute("SELECT max(id) FROM answers WHERE chat=?", (req.chat,)).fetchone()[0]
            cli_quality.show_check(s, aid, None)
    except ProviderError as e:
        raise fail(str(e)) from e
    finally:
        tidy(s)


@app.command()
def models():
    """List allowlisted models and whether they are usable now."""
    s = Session()
    for m in s.allow:
        r = check(m, m.tiers[0], s.max_age) or ("cooling down" if s.store.in_cooldown(m.id) else None)
        if not r and not m.local:
            r = f"billing check in {dict(s.billing())[m.id]} days"
            typer.echo(f"ok  {m.id:52} {','.join(t.value for t in m.tiers):24} {r}")
            continue
        typer.echo(f"{'off' if r else 'ok '} {m.id:52} {','.join(t.value for t in m.tiers):24} {r or ''}")


@app.command()
def review():
    """Check that enabled local models are installed and renew their review date."""
    s = Session()
    try:
        good, missing = asyncio.run(s.review())
    except (ProviderError, OSError) as e:
        raise fail(str(e)) from e
    for i in good:
        typer.echo(f"renewed {i}")
    for i in missing:
        typer.echo(f"not installed {i}")


@app.command()
def status():
    """Usage totals per model."""
    q = (
        "SELECT model,count(*),sum(ok),sum(cached),avg(CASE WHEN ok=1 AND cached=0 THEN latency_ms END),"
        "sum(tokens_in),sum(tokens_out) FROM ledger GROUP BY model"
    )
    for m, calls, ok, cached, ms, tin, tout in Session().store.db.execute(q):
        avg = f"{ms / 1000:.1f}s" if ms else "none"
        typer.echo(f"{m:40} calls={calls} ok={ok} cached={cached} avg={avg} tokens={tin}/{tout}")


@app.command()
def logs(n: int = typer.Option(20, "-n")):
    """Recent calls. Prompts are stored as hashes only."""
    q = "SELECT ts,model,tier,task,tokens_in,tokens_out,latency_ms,ok,cached,error FROM ledger ORDER BY id DESC LIMIT ?"
    for ts, m, tier, task, tin, tout, ms, ok, cached, err in Session().store.db.execute(q, (n,)):
        when = time.strftime("%m-%d %H:%M:%S", time.localtime(ts))
        state = "cache" if cached else "ok" if ok else f"FAILED {err}"
        typer.echo(f"{when} {m:36} {tier:8} {task:9} {tin:>5}/{tout:<5} {ms / 1000:>6.1f}s {state}")


@app.command()
def audit(verify: bool = typer.Option(False, "--verify"), n: int = typer.Option(20, "-n")):
    """Show the audit log, or check its hash chain."""
    store = Session().store
    if verify:
        if not store.verify_audit():
            raise fail("audit chain is BROKEN")
        typer.echo(f"audit chain intact, {store.db.execute('SELECT count(*) FROM audit').fetchone()[0]} entries")
        return
    for ts, event in store.db.execute("SELECT ts,event FROM audit ORDER BY id DESC LIMIT ?", (n,)):
        typer.echo(f"{time.strftime('%m-%d %H:%M:%S', time.localtime(ts))} {event}")


@app.command()
def jobs(
    job: int = typer.Argument(None),
    retry: int = typer.Option(None, "--retry", help="Run a failed or cancelled job again"),
    cancel: int = typer.Option(None, "--cancel", help="Stop a job"),
):
    """List background jobs, or print one result."""
    s = Session()
    db = s.store.db
    if retry is not None or cancel is not None:
        ok = jobq.retry(s.store, retry) if retry is not None else jobq.cancel(s.store, cancel)
        if not ok:
            raise fail("that job cannot be changed now")
        typer.echo("queued again" if retry is not None else "cancelled")
        tidy(s)
        return
    if job is None:
        for i, st, err, req in db.execute("SELECT id,status,error,request FROM jobs ORDER BY id DESC LIMIT 20"):
            prompt = clean(Request.model_validate_json(req).prompt)[:60]
            typer.echo(f"{i:>4} {st:9} {prompt!r} {clean(err or '')}")
        tidy(s)  # picks up work left by a restart
        return
    row = db.execute("SELECT status,result,error FROM jobs WHERE id=?", (job,)).fetchone()
    if not row:
        raise fail(f"no job {job}")
    typer.echo(clean(row[1]) if row[0] == "done" else f"{row[0]} {clean(row[2] or '')}")


@app.command("_worker", hidden=True)
def worker():
    s = Session()

    def answer(req: Request) -> str:
        # Reload so each job gets fresh connections and the current allowlist.
        async def go() -> str:
            mine = Session()
            try:
                return "".join([c async for c in mine.answer(req, source="job")])
            finally:
                mine.close()

        return asyncio.run(go())

    def hold(req: Request) -> str | None:
        """Only work done on this Mac waits for power."""
        d = decide(req, s.allow, s.max_age, s.store, s.default, s.cloud_first)
        remote = d.candidates and not next(m for m in s.allow if m.id == d.candidates[0]).local
        return None if remote and not req.long else jobq.power_block()

    tell = jobq.notify if s.policy.get("jobs", {}).get("notify", True) else lambda jid, ok: None
    jobq.drain(s.store, answer, data_dir() / "worker.lock", hold, tell=tell)


@app.command()
def index(
    folder: Path = typer.Argument(Path(".")),
    pictures: bool = typer.Option(False, "--pictures", help="Read the text in pictures too, about a second each"),
):
    """Index the text files and PDFs in a folder, for `ask find` and `ask docs`. Stays on this Mac."""
    s = Session()
    if not folder.is_dir():
        raise fail(f"{folder} is not a folder", 2)
    idx = Index(s.store)
    n = idx.update(folder, s.files.get("blocked"), pictures)
    typer.echo(" ".join(f"{k}={v}" for k, v in n.items() if k != "pictures"))
    if left := n["pictures"]:
        typer.echo(f"pictures left out: {left}. To read the text in them too, add --pictures")
    if not s.embed_model:
        return

    async def go() -> str:
        if not (model := await s.embedder()):
            return f"{s.embed_model} is not pulled, so search stays by keyword. Run: ollama pull {s.embed_model}"
        return f"embedded={await idx.embed_missing(folder, model, lambda t: s.ollama.embed(model, t))}"

    try:
        typer.echo(asyncio.run(go()))
    except ProviderError as e:  # the words are indexed by now, and they are enough to search
        typer.echo(f"search stays by keyword for now: {clean(str(e))}. Then run this again to search by meaning too")


@app.command()
def docs(
    question: str,
    folder: Path = typer.Option(Path("."), "--in", help="An indexed folder"),
    search_only: bool = typer.Option(False, "--search", help="Show matches, call no chat model"),
):
    """Answer from an indexed folder, with sources. Always private."""
    s = Session()

    async def go() -> None:
        hits = await s.search_docs(folder, question, not search_only)
        if not hits:
            raise fail("nothing found. Index the folder first with: ask index")
        if search_only:
            for path, line, text in hits:
                typer.echo(clean(f"{place(path, line)}  {' '.join(text.split())[:100]}"))
            return
        await s.show(Request(prompt=question, context=as_context(hits), tier=Tier.private, task="chat", cite=True))
        typer.echo("\nsources: " + clean(", ".join(dict.fromkeys(place(p, n) for p, n, _ in hits))))

    try:
        asyncio.run(go())
    except ProviderError as e:
        raise fail(str(e)) from e


@app.command()
def find(
    words: list[str] = typer.Argument(..., help="Words, names or a day, like: budget tomorrow"),
    where: list[str] = typer.Option([], "--in", help="chat, mail, calendar, reminder, note or file"),
    n: int = typer.Option(10, "-n"),
    ask_: bool = typer.Option(False, "--ask", help="Let a model on this Mac answer from what is found"),
):
    """Search everything Hearth holds: chats, mail, calendar, reminders, notes and indexed files."""
    if odd := [w for w in where if w not in recall.KINDS]:
        raise fail(f"{clean(odd[0])} is not one of {', '.join(recall.KINDS)}", 2)
    s, question = Session(), " ".join(words)
    if ask_:
        if not (hits := recall.passages(s, question, where)):
            raise fail("nothing found")
        req = Request(
            prompt=question, context=as_context(hits), tier=Tier.private, task="chat", cite=True, chat=uuid.uuid4().hex
        )
        try:
            asyncio.run(s.show(req))
        except ProviderError as e:
            raise fail(str(e)) from e
        typer.echo("\nsources: " + clean("; ".join(dict.fromkeys(place(p, n) for p, n, _ in hits))))
        return
    found = recall.find(s, question, where, n)
    for h in found:
        day = time.strftime("%Y-%m-%d", time.localtime(h.ts)) if h.ts else ""
        title = " ".join("".join(t for t, _ in h.head).split())[:120]
        typer.echo(clean("  ".join(x for x in (f"{h.kind:8}", day, title, h.where) if x)))
        if h.text and h.kind != "note":
            typer.echo(clean("          " + "".join(t for t, _ in h.parts)))
    if not found:
        typer.echo("nothing found")


@app.command()
def note(text: str = typer.Argument(None), rm: int = typer.Option(None, "--rm", help="Delete a note by number")):
    """Save a note, or list notes. Fitting ones join private questions, --notes adds them all."""
    db = Session().store.db
    if rm is not None:
        db.execute("DELETE FROM notes WHERE id=?", (rm,))
    elif text:
        db.execute("INSERT INTO notes(ts,text) VALUES(?,?)", (time.time(), text))
    db.commit()
    for i, t in db.execute("SELECT id,text FROM notes ORDER BY id"):
        typer.echo(f"{i:>4} {clean(t)}")


@app.command("run", context_settings={"ignore_unknown_options": True})
def run_cmd(argv: list[str], timeout: float = typer.Option(60, "--timeout")):
    """Run one command in the sandbox after you approve it. No network, writes only in this folder."""
    s, cwd = Session(), Path.cwd().resolve()
    show = f"command: {argv}\nfolder:  {cwd}"
    try:
        ok = approvals.request("shell", {"argv": argv, "cwd": str(cwd)}, show, inbox.ask(s.store), s.store)
        r = sandbox.run_shell(argv, cwd, ok, timeout)
    except approvals.NotApproved as e:
        raise fail(str(e)) from e
    typer.echo(clean(r.output))
    if r.truncated or r.timed_out:
        raise fail("stopped: " + ("output limit" if r.truncated else "timeout"))
    raise typer.Exit(r.code if r.code >= 0 else 1)


@app.command("apply")
def apply_cmd(patch: Path):
    """Apply a unified diff to this folder after you approve it."""
    s, cwd = Session(), Path.cwd().resolve()
    try:
        text = read_text(patch, cwd, s.files.get("blocked"))
        payload = {"patch": text, "cwd": str(cwd)}
        if CONTROL.search(text):
            raise FileRefused("patch contains control characters, so it cannot be shown faithfully")
        ok = approvals.request("file_write", payload, f"{text}\nfolder: {cwd}", inbox.ask(s.store), s.store)
        r = sandbox.apply_patch(text, cwd, ok, s.files.get("blocked"))
    except (FileRefused, approvals.NotApproved, OSError) as e:
        raise fail(str(e)) from e
    if r.code:
        raise fail(f"patch did not apply: {r.output}")
    typer.echo("applied")


@app.command("delegate")
def delegate_cmd(
    task: str = typer.Argument(None, help="Leave out to list delegates"),
    to: str = typer.Option("claude", "--to"),
    public: bool = typer.Option(False, "--public", help="Agree that the vendor sees this repository"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would run, run nothing"),
):
    """Hand a whole task to a subscription tool, in a separate git worktree. Off by default."""
    s = Session()
    found, max_age = delegate.load_delegates(find_config_dir())
    if not task:
        for each in found:
            typer.echo(f"{each.name}: {delegate.check_delegate(each, Tier.public, max_age) or 'ready'}")
        return
    d = next((x for x in found if x.name == to), None)
    if not d:
        raise fail(f"unknown delegate {to}")
    why = delegate.check_delegate(d, Tier.public if public else Tier.private, max_age)
    if why and not dry_run:
        raise fail(f"{to}: {why}")
    try:
        plan = delegate.payload(d, task, Path.cwd())
        show = (
            f"sends this repository to {to}, which can use the network and is not sandboxed\n"
            f"command: {plan['argv']}\nrepo:    {plan['repo']}\ncommit:  {plan['commit']}\n"
            f"stops after {d.timeout} seconds. Uncommitted changes are not included."
        )
        if dry_run:
            typer.echo(clean(show) + f"\nstatus:  {why or 'ready'}\nNothing was run.")
            return
        ok = approvals.request("external_send", plan, show, inbox.ask(s.store), s.store)
        r, tree, branch = delegate.run_delegate(d, task, Path.cwd(), ok, data_dir() / "worktrees")
    except approvals.NotApproved as e:
        raise fail(str(e)) from e
    s.store.audit(f"delegate {to} exit {r.code} {branch}")
    typer.echo(clean(r.output))
    ended = "stopped at the time limit" if r.timed_out else f"exit {r.code}"
    typer.echo(f"\n{ended}. Nothing was merged. Changes:\n{clean(delegate.changes(tree)) or 'none'}")
    typer.echo(f"\nReview it in {tree} on branch {branch}")


@app.command()
def doctor(as_json: bool = typer.Option(False, "--json")):
    """Check that everything needed is in place, and say how to fix what is not."""
    found = asyncio.run(checks.run_all(Session()))
    if as_json:
        typer.echo(json.dumps([c.model_dump() for c in found], indent=1))
    else:
        for c in found:
            typer.echo(f"{'FIX' if c.state == 'fix' else c.state:4} {c.name}: {c.detail}")
            if c.fix:
                typer.echo(f"       to fix: {c.fix}")
    if any(c.state == "fix" for c in found):
        raise typer.Exit(1)


@app.command("clear-cache")
def clear_cache():
    """Delete cached answers."""
    db = Session().store.db
    n = db.execute("DELETE FROM cache").rowcount
    db.commit()
    typer.echo(f"deleted {n} cached answers")


@app.command("set-key")
def set_key(
    name: str,
    value: str = typer.Option(..., prompt="Paste once, nothing will show, then press Return", hide_input=True),
):
    """Store an API key in macOS Keychain, e.g. ask set-key GROQ_API_KEY"""
    value = value.strip()
    if not value or not value.isascii() or not value.isprintable() or " " in value:
        raise fail("not saved: the value is empty or has spaces or stray characters. Run it again and paste once")
    if len(value) > 8 and value.count(value[:4]) > 1:
        raise fail("not saved: the value looks pasted more than once. Run it again and paste once")
    try:
        set_secret(name, value)
    except (RuntimeError, ValueError) as e:
        raise fail(str(e)) from e
    Session().store.audit(f"key saved {name}")
    typer.echo(f"saved {name} to Keychain ({len(value)} characters)")


@app.command()
def version():
    """Print the version."""
    typer.echo(metadata.version("hearth"))


@app.command()
def config():
    """Show which config folder is in use."""
    typer.echo(find_config_dir())


from . import (  # noqa: F401  registers the remaining commands
    chat,
    cli_assistant,
    cli_data,
    cli_facts,
    cli_memory,
    cli_menu,
    cli_paid,
    cli_quality,
    cli_service,
    cli_setup,
    cli_talk,
)


def route_args(args: list[str], interactive: bool) -> list[str]:
    """`ask "question"` means `ask ask "question"`, and a bare `ask` opens chat."""
    if not args:
        return ["chat"] if interactive else ["--help"]
    names = {c.name or (c.callback.__name__ if c.callback else "") for c in app.registered_commands}
    names |= {g.name for g in app.registered_groups if g.name}
    return args if args[0] in names or args[0] in ("--help", "-h") else ["ask", *args]


def main() -> None:
    app(
        args=route_args(sys.argv[1:], sys.stdin.isatty()),
        prog_name="hearth" if Path(sys.argv[0]).name == "hearth" else "ask",
    )
