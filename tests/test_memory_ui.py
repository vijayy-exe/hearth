"""The receipt under an answer, and what a person can do with it, on the page and in a terminal."""

import json

import pytest
from test_context import FACT, Q, put
from test_web import Site, conf, ollama  # noqa: F401
from typer.testing import CliRunner

from airouter import context, second, talk
from airouter.config import check_policy
from airouter.providers.base import messages
from airouter.session import Session, app
from airouter.store import graph
from airouter.types import Tier

C = "c" * 32


def run(*args):
    return CliRunner().invoke(app, list(args))


async def send(web, prompt=Q, chat=C, **kw):
    return dict(await web.send(chat=chat, prompt=prompt, tier="private", **kw))


def last(ollama):  # noqa: F811
    return json.dumps(messages(ollama[-1]))


async def test_the_page_shows_what_was_used_and_can_answer_without_it(conf, ollama):  # noqa: F811
    s = Session()
    ref = put(s.store, FACT + " <b>now</b>", chat="a" * 32)
    web = Site()
    done = (await send(web))["done"]
    assert "under the blue pot" in last(ollama)
    assert ref in done["memory"] and "Used 1 earlier note" in done["memory"] and "/?c=" + "a" * 32 in done["memory"]
    assert "<b>now" not in done["memory"] and "&lt;b&gt;now" in done["memory"]
    page = (await web.get(f"/?c={C}")).text
    assert ref in page and "Answer without it" in page
    done = (await send(web, redo=done["id"], without=[ref]))["done"]
    assert "blue pot" not in last(ollama) and ref not in done["memory"]


async def test_the_person_decides_about_each_chat(conf, ollama):  # noqa: F811
    put(Session().store, FACT)
    web = Site()
    assert "blue pot" not in (await send(web, memory=False))["done"]["memory"]
    assert "blue pot" not in last(ollama)
    page = (await web.get("/")).text
    assert 'name="memory"' in page and 'data-on="true"' in page


async def test_pin_and_replace_from_the_page(conf, ollama):  # noqa: F811
    s = Session()
    a, b = put(s.store, FACT), put(s.store, "Zebulon moved the spare key to the shed")
    web = Site()
    assert (await web.post("/memory/pin", data={"ref": a})).status_code == 200
    assert graph.pinned(s.store.db) == {a}
    await web.post("/memory/unpin", data={"ref": a})
    assert graph.pinned(s.store.db) == set()
    await web.post("/memory/replaced", data={"ref": a, "new": b})
    assert graph.replaced(s.store.db) == {a: b}
    for bad in ({"ref": "answer:99"}, {"ref": "answer:1;x"}, {"ref": "mail:1"}, {}):
        assert (await web.post("/memory/pin", data=bad)).status_code == 400
    assert (await web.post("/memory/replaced", data={"ref": a, "new": a})).status_code == 400
    assert (await web.post("/memory/explode", data={"ref": a})).status_code == 400


async def test_a_chat_can_be_deleted_from_the_page(conf, ollama):  # noqa: F811
    s = Session()
    put(s.store, FACT, chat=C)
    web = Site()
    assert "Delete this chat" in (await web.get(f"/?c={C}")).text
    assert (await web.post(f"/chat/{C}/delete")).status_code == 204
    assert (await web.post(f"/chat/{C}/delete")).status_code == 404
    assert not s.store.db.execute("SELECT 1 FROM answers").fetchone()


async def test_files_are_named_again_after_a_reload(conf, ollama):  # noqa: F811
    web = Site()
    await send(web, "Read it", files=[{"name": "lease.txt", "text": "Rent is 900."}])
    assert "Sources: lease.txt" in (await web.get(f"/?c={C}")).text
    done = (await send(web, "What did I ask about lease.txt?", chat="d" * 32))["done"]
    assert "Read it" in done["memory"]


async def test_a_question_keeps_its_project(conf, ollama, tmp_path):  # noqa: F811
    from airouter import projects

    s = Session()
    projects.save(s.store, projects.Project(name="alpha", folder=str(tmp_path)))
    web = Site()
    await send(web, FACT, project="alpha")
    assert "blue pot" not in (await send(web, chat="d" * 32))["done"]["memory"]
    assert "blue pot" in (await send(web, chat="e" * 32, project="alpha"))["done"]["memory"]


def test_in_a_terminal(conf, ollama):  # noqa: F811
    s = Session()
    a, b = put(s.store, FACT), put(s.store, "Zebulon moved the spare key to the shed")
    r = run("ask", Q)
    assert "Used 2 earlier notes" in r.output and "blue pot" in last(ollama)
    why = run("why").output
    assert "answer 1" in why and "blue pot" in why and "perhaps changed by 2" in why
    assert "Used" not in run("ask", Q, "--no-memory").output and "blue pot" not in last(ollama)
    assert "only the newer one" in run("memory", "replaced", "1", "2").output
    assert "1 held back" in run("ask", Q).output and "blue pot" not in last(ollama)
    out = run("memory").output
    assert out.startswith("on.") and "replaced  answer 1, by answer 2" in out
    assert "again" in run("memory", "restore", "1").output and not graph.replaced(s.store.db)
    assert "Pinned" in run("memory", "pin", "1").output and graph.pinned(s.store.db) == {a}
    assert run("memory", "pin", "999").exit_code == 1 and b
    assert "links" in run("memory", "rebuild").output


def test_on_and_off(conf, ollama):  # noqa: F811
    put(Session().store, FACT)
    assert "off" in run("memory", "off").output
    assert "blue pot" not in (run("ask", Q).output + last(ollama))
    assert run("memory").output.startswith("off.")
    run("memory", "on")
    run("ask", Q)
    assert "blue pot" in last(ollama)


@pytest.mark.parametrize("bad", ['"false"', "0", '"no"'])
def test_a_wrong_value_is_refused_and_not_taken_as_on(bad):
    import tomllib

    with pytest.raises(ValueError, match="memory"):
        check_policy(tomllib.loads(f"[memory]\nenabled = {bad}"))


async def test_a_second_opinion_sees_what_the_first_model_saw(conf, ollama):  # noqa: F811
    s = Session()
    put(s.store, FACT)
    "".join([c async for c in s.answer(talk.Request(prompt=Q, chat=C, tier=Tier.private))])
    saved = talk.get(s.store)
    assert "blue pot" in context.source(s.store, saved)
    await second.run(s, saved)
    assert "blue pot" in last(ollama) and "Source as a JSON string" in last(ollama)
    s.store.db.execute("UPDATE answers SET tier='public' WHERE id=?", (saved["id"],))
    assert context.source(s.store, talk.get(s.store)) == ""


def test_measure_runs_without_a_model(conf):  # noqa: F811
    out = run("memory", "measure").output
    assert "tune" in out and "second" in out
