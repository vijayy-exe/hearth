from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import typer

from . import feedback
from . import jobs as jobq
from .config import find_config_dir
from .fileguard import FileRefused, read_text
from .policy.engine import check
from .providers.base import ProviderError, user_text
from .rag import Index, as_context, rerank
from .router.router import decide
from .secrets import get_secret, set_secret
from .session import CONTROL, Session, app, clean, confirm, data_dir, fail, tier_of
from .tools import approvals, delegate, sandbox
from .types import Request, Tier

HISTORY_CHARS = 12_000


@app.command()
def ask(
    prompt: str = typer.Argument(None),
    file: list[Path] = typer.Option([], "-f", "--file", help="File inside the current directory"),
    private: bool = typer.Option(False, "--private", help="Local only (the default)"),
    internal: bool = typer.Option(False, "--internal", help="This Mac, or cloud models with a checked no train policy"),
    public: bool = typer.Option(False, "--public", help="Allow enabled free cloud models"),
    long: bool = typer.Option(False, "--long", help="Read very long input in pieces on this Mac first"),
    model: str = typer.Option(None, "--model", help="Allowlist id"),
    task: str = typer.Option(None, "--task", help="chat, code, reasoning or long"),
    think: bool = typer.Option(False, "--think", help="Let the model reason first (slower)"),
    notes: bool = typer.Option(False, "--notes", help="Include your saved notes"),
    bg: bool = typer.Option(False, "--bg", help="Queue it and return at once"),
    no_cache: bool = typer.Option(False, "--no-cache"),
    why: bool = typer.Option(False, "--why", help="Show the routing decision, call nothing"),
):
    """Ask one question. Piped stdin is added as context."""
    if not prompt:
        raise fail("no prompt", 2)
    s = Session()
    ctx = [] if sys.stdin.isatty() else [sys.stdin.read()]
    try:
        ctx += [s.read(f, Path.cwd()) for f in file]
    except (FileRefused, OSError) as e:
        raise fail(f"refused: {e}", 2) from e
    if notes:
        ctx += [r[0] for r in s.store.db.execute("SELECT text FROM notes ORDER BY id")]
    context = "\n\n".join(c for c in ctx if c.strip()).strip()
    req = Request(
        prompt=prompt,
        context=context,
        tier=tier_of(private, internal, public),
        task=task,
        model=model,
        think=think,
        long=long,
    )
    if why:
        typer.echo(decide(req, s.allow, s.max_age, s.store, s.default, s.cloud_first).model_dump_json(indent=2))
        return
    if bg:
        jid = jobq.enqueue(s.store, req)
        jobq.spawn_worker()
        typer.echo(f"job {jid} queued. Read it with: ask jobs {jid}")
        return
    if notice := s.billing_notice():
        typer.echo(notice, err=True)
    try:
        asyncio.run(s.show(req, not no_cache))
    except ProviderError as e:
        raise fail(str(e)) from e


CHAT_HELP = """/file PATH   attach a file to your next message
/cd PATH     change the folder that files are read from
/public      new conversation, free cloud models allowed
/internal    new conversation, this Mac or checked no train providers
/private     new conversation, this Mac only
/long TEXT   ask about attached files that are too long to read at once
/up /down    rate the last answer
/flag WHY    mark the last answer bad, for review with: ask flags
/model ID    pin a model, /model alone goes back to automatic
/think       turn slower reasoning on or off
/new         clear the conversation
/quit        leave"""


@app.command()
def chat():
    """Interactive chat."""
    try:
        import readline  # noqa: F401  line editing and history for input()
    except ImportError:
        pass
    s = Session()
    root, tier = Path.cwd(), s.default
    history: list[dict[str, str]] = []
    attached: list[str] = []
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
        while True:
            try:
                line = input(f"{tier.value} > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if not line:
                continue
            cmd, _, arg = line.partition(" ")
            arg = arg.strip()
            if cmd in ("/quit", "/exit"):
                return
            if cmd in ("/new", "/public", "/internal", "/private"):
                # A tier change always clears history, so private turns cannot travel to a cloud model.
                history, attached, untrusted = [], [], False
                tier = Tier(cmd[1:]) if cmd != "/new" else tier
                typer.echo(f"New {tier.value} conversation.")
                continue
            if cmd == "/file":
                try:
                    attached.append(s.read(Path(arg).expanduser(), root))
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
            long = cmd == "/long" and bool(arg)
            if long:
                line = arg
            if not long and cmd.startswith("/") and "/" not in cmd[1:]:
                typer.echo(CHAT_HELP)
                continue
            while history and sum(len(h["content"]) for h in history) > HISTORY_CHARS:
                history = history[2:]
            context = "\n\n".join(attached)
            req = Request(
                prompt=line,
                context=context,
                history=history,
                tier=tier,
                model=model,
                think=think,
                long=long,
                untrusted=untrusted,
            )
            try:
                answer = runner.run(s.show(req))
            except ProviderError as e:
                typer.echo(f"\nerror: {clean(str(e))}\n")
                continue
            except KeyboardInterrupt:
                typer.echo("\nstopped\n")
                continue
            print()
            untrusted = untrusted or bool(context)
            kept = "(a long text, read in pieces)" if long else context
            history += [
                {"role": "user", "content": user_text(line, kept)},
                {"role": "assistant", "content": answer},
            ]
            attached = []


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
def jobs(job: int = typer.Argument(None)):
    """List background jobs, or print one result."""
    db = Session().store.db
    if job is None:
        for i, st, err, req in db.execute("SELECT id,status,error,request FROM jobs ORDER BY id DESC LIMIT 20"):
            prompt = clean(Request.model_validate_json(req).prompt)[:60]
            typer.echo(f"{i:>4} {st:8} {prompt!r} {clean(err or '')}")
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():
            jobq.spawn_worker()  # picks up work left by a restart, or waits its turn and exits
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
            return "".join([c async for c in Session().answer(req, source="job")])

        return asyncio.run(go())

    jobq.drain(s.store, answer, data_dir() / "worker.lock")


@app.command()
def index(folder: Path = typer.Argument(Path("."))):
    """Index the text files in a folder for `ask docs`. Stays on this Mac."""
    s = Session()
    if not folder.is_dir():
        raise fail(f"{folder} is not a folder", 2)
    idx = Index(s.store)
    n = idx.update(folder, s.files.get("blocked"))
    typer.echo(" ".join(f"{k}={v}" for k, v in n.items()))
    if not s.embed_model:
        return

    async def go() -> str:
        if not (model := await s.embedder()):
            return f"{s.embed_model} is not pulled, so search stays by keyword. Run: ollama pull {s.embed_model}"
        return f"embedded={await idx.embed_missing(folder, model, lambda t: s.ollama.embed(model, t))}"

    try:
        typer.echo(asyncio.run(go()))
    except ProviderError as e:
        raise fail(str(e)) from e


@app.command()
def docs(
    question: str,
    folder: Path = typer.Option(Path("."), "--in", help="An indexed folder"),
    search_only: bool = typer.Option(False, "--search", help="Show matches, call no chat model"),
):
    """Answer from an indexed folder, with sources. Always private."""
    s = Session()

    async def go() -> None:
        idx, model = Index(s.store), await s.embedder()
        vec = await idx.query_vector(question, model, lambda t: s.ollama.embed(model, t)) if model else None
        use_rerank = bool(s.policy.get("search", {}).get("rerank")) and not search_only
        hits = idx.search(folder, question, k=12 if use_rerank else 6, vector=vec, model=model)
        if use_rerank and len(hits) > 1:
            hits = (await rerank(question, hits, s.collect))[:6]
        if not hits:
            raise fail("nothing found. Index the folder first with: ask index")
        if search_only:
            for path, line, text in hits:
                typer.echo(clean(f"{path}:{line}  {' '.join(text.split())[:100]}"))
            return
        prompt = f"{question}\n\nUse only the text above and cite the [file:line] of each passage you use. "
        prompt += "If it does not say, reply that the files do not say."
        await s.show(Request(prompt=prompt, context=as_context(hits), tier=Tier.private, task="chat"))
        typer.echo("\nsources: " + clean(", ".join(dict.fromkeys(f"{p}:{n}" for p, n, _ in hits))))

    try:
        asyncio.run(go())
    except ProviderError as e:
        raise fail(str(e)) from e


@app.command()
def note(text: str = typer.Argument(None), rm: int = typer.Option(None, "--rm", help="Delete a note by number")):
    """Save a note, or list notes. Used only when you pass --notes."""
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
        ok = approvals.request("shell", {"argv": argv, "cwd": str(cwd)}, show, confirm, s.store)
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
        ok = approvals.request("file_write", payload, f"{text}\nfolder: {cwd}", confirm, s.store)
        r = sandbox.apply_patch(text, cwd, ok, s.files.get("blocked"))
    except (FileRefused, approvals.NotApproved, OSError) as e:
        raise fail(str(e)) from e
    if r.code:
        raise fail(f"patch did not apply: {r.output}")
    typer.echo("applied")


@app.command("delegate")
def delegate_cmd(task: str, to: str = typer.Option("claude", "--to"), public: bool = typer.Option(False, "--public")):
    """Hand a whole task to a subscription tool, in a separate git worktree. Off by default."""
    s = Session()
    found, max_age = delegate.load_delegates(find_config_dir())
    d = next((x for x in found if x.name == to), None)
    if not d:
        raise fail(f"unknown delegate {to}")
    if why := delegate.check_delegate(d, Tier.public if public else Tier.private, max_age):
        raise fail(f"{to}: {why}")
    plan = delegate.payload(d, task, Path.cwd())
    show = f"sends this repository to {to}\ncommand: {plan['argv']}\nrepo:    {plan['repo']}"
    try:
        ok = approvals.request("external_send", plan, show, confirm, s.store)
        r, tree, branch = delegate.run_delegate(d, task, Path.cwd(), ok, data_dir() / "worktrees")
    except approvals.NotApproved as e:
        raise fail(str(e)) from e
    typer.echo(clean(r.output))
    typer.echo(f"\nexit {r.code}. Nothing was merged. Review it in {tree} on branch {branch}")


@app.command()
def doctor():
    """Check that everything needed is in place."""
    s = Session()
    bad = False

    def line(ok: bool, text: str) -> None:
        typer.echo(f"{'ok  ' if ok else 'FIX '} {text}")

    try:
        have = asyncio.run(s.ollama.installed())
        line(True, "Ollama is running")
        for m in (x for x in s.allow if x.local and x.enabled):
            why = "not installed" if m.name not in have else check(m, Tier.private, s.max_age)
            bad = bad or bool(why)
            line(not why, f"{m.id} {why or ''}")
    except ProviderError as e:
        bad = True
        line(False, str(e))
    intact = s.store.verify_audit()
    line(intact, "audit chain")
    for m in (x for x in s.allow if not x.local):
        key = m.key_name or "GEMINI_API_KEY"
        state = check(m, m.tiers[0], s.max_age) or ("ready" if get_secret(key) else f"missing key {key}")
        typer.echo(f"info {m.id}: {state}")
    for mid, left in s.billing():
        good = left is not None and left >= 0
        bad = bad or not good
        line(good, f"billing check for {mid}: {f'{left} days left' if good else 'overdue, run: ask billing confirm'}")
    typer.echo(f"info background jobs: {jobq.power_block() or 'allowed now'}")
    if bad or not intact:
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
def config():
    """Show which config folder is in use."""
    typer.echo(find_config_dir())


from . import cli_data, cli_quality  # noqa: F401  registers the remaining commands


def route_args(args: list[str], interactive: bool) -> list[str]:
    """`ask "question"` means `ask ask "question"`, and a bare `ask` opens chat."""
    if not args:
        return ["chat"] if interactive else ["--help"]
    names = {c.name or (c.callback.__name__ if c.callback else "") for c in app.registered_commands}
    return args if args[0] in names or args[0] in ("--help", "-h") else ["ask", *args]


def main() -> None:
    app(args=route_args(sys.argv[1:], sys.stdin.isatty()), prog_name="ask")


if __name__ == "__main__":
    main()
