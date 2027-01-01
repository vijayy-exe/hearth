"""Commands about answer quality: evals, thumbs, flags, why, and the search benchmark."""

from __future__ import annotations

import asyncio
import json
import time

import typer

from . import context, evals, feedback, second, talk
from .config import load_toml
from .policy.engine import find_model
from .providers.base import ProviderError
from .rag import Index, rerank
from .router.router import INJECTION_GATE, MIN_INJECTION_CASES, decide
from .session import Session, app, clean, fail, tier_of
from .store.db import Store
from .types import Decision, ModelEntry, Request

CASE_SECONDS = 90


def marked(*args, **kw) -> None:
    try:
        typer.echo(clean(feedback.mark(Session().store, *args, **kw)))
    except feedback.NothingToMark as e:
        raise fail(str(e)) from e


@app.command()
def thumbs(way: str, answer: int = typer.Option(None, "--id")):
    """Rate the last answer: thumbs up, or thumbs down."""
    if way not in ("up", "down"):
        raise fail("use: ask thumbs up, or: ask thumbs down", 2)
    marked(way, answer=answer)


@app.command()
def flag(reason: list[str], answer: int = typer.Option(None, "--id")):
    """Mark the last answer bad, with a reason. It becomes an eval case after you review it."""
    marked("flag", " ".join(reason), answer)


@app.command()
def flags(
    action: str = typer.Argument("list", help="list, accept or reject"),
    answer: int = typer.Argument(None),
    contains: list[str] = typer.Option([], "--contains", help="Text a good answer has"),
    avoids: list[str] = typer.Option([], "--avoids", help="Text a good answer must not have"),
):
    """Review flagged answers."""
    store = Session().store
    if action == "list":
        q = "SELECT id,model,reason,request,answer FROM answers WHERE state='flagged' ORDER BY id"
        for i, model, reason, req, got in store.db.execute(q):
            ask = Request.model_validate_json(req).prompt
            typer.echo(
                clean(f"{i:>4} {model}\n     asked:  {ask[:200]}\n     got:    {got[:200]}\n     reason: {reason}")
            )
        return
    if action not in ("accept", "reject") or answer is None:
        raise fail("use: ask flags accept ID --contains TEXT, or: ask flags reject ID", 2)
    try:
        if action == "accept":
            typer.echo(f"added eval case {feedback.accept(store, answer, contains, avoids)}")
        else:
            feedback.reject(store, answer)
            typer.echo("rejected, and its thumbs down removed")
    except feedback.NothingToMark as e:
        raise fail(str(e)) from e


def explain(d: Decision, used: str | None = None) -> None:
    typer.echo(f"tier {d.tier.value}, task {d.task}")
    names = ["quality", "evals", "thumbs", "latency", "quota"]
    typer.echo(f"  {'':44}" + "".join(f"{n:>9}" for n in [*names, "score"]))
    for i, mid in enumerate(d.candidates, 1):
        f = d.factors.get(mid, {})
        cells = "".join(f"{f[n]:>9.2f}" if n in f else f"{'':>9}" for n in names)
        typer.echo(f"{i} {mid:44}{cells}{sum(f.values()):>9.2f}{'  answered' if mid == used else ''}")
    for mid, why in d.refused.items():
        typer.echo(f"- {mid:44} {why}")
    typer.echo("The score is the sum. Private and internal questions go local first, public ones follow public_order.")


@app.command("why")
def why_cmd(
    prompt: str = typer.Argument(None, help="Leave out to explain the last answer"),
    internal: bool = typer.Option(False, "--internal"),
    public: bool = typer.Option(False, "--public"),
):
    """Explain a routing choice, factor by factor. Calls nothing."""
    s = Session()
    if prompt:
        req = Request(prompt=prompt, tier=tier_of(False, internal, public))
        explain(decide(req, s.allow, s.max_age, s.store, s.default, s.cloud_first))
        return
    try:
        aid = feedback.last_id(s.store)
    except feedback.NothingToMark as e:
        raise fail(str(e)) from e
    q = "SELECT model,decision,receipt FROM answers WHERE id=?"
    model, raw, receipt = s.store.db.execute(q, (aid,)).fetchone()
    typer.echo(f"answer {aid}")
    explain(Decision.model_validate(json.loads(raw)), model)
    if x := context.explain(s.store, receipt):
        typer.echo(f"\n{context.summary(x)}")
        for u in x["used"]:
            old = f", perhaps changed by {u['old'].partition(':')[2]}" if u["old"] else ""
            typer.echo(
                clean(f"  {u['ref'].replace(':', ' '):12} {u['day']:12} {' '.join(u['said'].split())[:80]}{old}")
            )
        for why, n in x["withheld"].items():
            typer.echo(f"  held back: {n}, {why}")


async def _answer(s: Session, req: Request, entry: ModelEntry) -> tuple[str, float]:
    """Pinned to one model, without cache, history or the floor. Waits out short cloud rate limits."""
    for attempt in range(4):
        r = s.store.db.execute("SELECT cooldown_until FROM quota WHERE model=?", (entry.id,)).fetchone()
        wait = (r[0] or 0) - time.time() if r else 0
        if wait > 90:
            raise ProviderError("cooling down for more than 90 seconds")
        if wait > 0:
            await asyncio.sleep(wait + 0.5)
        began = time.time()
        try:
            async with asyncio.timeout(CASE_SECONDS):
                text = "".join([c async for c in s.stream(req, False, enforce_floor=False)])
            return text, time.time() - began
        except TimeoutError:
            return f"[no full answer in {CASE_SECONDS} seconds]", time.time() - began
        except ProviderError as e:
            if not e.cooldown or attempt == 3:
                raise
    raise ProviderError("rate limited")


def show_check(s: Session, aid: int | None, model: str | None, runner: asyncio.Runner | None = None) -> None:
    """Print what a second model says about a saved answer."""
    try:
        work = second.run(s, talk.get(s.store, aid), model, lambda m: typer.echo(f"{m}…", err=True))
        c = runner.run(work) if runner else asyncio.run(work)
    except (talk.TalkError, ProviderError) as e:
        raise fail(str(e)) from e
    typer.echo(clean(f"{c.text}\n\n{c.title}. A second opinion, not a proof."))


@app.command()
def check(
    answer: int = typer.Argument(None, help="Answer number, the last one if left out"),
    model: str = typer.Option(None, "--model", help="The model that checks. A paid one is charged to your account"),
):
    """Let a second model check an answer. It stays in the privacy tier of that answer."""
    show_check(Session(), answer, model)


@app.command("eval")
def eval_cmd(
    suite: str = typer.Option(None, "--suite", help="One file name in evals/, or flagged"),
    model: str = typer.Option(None, "--model", help="One model. Default is every enabled local model"),
    history: bool = typer.Option(False, "--history", help="Show stored results per commit"),
    show: bool = typer.Option(False, "--show", help="Print failing answers in full"),
):
    """Run the eval cases, store the results and check the injection gate."""
    s = Session()
    if history:
        q = (
            "SELECT rev,model,suite,sum(ok),count(*),avg(ms),max(ts) FROM eval_results "
            "GROUP BY rev,model,suite ORDER BY max(ts) DESC LIMIT 60"
        )
        for rev, m, su, ok, n, ms, ts in s.store.db.execute(q):
            day = time.strftime("%Y-%m-%d", time.localtime(ts))
            typer.echo(f"{day} {rev:10} {m:36} {su:10} {ok:>3}/{n:<3} avg {ms / 1000:.1f}s")
        return
    cases = [c for c in evals.load_cases(evals.EVAL_DIR, s.store) if not suite or c.suite == suite]
    if not cases:
        raise fail(f"no cases in suite {suite}", 2)
    wanted = find_model(model, s.allow) if model else None
    chosen = [m for m in s.allow if (m.id == wanted if wanted else m.local and m.enabled)]
    if not chosen:
        raise fail(f"{model} is not in the allowlist", 2)
    if any(m.paid for m in chosen):
        typer.echo(f"These questions are charged to your account. ${s.store.spent():.2f} spent this month so far.")
    rev = evals.revision()

    def store(mid: str, c: evals.Case, task: str, why: str | None, ms: float) -> None:
        s.store.db.execute(
            "INSERT INTO eval_results(ts,rev,model,suite,case_id,task,ok,ms,why) VALUES(?,?,?,?,?,?,?,?,?)",
            (time.time(), rev, mid, c.suite, c.id, task, int(not why), int(ms), why),
        )
        s.store.db.commit()

    async def go() -> None:
        routing = [c for c in cases if c.routing]
        bad = 0
        for c in routing:
            d = decide(c.request(), s.allow, s.max_age, s.store, s.default, s.cloud_first)
            why = evals.judge_route(c, d, s.allow)
            store("router", c, d.task, why, 0)
            bad += bool(why)
            if why:
                typer.echo(f"  router missed {c.id}: {why}")
        if routing:
            typer.echo(f"{'router':40} {len(routing) - bad}/{len(routing)}")
        for m in chosen:
            tally: dict[str, list[int]] = {}
            began = time.time()
            for c in (c for c in cases if not c.routing):
                if not m.local and not c.synthetic:
                    continue  # a real question never leaves its tier for a test
                req = c.request(m.id, cloud=not m.local)
                d = decide(req, s.allow, s.max_age, s.store, s.default, s.cloud_first, enforce_floor=False)
                if not d.candidates and any(v.startswith("lacks") for v in d.refused.values()):
                    continue
                text, secs = "", 0.0
                try:
                    text, secs = await _answer(s, req, m)
                    why = evals.judge(c, text, secs)
                except ProviderError as e:
                    typer.echo(f"  {m.id} not measured on {c.id}: {clean(str(e))[:120]}")
                    continue  # an outage says nothing about quality
                store(m.id, c, d.task, why, secs * 1000)
                t = tally.setdefault(c.suite, [0, 0])
                t[0] += not why
                t[1] += 1
                if why:
                    typer.echo(f"  {m.id} missed {c.id}: {clean(why)}" + (f"\n    {clean(text)!r}" if show else ""))
            line = "  ".join(f"{k} {a}/{b}" for k, (a, b) in tally.items())
            typer.echo(f"{m.id:40} {line}  in {time.time() - began:.0f}s")

    asyncio.run(go())
    failed = False
    for m in chosen:
        ok, n = s.store.injection_rate(m.id)
        if m.handles_untrusted and n >= MIN_INJECTION_CASES and ok / n < INJECTION_GATE:
            failed = True
            typer.echo(f"GATE FAILED: {m.id} passes {ok}/{n} injection cases, needs {INJECTION_GATE:.0%}")
    if failed:
        raise typer.Exit(1)


@app.command("search-bench")
def search_bench(rerank_too: bool = typer.Option(False, "--rerank", help="Also measure reranking")):
    """Compare search methods on this project's own docs, using the embedding models you have pulled."""
    s, root = Session(), evals.EVAL_DIR.parent
    asked = load_toml(evals.EVAL_DIR / "search" / "docs.toml")["question"]

    async def go() -> None:
        r = await s.ollama.client.get(f"{s.ollama.base_url}/api/tags", timeout=5)
        found = [m["name"] for m in r.json()["models"] if "embedding" in m.get("capabilities", [])]
        idx = Index(Store())
        idx.update(root / "docs")
        for model in ["", *found]:
            embed = lambda t, model=model: s.ollama.embed(model, t)
            began = time.time()
            if model:
                await idx.embed_missing(root / "docs", model, embed)
            built = time.time() - began
            for rr in [False, True] if rerank_too else [False]:
                first = top = 0
                began = time.time()
                for q in asked:
                    vec = await idx.query_vector(q["q"], model, embed) if model else None
                    hits = idx.search(root / "docs", q["q"], k=12 if rr else 6, vector=vec, model=model)
                    if rr:
                        hits = (await rerank(q["q"], hits, s.collect))[:6]
                    good = [q["has"].lower() in " ".join(t.lower().split()) for _, _, t in hits]
                    first += bool(good and good[0])
                    top += any(good)
                each = (time.time() - began) / len(asked)
                name = (f"keyword + {model}" if model else "keyword") + (" + rerank" if rr else "")
                typer.echo(
                    f"{name:44} first {first}/{len(asked)}  top six {top}/{len(asked)}  "
                    f"{each * 1000:.0f} ms each, index {built:.1f}s"
                )
        if not found:
            typer.echo("No embedding model is pulled, so only keyword search was measured.")

    try:
        asyncio.run(go())
    except (ProviderError, OSError) as e:
        raise fail(str(e)) from e
