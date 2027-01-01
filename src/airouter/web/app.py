"""The local dashboard. Server rendered pages, served by the daemon on 127.0.0.1 only."""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets as random_secrets
import socket
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote

import typer
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup
from pydantic import BaseModel, Field, ValidationError

from .. import (
    checks,
    cli_facts,
    cli_memory,
    context,
    facts,
    feedback,
    jobs,
    projects,
    reader,
    recall,
    second,
    secrets,
    talk,
)
from ..assistant import desk, reminders, sample, think, write
from ..cli_assistant import WHAT, switch
from ..cli_paid import before
from ..config import (
    DOCS_DIR,
    PROJECT_CONFIG,
    cloud_catalogue,
    command,
    find_config_dir,
    paid_catalogue,
    set_fields,
    set_policy,
)
from ..fileguard import BLOCKED, MAX_BYTES, _is_blocked
from ..providers.base import ProviderError
from ..rag import Index, as_context, place
from ..session import Session, visible
from ..store import crypto, graph
from ..store.upkeep import DEFAULTS
from ..tools import inbox
from ..types import Decision, Tier
from ..types import Request as Question
from . import data, render
from .guard import COOKIE, Auth, Guard

if TYPE_CHECKING:
    from ..daemon import Daemon

HERE = Path(__file__).parent
SESSION = "HEARTH_DASHBOARD_TOKEN"
NAV = [
    ("today", "/today", "Today", "t"),
    ("chat", "/", "Chat", "c"),
    ("overview", "/overview", "Overview", "o"),
    ("approvals", "/approvals", "Approvals", "a"),
    ("models", "/models", "Models", "m"),
    ("search", "/search", "Search", "s"),
    ("jobs", "/jobs", "Jobs", "j"),
    ("evals", "/evals", "Evals", "e"),
    ("audit", "/audit", "Audit", "u"),
    ("settings", "/settings", "Settings", ","),
    ("docs", "/docs", "Docs", "d"),
]
GROUPS = [
    ("Assistant", ("today", "chat", "search")),
    ("Work", ("approvals", "jobs")),
    ("Insight", ("overview", "models", "evals", "audit")),
    ("Hearth", ("settings", "docs")),
]
DESK, ALL = "@desk", "@all"  # mail and calendar, or all of it, in the chat's Sources menu


class File(BaseModel):
    name: str = Field(max_length=300)
    text: str = Field(max_length=MAX_BYTES)


class Send(BaseModel, extra="forbid"):
    chat: str = Field(pattern=r"^[0-9a-f]{32}$")
    prompt: str = Field(min_length=1, max_length=45_000)
    tier: Tier = Tier.private
    model: str | None = None
    think: bool = False
    long: bool = False
    files: list[File] = Field(default_factory=list, max_length=10)
    folder: str = ""
    project: str = ""
    memory: bool | None = None  # look in earlier chats. None means: as in the settings
    without: list[str] = Field(default_factory=list, max_length=20)  # earlier things to leave out this time
    redo: int | None = None  # answer to ask again
    compare: bool = False  # keep the first answer and leave the new one out of the conversation


class Refuse(Exception):
    pass


def short(text: str, n: int = 90) -> str:
    one = " ".join(text.split())
    return one[:n] + ("…" if len(one) > n else "")


def ago(ts: float) -> str:
    s = time.time() - ts
    for size, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if s >= size:
            return f"{int(s // size)} {unit} ago"
    return "just now"


def dayname(ts: float) -> str:
    days = (date.fromtimestamp(ts) - date.today()).days
    return {-1: "Yesterday", 0: "Today", 1: "Tomorrow"}.get(days) or f"{date.fromtimestamp(ts):%a %-d %b}"


def templates() -> Environment:
    env = Environment(
        loader=FileSystemLoader(HERE / "templates"), autoescape=True, trim_blocks=True, lstrip_blocks=True
    )
    env.filters |= {
        "ago": ago,
        "when": lambda ts: time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)),
        "secs": lambda ms: "–" if ms is None else f"{ms / 1000:.1f} s",
        "visible": visible,
        "pretty": lambda x: json.dumps(x, indent=1, ensure_ascii=False),
        "markdown": lambda t: Markup(render.answer_html(t)),
        "short": short,
        "place": place,
        "clock": lambda ts: time.strftime("%H:%M", time.localtime(ts)),
        "dayname": dayname,
        "message": write.message_link,
        "name": lambda mid: mid.split("/", 1)[-1],
    }
    return env


ENV = templates()


async def form(request: Request) -> dict[str, str]:
    return {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}


def sse(event: str, payload: object) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def build(s: Session, body: Send) -> tuple[Question, list[str]]:
    """Turn a form into a question, with the same rules as the terminal. Also returns the sources used."""
    if body.redo is not None:
        old = talk.again(s.store, body.redo, body.model, body.prompt)
        old = old.model_copy(update={"without": [*old.without, *body.without]})
        if body.compare:
            return old.model_copy(update={"chat": ""}), []
        newest = s.store.db.execute("SELECT max(id) FROM answers WHERE chat=? AND replaced=0", (old.chat,)).fetchone()[
            0
        ]
        if not old.chat or old.chat != body.chat or newest != body.redo:
            raise Refuse("only the last answer of this conversation can be replaced")
        return old, []
    tier, history, untrusted = talk.carry_on(s.store, body.chat, body.prompt)
    if tier and tier != body.tier:
        raise Refuse(f"this conversation is {tier.value}, start a new one to change that")
    texts, sources = [], []
    for f in body.files:
        if rule := _is_blocked(Path(f.name), [*BLOCKED, *s.files.get("blocked", [])]):
            raise Refuse(f"{f.name} matches blocked path {rule}")
        if "\0" in f.text:
            raise Refuse(f"{f.name} is not a text file")
        texts.append(f"# {f.name}\n{f.text}")
        sources.append(f.name)
    p = projects.load(s.store, body.project) if body.project else None
    q = Question(
        prompt=body.prompt,
        context="\n\n".join(texts),
        history=history,
        notes=p.notes_for(body.tier) if p else "",
        prefer=p.prefer if p else [],
        tier=body.tier,
        model=body.model or None,
        think=body.think,
        long=body.long,
        untrusted=untrusted,
        chat=body.chat,
        project=p.name if p else "",
        used=[f"file:{name}" for name in sources],
        memory=body.memory,
    )
    return q, sources


def schedule(day: think.Day) -> list[tuple[str, float, Any]]:
    """Events and free time in one list, by start."""
    out: list[tuple[str, float, Any]] = [("event", e.start, e) for e in day.events]
    for a, b in day.free:
        minutes = int((b - a).total_seconds() // 60)
        parts = [f"{minutes // 60} h" if minutes >= 60 else "", f"{minutes % 60} min" if minutes % 60 else ""]
        out.append(("free", a.timestamp(), " ".join(p for p in parts if p)))
    return sorted(out, key=lambda x: x[1])


async def stream(body: Send, hub: Daemon):
    """Answer as server sent events. Closing the page stops the model."""
    hub.active += 1
    hub.served += 1
    s = None
    try:
        s = Session()
        q, sources = build(s, body)
        links: list[facts.Page] = []
        if body.folder == facts.WEB:
            q, links = await facts.add(s, q)
        elif body.folder:
            if Tier.private != body.tier or Tier.private != q.tier:  # a repeated question keeps the tier it had
                raise Refuse("questions about your files, mail and calendar are always private")
            mine = body.folder in (DESK, ALL)
            if mine:
                about = ("mail", "calendar", "reminder") if body.folder == DESK else ()
                hits = recall.passages(s, body.prompt, about, chat=body.chat)
            else:
                hits = await s.search_docs(Path(body.folder), body.prompt)
            if not hits:
                raise Refuse(
                    "nothing found in "
                    + ({DESK: "your mail and calendar", ALL: "what Hearth holds"}.get(body.folder, "that folder"))
                )
            files = dict.fromkeys(f"file:{path}" for path, line, _ in hits if line)  # mail stays without a name here
            q = q.model_copy(
                update={
                    "used": [*q.used, *files],
                    "context": "\n\n".join(c for c in (q.context, as_context(hits)) if c),
                    "cite": True,
                }
            )
            sources += dict.fromkeys(place(path, line) for path, line, _ in hits)
        yield sse("start", {"sources": sources, "links": [{"name": p.name, "url": p.url} for p in links]})
        before = s.store.db.execute("SELECT coalesce(max(id),0) FROM answers").fetchone()[0]
        says: list[str] = []
        text = ""
        async for chunk in s.answer(q, use_cache=body.redo is None, say=says.append):
            while says:
                yield sse("say", says.pop(0))
            text += chunk
            yield sse("chunk", chunk)
        row = s.store.db.execute(
            "SELECT id,model,receipt FROM answers WHERE id>? AND chat=? AND source!='job' ORDER BY id DESC LIMIT 1",
            (before, q.chat),
        ).fetchone()
        if row and body.redo is not None and not body.compare:
            talk.replace_last(s.store, q.chat)
        got = ENV.get_template("_memory.html").render(x=context.explain(s.store, row and row[2]))
        yield sse(
            "done", {"id": row and row[0], "model": row and row[1], "html": render.answer_html(text), "memory": got}
        )
    except (ProviderError, Refuse, talk.TalkError, projects.ProjectError) as e:
        yield sse("error", str(e))
    except typer.Exit:
        yield sse("error", "Hearth's settings have a problem, run: ask doctor")
    finally:
        hub.active -= 1
        hub.last_use = time.time()
        if s:
            s.close()


async def checking(aid: int, model: str, hub: Daemon):
    """What a second model says about one answer, as server sent events. Closing the page stops it."""
    hub.active += 1
    s = None
    try:
        s = Session()
        said: asyncio.Queue[str] = asyncio.Queue()
        work = asyncio.create_task(second.run(s, talk.get(s.store, aid), model or None, said.put_nowait))
        try:
            while not work.done() or not said.empty():
                with contextlib.suppress(TimeoutError):
                    yield sse("say", await asyncio.wait_for(said.get(), 0.1))
            c = work.result()
        finally:
            work.cancel()
            await asyncio.wait({work})  # it still writes down that it was stopped
        yield sse("done", {"verdict": c.verdict, "title": c.title, "html": render.answer_html(c.text)})
    except (ProviderError, talk.TalkError) as e:
        yield sse("error", str(e))
    except typer.Exit:
        yield sse("error", "Hearth's settings have a problem, run: ask doctor")
    finally:
        hub.active -= 1
        hub.last_use = time.time()
        if s:
            s.close()


def live(s: Session) -> dict:
    counts = dict(s.store.db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
    return {
        "approvals": len(inbox.waiting(s.store)),
        "due": len(reminders.due(s.store, datetime.now())),
        "running": counts.get("running", 0),
        "queued": counts.get("queued", 0),
        "failed": counts.get("failed", 0),
    }


def make_app(hub: Daemon, auth: Auth) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    env = ENV
    version = hub.code

    def page(name: str, s: Session, status: int = 200, /, **ctx: Any) -> HTMLResponse:
        hub.last_use = time.time()
        html = env.get_template(f"{name}.html").render(
            nav=NAV, groups=GROUPS, page=name, csrf=auth.csrf, v=version, live=live(s), notice=s.billing_notice(), **ctx
        )
        return HTMLResponse(html, status)

    @contextlib.contextmanager
    def opened():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    def back(to: str, message: str = "") -> HTMLResponse:
        """htmx follows HX-Location without a full reload."""
        where = json.dumps({"path": to, "target": "#main", "select": "#main", "swap": "outerHTML"})
        flash = json.dumps({"flash": message}) if message else "{}"
        return HTMLResponse("", headers={"HX-Location": where, "HX-Trigger": flash})

    @app.exception_handler(typer.Exit)
    async def settings_problem(_: Request, e: typer.Exit):
        return PlainTextResponse("Hearth's settings have a problem. In a terminal, run: ask doctor", 500)

    @app.get("/login")
    async def login(code: str = "", go: str = ""):
        if not auth.redeem(code):
            return PlainTextResponse("This link was used or is too old. In a terminal, run: ask dashboard", 401)
        auth.logins.times.clear()
        r = RedirectResponse("/quick" if go == "quick" else "/today", 303)
        r.set_cookie(COOKIE, auth.token, max_age=30 * 86400, httponly=True, samesite="strict", path="/")
        return r

    # Assistant

    @app.get("/today")
    async def today():
        with opened() as s:
            d, now = desk.Desk(s), datetime.now()
            try:
                v = write.view(s, d, now)
            finally:
                d.close()
            what = WHAT.format(days=desk.settings(s)["mail_days"])
            return page("today", s, plan=schedule(v["day"]), how=write.HOW, what=what, **v)

    @app.post("/today/draft")
    async def draft(request: Request):
        f = await form(request)
        with opened() as s:
            d = desk.Desk(s)
            m = next((m for m in d.mails() if m.id == f.get("id")), None)
            d.close()
            if not m or f.get("how", "yes") not in write.HOW:
                raise HTTPException(404, "that mail is gone, reload the page")
            try:
                text = await write.draft(s, m, f.get("how", "yes"), f.get("words", ""))
            except ProviderError as e:
                return page("draft", s, error=str(e))
            to = think.answer_to(m)
            return page("draft", s, text=text, to=to, link=write.mailto(m, text), careful=think.careful(m))

    @app.post("/today/remind")
    async def remind(request: Request):
        f = await form(request)
        if not (text := f.get("text", "").strip()):
            return back("/today", "Write what to remember first.")
        try:
            due = datetime.fromtimestamp(float(f["due"])) if f.get("due") else None
        except (ValueError, OverflowError, OSError):
            raise HTTPException(422, "that date is not valid") from None
        with opened() as s:
            now = datetime.now()
            rid = reminders.add(s.store, text, now, due)
            r = next(x for x in reminders.open_(s.store) if x["id"] == rid)
        said = f"{dayname(r['due'])} {datetime.fromtimestamp(r['due']):%H:%M}" if r["due"] else "without a date"
        return back("/today", f"Added, {said}.")

    @app.post("/today/hide")
    async def hide(request: Request):
        f = await form(request)
        with opened() as s:
            d = desk.Desk(s)
            d.put("hidden", [*d.get("hidden", []), f.get("id", "")][-500:])
            d.close()
        return back("/today", "Hidden. The mail itself is unchanged.")

    @app.get("/today/reminder/{rid}.ics")
    async def ics(rid: int):
        with opened() as s:
            r = next((x for x in reminders.open_(s.store) if x["id"] == rid), None)
        if not r:
            raise HTTPException(404, "no such reminder")
        head = {"Content-Disposition": 'attachment; filename="reminder.ics"'}
        return PlainTextResponse(reminders.ics(r), headers=head, media_type="text/calendar")

    @app.post("/today/reminder/{rid}/{action}")
    async def reminder(rid: int, action: str):
        if action not in ("done", "snooze"):
            raise HTTPException(404)
        with opened() as s:
            (reminders.done if action == "done" else reminders.snooze)(s.store, rid, datetime.now())
        return back("/today", "Done." if action == "done" else "Moved to tomorrow, 09:00.")

    reads: set[asyncio.Task] = set()

    async def read() -> None:
        """Runs beside the page, since Mail can take minutes."""

        def once() -> str:
            with opened() as own:  # its own session, since this runs in a thread
                return desk.refresh(own, ask=True)

        problem = ""
        try:
            for _ in range(100):
                if not (await asyncio.to_thread(once)).startswith("already"):
                    break
                await asyncio.sleep(1)  # the regular read is running, this one comes after it
        except (OSError, ValueError, ProviderError) as e:
            problem = str(e)
        with opened() as s:
            d = desk.Desk(s)
            d.put("reading", None)
            if problem:
                d.put("problems", {"mail and calendar": problem})
            d.close()

    @app.get("/today/progress")
    async def progress(texts: bool = False):
        with opened() as s:
            d = desk.Desk(s)
            try:
                now = write.desk_reading(d)
            finally:
                d.close()
            if not texts and not (now and not now["texts"]):
                return back("/today")  # the mails are there. Later nothing is reloaded, a person may be writing
            return page("reading", s, reading=now, done=not now)

    @app.post("/today/{action}")
    async def assistant(action: str):
        with opened() as s:
            d = desk.Desk(s)
            try:
                if action == "sample":
                    if desk.settings(s)["enabled"]:
                        return back("/today", "Your own mail is connected, so there is no sample.")
                    sample.fill(d, datetime.now())
                elif action == "clear" and d.get("sample"):
                    desk.clear(d)
                elif action == "connect":
                    switch(s, True)
                elif action == "off":
                    d.close()
                    switch(s, False)
                    return back("/settings", "Disconnected. The copy of your mail and calendar is deleted.")
                elif action != "refresh":
                    raise HTTPException(404)
            except (ProviderError, ValueError, OSError) as e:
                return back("/today", str(e))
            finally:
                d.close()
        if action in ("connect", "refresh") and not reads:
            with opened() as s:
                d = desk.Desk(s)
                d.put("reading", {"since": time.time(), "found": 0, "texts": False, "gmail": desk.settings(s)["gmail"]})
                d.close()
            reads.add(task := asyncio.create_task(read()))
            task.add_done_callback(reads.discard)
        return back("/today")

    # Chat

    @app.get("/quick")
    async def quick(c: str = ""):
        """The chat alone, for the window that the shortcut opens."""
        return await chat(c, True)

    @app.get("/")
    async def full(c: str = ""):
        return await chat(c, False)

    async def chat(c: str, quick: bool):
        with opened() as s:
            turns, pins = [], graph.pinned(s.store.db)
            if c:
                q = "SELECT id,ts,model,tier,request,answer,rating,receipt FROM answers WHERE chat=? AND replaced=0 ORDER BY id"
                turns = [
                    {
                        "id": i,
                        "ts": ts,
                        "model": m,
                        "tier": t,
                        "q": Question.model_validate_json(r),
                        "answer": a,
                        "rating": n,
                        "memory": context.explain(s.store, got),
                        "pinned": f"answer:{i}" in pins,
                    }
                    for i, ts, m, t, r, a, n, got in s.store.db.execute(q, (c,))
                ]
                if not turns:
                    raise HTTPException(404, "no such conversation")
            recent = s.store.db.execute(
                "SELECT chat, max(id), json_extract(request,'$.prompt'), tier FROM answers WHERE chat!='' AND source!='job' "
                "AND replaced=0 GROUP BY chat ORDER BY 2 DESC LIMIT 30"
            ).fetchall()
            Index(s.store)
            folders = [r[0] for r in s.store.db.execute("SELECT DISTINCT root FROM files ORDER BY root")]
            return page(
                "chat",
                s,
                chat=c or uuid.uuid4().hex,
                turns=turns,
                tier=turns[-1]["tier"] if turns else s.default.value,
                recent=recent,
                folders=folders,
                desk=desk.path().exists(),
                web=facts.enabled(s),
                projects=projects.every(s.store),
                models=[m for m in s.allow if m.enabled],
                spent=s.store.spent(),
                saving=s.save,
                memory=cli_memory.enabled(s),
                quick=quick,
            )

    @app.post("/chat/send")
    async def send(request: Request):
        try:
            body = Send.model_validate_json(await request.body())
        except ValidationError as e:
            raise HTTPException(422, "; ".join(x["msg"] for x in e.errors())) from e
        return StreamingResponse(stream(body, hub), media_type="text/event-stream")

    @app.post("/chat/warm")
    async def warm(request: Request):
        """A person began to type, so load the model that will answer. No text is sent or kept."""
        f = await form(request)
        try:
            tier = Tier(f.get("tier", ""))
        except ValueError as e:
            raise HTTPException(422, "no such tier") from e
        with opened() as s:
            s.warm(tier, f.get("model", ""))
        return Response(status_code=204)

    @app.post("/chat/read")
    async def read_file(request: Request):
        """The text of a PDF or picture, for the person to send with a question. Nothing is kept."""
        name = unquote(request.headers.get("x-file-name", "")).replace("\0", "").split("/")[-1][:200]
        with opened() as s:
            if rule := _is_blocked(Path(name), [*BLOCKED, *s.files.get("blocked", [])]):
                raise HTTPException(422, f"{name} matches blocked path {rule}")
        if not reader.reads(name):
            raise HTTPException(422, f"{name} is not a PDF or a picture")
        try:
            text = await asyncio.to_thread(reader.read, await request.body(), name)
        except reader.Unreadable as e:
            raise HTTPException(422, f"{name} cannot be read, {e}") from e
        return {"name": name, "text": reader.whole(text)[:MAX_BYTES]}

    @app.get("/chat/{cid}.md")
    async def markdown(cid: str):
        with opened() as s:
            try:
                text = talk.markdown(s.store, cid)
            except talk.TalkError as e:
                raise HTTPException(404, str(e)) from e
        return PlainTextResponse(text, headers={"Content-Disposition": 'attachment; filename="hearth-chat.md"'})

    @app.get("/why/{aid}")
    async def why(aid: int):
        with opened() as s:
            try:
                a = talk.get(s.store, aid)
            except talk.TalkError as e:
                raise HTTPException(404, str(e)) from e
            return page("why", s, a=a, d=Decision.model_validate_json(a["decision"]))

    @app.get("/answer/{aid}")
    async def one(aid: int):
        with opened() as s:
            try:
                return page("answer", s, a=talk.get(s.store, aid))
            except talk.TalkError as e:
                raise HTTPException(404, str(e)) from e

    @app.post("/memory/{action}")
    async def memory(action: str, request: Request):
        """What a person decides about an earlier answer or note."""
        f = await form(request)
        with opened() as s:
            try:
                note = cli_memory.decide(s, action, f.get("ref", ""), f.get("new", ""))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        return PlainTextResponse(note)

    @app.post("/chat/{cid}/delete")
    async def forget(cid: str):
        with opened() as s:
            try:
                talk.forget(s.store, cid)
            except talk.TalkError as e:
                raise HTTPException(404, str(e)) from e
        return Response(status_code=204)

    @app.post("/check/{aid}")
    async def check(aid: int, request: Request):
        model = (await form(request)).get("model", "")
        return StreamingResponse(checking(aid, model, hub), media_type="text/event-stream")

    @app.post("/rate/{aid}/{way}")
    async def rate(aid: int, way: str, request: Request):
        if way not in ("up", "down", "flag"):
            raise HTTPException(404)
        with opened() as s:
            try:
                note = feedback.mark(s.store, way, (await form(request)).get("reason", ""), aid)
            except feedback.NothingToMark as e:
                raise HTTPException(400, str(e)) from e
        return PlainTextResponse(note)

    # Numbers

    @app.get("/overview")
    async def overview(days: int = 7):
        days = days if days in (7, 30, 90) else 7
        with opened() as s:
            o = data.overview(s, days)
            chart = render.columns(
                o["days"],
                [("On this Mac", "s1", o["local"]), ("Cloud", "s2", o["cloud"]), ("Cache", "s3", o["cached"])],
            )
            quotas = data.quotas(s)
            for q in quotas:
                q["meter"] = Markup(render.meter(q["share"], f"{q['share']:.0%} of today's limit used"))
            return page("overview", s, o=o, n=days, chart=Markup(chart), quotas=quotas)

    @app.get("/health")
    async def health():
        """Loaded after the page, since asking Ollama can take a moment."""
        with opened() as s:
            return page("health", s, checks=await checks.run_all(s, daemon=False), up=time.time() - hub.started)

    @app.get("/activity")
    async def activity(days: int = 7, only: str = "", model: str = ""):
        with opened() as s:
            total, rows = data.activity(s, min(max(days, 1), 3650), only, model)
            return page("activity", s, rows=rows, total=total, days=days, only=only, model=model)

    # Approvals

    @app.get("/approvals")
    async def approvals():
        with opened() as s:
            past = s.store.db.execute(
                "SELECT ts,event FROM audit WHERE event LIKE 'approved %' OR event LIKE 'denied %' ORDER BY id DESC LIMIT 20"
            ).fetchall()
            return page("approvals", s, waiting=inbox.waiting(s.store), past=past)

    @app.post("/approvals/{rid}/{choice}")
    async def choose(rid: int, choice: str, request: Request):
        if choice not in ("approve", "deny"):
            raise HTTPException(404)
        with opened() as s:
            done = inbox.decide(s.store, rid, (await form(request)).get("hash", ""), choice == "approve")
        said = {"approve": "Approved. It runs in the terminal that asked.", "deny": "Denied."}[choice]
        return back("/approvals", said if done else "That request is gone or has changed. Nothing was approved.")

    # Models

    @app.get("/models")
    async def models():
        with opened() as s:
            try:
                have = await s.ollama.installed()
            except ProviderError:
                have = None
            rows = [data.model_row(s, m, have) for m in s.allow if not m.paid]
            paid = [
                {**data.model_row(s, m, have), "key": bool(secrets.get_secret(m.key_name))} for m in paid_catalogue()
            ]
            limit, spent = s.policy["paid"]["monthly_limit"], s.store.spent()
            notes: dict[str, list[str]] = {}
            for r in paid:
                if text := before(r["m"]):
                    notes.setdefault(text, []).append(r["m"].name)
            return page(
                "models", s, rows=rows, free=[data.model_row(s, m, have) for m in cloud_catalogue(paid=False)], paid=paid, limit=limit, spent=spent,
                notes=notes.items(),
                meter=Markup(render.meter(spent / limit, f"{spent / limit:.0%} of the monthly limit used")) if limit else "",
                command=command(), path=find_config_dir() / "allowlist.toml", shipped=find_config_dir() == PROJECT_CONFIG,
                ollama=have is not None,
            )  # fmt: skip

    @app.post("/models/{action}")
    async def change_model(action: str, request: Request):
        mid = (await form(request)).get("id", "")
        path = find_config_dir() / "allowlist.toml"
        with opened() as s:
            m = next((x for x in s.allow if x.id == mid), None)
            if not m or not m.enabled:
                raise HTTPException(404, "no such enabled model")
            stamp = date.today().isoformat()
            if action == "disable":
                set_fields(path, {mid}, {"enabled": False})
                s.store.audit(f"disabled {mid}")
                said = f"{mid} is off. To turn it on again, set enabled = true in {path}"
                if not m.local and not m.paid:
                    said = f"{mid} is off. To turn it on again: {command()} cloud {m.short}"
                if m.paid:
                    said = f"{mid} is off. To turn it on again: {command()} paid on {m.aliases[0]}"
            elif action == "reviewed":
                fields = {"reviewed": stamp} if m.local or m.paid else {"reviewed": stamp, "billing_confirmed": stamp}
                set_fields(path, {mid}, fields)
                s.store.audit(f"reviewed {mid}" if m.local or m.paid else f"billing confirmed off {mid}")
                said = f"{mid} is reviewed for {s.max_age} days."
            elif action == "verify":
                if not data.model_row(s, m, None)["can_verify"]:
                    raise HTTPException(400, "only enabled public models that pass their checks can be verified")
                began = time.time()
                try:
                    ask = Question(prompt="Reply with the single word: ready", tier=Tier.public, model=mid)
                    got = "".join([c async for c in s.stream(ask, False)])
                    said = f"{mid} answered in {time.time() - began:.1f} s: {got[:60]}"
                except ProviderError as e:
                    said = f"{mid} failed: {e}"
            else:
                raise HTTPException(404)
        return back("/models", said)

    # Search

    @app.get("/search")
    async def search(q: str = "", kind: str = "", tier: str = "", model: str = "", folder: str = ""):
        with opened() as s:
            Index(s.store)
            folders = s.store.db.execute("SELECT root,count(*) FROM files GROUP BY root ORDER BY root").fetchall()
            hits: list = []
            note = ""
            if folder and q and folder in {f for f, _ in folders}:
                try:
                    hits = await s.search_docs(Path(folder), q, reorder=False)
                except ProviderError as e:
                    note = str(e)
            kind = kind if kind in recall.KINDS else ""
            old = kind == "chat" and bool(tier or model or not q)  # the plain list, newest first
            found = talk.search(s.store, q, 200 if tier or model else 50) if old and not folder else []
            found = [a for a in found if (not tier or a["tier"] == tier) and (not model or a["model"] == model)][:50]
            all_ = [] if folder or old else recall.find(s, q, [kind] if kind else (), 30, typing=True)
            return page(
                "search", s, q=q, kind=kind, kinds=recall.KINDS, old=old, everything=all_, tier=tier, model=model, folder=folder, folders=folders, found=found, hits=hits, note=note,
                models=[m.id for m in s.allow],
            )  # fmt: skip

    # Jobs

    @app.get("/jobs")
    async def job_list(only: str = ""):
        with opened() as s:
            q = "SELECT id,ts,status,request,error,attempts,not_before,finished FROM jobs WHERE ?='' OR status=? ORDER BY id DESC LIMIT 100"
            names = ("id", "ts", "status", "q", "error", "attempts", "not_before", "finished")
            rows = [dict(zip(names, r, strict=True)) for r in s.store.db.execute(q, (only, only))]
            for r in rows:
                r["q"] = Question.model_validate_json(r["q"])
            return page("jobs", s, rows=rows, only=only, hold=jobs.power_block())

    @app.get("/jobs/{jid}")
    async def job(jid: int):
        with opened() as s:
            row = s.store.db.execute("SELECT status,request,result,error FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row:
                raise HTTPException(404, "no such job")
            return page(
                "job", s, jid=jid, status=row[0], q=Question.model_validate_json(row[1]), result=row[2], error=row[3]
            )

    @app.post("/jobs/{jid}/{action}")
    async def change_job(jid: int, action: str):
        if action not in ("retry", "cancel"):
            raise HTTPException(404)
        with opened() as s:
            done = (jobs.retry if action == "retry" else jobs.cancel)(s.store, jid)
        if done and action == "retry":
            jobs.spawn_worker()
        return back(
            "/jobs", {"retry": "Queued again.", "cancel": "Cancelled."}[action] if done else "It has already changed."
        )

    # Evals

    @app.get("/evals")
    async def evals():
        with opened() as s:
            q = (
                "SELECT model,suite,sum(ok),count(*),max(ts),max(rev) FROM eval_results WHERE id IN "
                "(SELECT max(id) FROM eval_results GROUP BY model,case_id) GROUP BY model,suite ORDER BY model,suite"
            )
            rows = s.store.db.execute(q).fetchall()
            q = (
                "SELECT model,suite,case_id,why FROM eval_results WHERE id IN "
                "(SELECT max(id) FROM eval_results GROUP BY model,case_id) AND ok=0 ORDER BY model,case_id LIMIT 100"
            )
            failed = s.store.db.execute(q).fetchall()
            q = "SELECT id,model,reason,request,answer FROM answers WHERE state='flagged' ORDER BY id"
            flagged = [(i, m, why, Question.model_validate_json(r), a) for i, m, why, r, a in s.store.db.execute(q)]
            return page("evals", s, rows=rows, failed=failed, flagged=flagged)

    @app.post("/evals/{aid}/{action}")
    async def review_flag(aid: int, action: str, request: Request):
        f = await form(request)
        with opened() as s:
            try:
                if action == "accept":
                    lists = [
                        [x.strip() for x in f.get(k, "").splitlines() if x.strip()] for k in ("contains", "avoids")
                    ]
                    said = f"Saved as eval case {feedback.accept(s.store, aid, *lists)}."
                elif action == "reject":
                    feedback.reject(s.store, aid)
                    said = "Dismissed."
                else:
                    raise HTTPException(404)
            except feedback.NothingToMark as e:
                said = str(e)
        return back("/evals", said)

    # Audit, settings, docs

    @app.get("/audit")
    async def audit(before: int = 0):
        with opened() as s:
            q = "SELECT id,ts,event,hash FROM audit WHERE ?=0 OR id<? ORDER BY id DESC LIMIT 100"
            rows = s.store.db.execute(q, (before, before)).fetchall()
            return page("audit", s, rows=rows, intact=s.store.verify_audit(), before=before)

    @app.get("/settings")
    async def settings():
        with opened() as s:
            keys = {k for m in s.allow if not m.local for k in m.needs}
            return page(
                "settings",
                s,
                memory=cli_memory.enabled(s),
                p=s.policy,
                keep={**DEFAULTS, **s.policy.get("retention", {})},
                keys=sorted((k, bool(secrets.get_secret(k))) for k in keys),  # never the value
                folder=find_config_dir(),
                encrypted=bool(s.db_key),
                a=desk.settings(s),
                web=facts.settings(s),
                backups=s.backup_dir,
            )

    @app.post("/settings")
    async def save_settings(request: Request):
        f = await form(request)
        values: dict[str, str | bool | int | float] = {}
        try:
            if f.get("public_order") not in ("cloud_first", "local_first"):
                raise ValueError("choose which models answer public questions first")
            values["public_order"] = f["public_order"]
            for k in DEFAULTS:
                values[f"retention.{k}"] = days = int(f.get(k, ""))
                if not 0 <= days <= 36500:
                    raise ValueError(f"{k} must be between 0 and 36500 days")
            for k in ("history.save", "jobs.notify", "search.rerank"):
                values[k] = f.get(k) == "on"
            values["search.embed_model"] = f.get("search.embed_model", "").strip()
            for k in ("overview.price_in", "overview.price_out"):
                values[k] = price = float(f.get(k) or 0)
                if not 0 <= price < 10_000:
                    raise ValueError("a price must be a positive number")
            values["overview.price_source"] = f.get("overview.price_source", "").strip()
            if "assistant.brief_at" in f:
                values["assistant.brief_at"] = f["assistant.brief_at"].strip()
                values |= {k: f.get(k) == "on" for k in ("assistant.mail", "assistant.calendar", "assistant.reminders")}
            set_policy(find_config_dir() / "policy.toml", values)
        except (ValueError, OSError) as e:
            return back("/settings", f"Not saved: {e}")
        with opened() as s:
            s.store.audit("settings changed in the dashboard")
        return back("/settings", "Saved.")

    @app.post("/settings/memory/{action}")
    async def memory_switch(action: str):
        if action not in ("on", "off"):
            raise HTTPException(404)
        with opened() as s:
            try:
                cli_memory.switch(s, action == "on")
            except (ValueError, OSError) as e:
                return back("/settings", str(e))
        return back("/settings", f"Notes from earlier chats are {action}.")

    @app.post("/settings/web/{action}")
    async def web_facts(action: str):
        if action not in ("on", "off"):
            raise HTTPException(404)
        with opened() as s:
            try:
                cli_facts.switch(s, action == "on")
            except (ValueError, OSError) as e:
                return back("/settings", str(e))
        return back("/settings", f"Facts from the web are {action}.")

    @app.post("/settings/{action}")
    async def do(action: str):
        if action == "signout":
            auth.token = random_secrets.token_hex(32)
            secrets.set_secret(SESSION, auth.token)
            return HTMLResponse("", headers={"HX-Refresh": "true"})
        with opened() as s:
            if action == "backup":
                try:
                    made = s.backup(force=True)
                    said = f"Wrote {made.name if made else 'nothing'}."
                except (OSError, crypto.CryptoError) as e:
                    said = f"Backup failed: {e}"
            elif action == "clear-cache":
                n = s.store.db.execute("DELETE FROM cache").rowcount
                s.store.db.commit()
                said = f"Deleted {n} cached answers."
            else:
                raise HTTPException(404)
        return back("/settings", said)

    @app.get("/docs")
    @app.get("/docs/{name}")
    async def docs(name: str = "README.md"):
        pages = {
            p.name: p
            for p in [DOCS_DIR.parent / "README.md", DOCS_DIR.parent / "CHANGELOG.md", *sorted(DOCS_DIR.glob("*.md"))]
            if p.exists()
        }
        if name not in pages:
            raise HTTPException(404, "no such page")
        with opened() as s:
            return page("docs", s, names=list(pages), name=name, body=Markup(render.doc_html(pages[name].read_text())))

    @app.get("/events")
    async def events(request: Request):
        """Counts for the menu. An open page also keeps the daemon awake."""

        async def go():
            hub.active += 1
            try:
                last = None
                while not hub.stop.is_set() and not await request.is_disconnected():
                    with opened() as s:
                        now = live(s)
                    yield sse("live", now) if now != last else ": still here\n\n"
                    last = now
                    pause = 6 if s.db_key else 2  # an encrypted database needs a Keychain lookup each time
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(hub.stop.wait(), pause)
            finally:
                hub.active -= 1
                hub.last_use = time.time()

        return StreamingResponse(go(), media_type="text/event-stream")

    return app


class Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, sock: socket.socket):
        super().__init__(config)
        self.sock = sock

    @contextlib.contextmanager
    def capture_signals(self):  # the daemon handles its own shutdown
        yield

    async def serve(self, sockets: list[socket.socket] | None = None) -> None:
        await super().serve([self.sock])


def serve_on(hub: Daemon, sock: socket.socket) -> Server:
    auth = Auth(secrets.ensure_secret(SESSION), f"http://127.0.0.1:{sock.getsockname()[1]}")
    hub.login = auth.link
    hub.extra["dashboard"] = auth.origin
    config = uvicorn.Config(
        Guard(make_app(hub, auth), auth),
        log_config=None,
        access_log=False,
        server_header=False,
        proxy_headers=False,
        ws="none",
        timeout_graceful_shutdown=3,
    )
    return Server(config, sock)
