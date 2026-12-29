"""Recall: one search over everything Hearth holds. It runs on this Mac and needs no model."""

import json
import re
from datetime import datetime, timedelta

import pytest
from test_assistant import NOW, event, go, mail
from test_web import Site, conf, ollama  # noqa: F401

from airouter import cli, recall
from airouter.assistant import desk, reminders
from airouter.providers.base import CITE, messages
from airouter.rag import Index, as_context
from airouter.session import Session
from airouter.store import crypto, upkeep
from airouter.store.db import WISH, Store
from airouter.types import Decision, Request, Tier

LONG = "Filler about nothing at all. " * 120


def said(s, prompt, answer, chat="c" * 32, tier=Tier.private):
    s.store.save_answer(
        "ask",
        "ollama/qwen3.5:4b",
        Request(prompt=prompt, chat=chat),
        Decision(tier=tier, task="chat", candidates=[]),
        answer,
    )


def put(s, mails=(), events=(), todos=()):
    d = desk.Desk(s)
    rows = {"mail": mails, "calendar": events, "reminders": todos}
    d.fill(
        {
            k: {"state": "ok", "items": [x if isinstance(x, dict) else x.model_dump() for x in v]}
            for k, v in rows.items()
        },
        days=36500,
    )
    d.close()


@pytest.fixture
def full(conf, tmp_path):  # noqa: F811
    """A little of everything, all about the same budget."""
    s = Session()
    said(s, "How do I plan a budget?", "Start with the fixed costs.")
    said(s, "Why is the sky blue?", "Because of scattering.", "d" * 32)
    s.store.db.execute("INSERT INTO notes(ts,text) VALUES(1,'The budget code is 4471')")
    s.store.db.commit()
    reminders.add(s.store, "send the budget tomorrow 5pm", NOW)
    put(
        s,
        [
            mail(id="1", subject="Spring budget", text=LONG + "The print costs are 900 euros. " + LONG),
            mail(id="2", subject="Lunch", text="Noodles?"),
        ],
        [event("Budget review", people=[{"name": "Mei Tan", "email": "mei@example.com"}]), event("Dentist", day=1)],
        [{"id": "t", "title": "Print the budget", "due": NOW.timestamp()}],
    )
    folder = tmp_path / "files"
    folder.mkdir()
    (folder / "plan.md").write_text("intro\n\nThe budget has three parts.")
    Index(s.store).update(folder)
    yield s
    s.close()


def kinds(hits):
    return {h.kind for h in hits}


def test_one_search_finds_every_kind(full):
    hits = recall.find(full, "budget", now=NOW)
    assert kinds(hits) == {"chat", "note", "reminder", "mail", "calendar", "file"}
    assert not [h for h in hits if "sky" in h.title or "Lunch" in h.title or "Dentist" in h.title]


def test_word_forms_match_and_rare_words_count_more(full):
    assert recall.find(full, "budgets", now=NOW)
    assert recall.find(full, "what were the printing costs of the budget?", now=NOW)[0].title == "Spring budget"
    assert recall.find(full, "scattering budget", now=NOW)[0].title == "Why is the sky blue?"


def test_the_text_shown_is_the_part_that_matches(full):
    h = recall.find(full, "print costs euros", now=NOW)[0]
    shown = "".join(t for t, _ in h.parts)
    assert "900 euros" in shown and len(shown) < 400
    assert {t.lower() for t, hit in h.parts if hit} >= {"print", "costs", "euros"}


def test_only_one_kind_when_asked(full):
    assert kinds(recall.find(full, "budget", ["mail"], now=NOW)) == {"mail"}
    assert kinds(recall.find(full, "budget", ["note", "file"], now=NOW)) == {"note", "file"}


def test_people_are_found_by_name_and_address(full):
    assert recall.find(full, "mei", now=NOW)[0].title == "Budget review"
    assert recall.find(full, "priya@example.com", now=NOW)[0].kind == "mail"
    assert recall.find(full, "name email", ["calendar"], now=NOW) == []  # names of fields are not words


def test_a_day_in_the_question_finds_what_is_on_it(full):
    assert recall.find(full, "what meetings do I have tomorrow", now=NOW)[0].title == "Dentist"
    got = recall.find(full, "today", now=NOW)
    assert {"Budget review", "Print the budget"} <= {h.title for h in got} and "Dentist" not in {h.title for h in got}
    assert recall.find(full, "mail from yesterday", now=NOW + timedelta(days=1))[0].kind == "mail"


def test_half_a_word_is_enough_while_typing(full):
    assert recall.find(full, "budg", now=NOW, typing=True) and not recall.find(full, "budg", now=NOW)


@pytest.mark.parametrize(
    "q",
    [
        "",
        "  ",
        "?!",
        '"',
        "budget AND (",
        "NEAR(a b)",
        "title:x*",
        "' OR 1=1 --",
        "\0",
        "the of a",
        "ü",
        "x" * 5000,
        "a " * 3000,
    ],
)
def test_no_question_breaks_it(full, q):
    recall.find(full, q, now=NOW, typing=True)


def test_replaced_answers_and_this_conversation_are_left_out(full):
    assert "chat" not in kinds(recall.find(full, "budget", now=NOW, chat="c" * 32))
    full.store.db.execute("UPDATE answers SET replaced=1")
    assert "chat" not in kinds(recall.find(full, "budget", now=NOW))


def raw(db):
    return b"".join(bytes(r[0]) for r in db.execute("SELECT block FROM recall_data") if r[0])


def test_what_is_deleted_leaves_the_index_too(full):
    assert b"scatter" in raw(full.store.db)
    full.store.db.execute("UPDATE answers SET ts=1")
    full.store.db.execute("DELETE FROM notes")
    upkeep.prune(full.store, {}, force=True)
    assert kinds(recall.find(full, "budget", now=NOW)) == {"reminder", "mail", "calendar", "file"}
    assert b"scatter" not in raw(full.store.db) and b"4471" not in raw(full.store.db)
    d = desk.Desk(full)
    assert b"oodl" in raw(d.db)
    d.fill({"mail": {"state": "ok", "items": []}})
    assert b"oodl" not in raw(d.db) and b"euro" not in raw(d.db)
    desk.clear(d)
    assert b"dentist" not in raw(d.db)
    d.close()
    assert kinds(recall.find(full, "budget dentist", now=NOW)) == {"reminder", "file"}


def test_a_changed_mail_is_found_by_its_new_text_only(full):
    put(full, [mail(id="1", subject="Spring budget", text="Now about giraffes.")])
    assert recall.find(full, "giraffes", now=NOW) and not recall.find(full, "euros", now=NOW)


def test_unchanged_mail_is_not_written_again(full):
    d = desk.Desk(full)
    before = d.db.total_changes
    items = [m.model_dump() for m in d.every_mail()]
    d.fill({"mail": {"state": "ok", "items": items}}, days=36500)
    assert d.db.total_changes - before < 10  # only the notes on when it was read
    d.close()


def test_an_older_database_is_indexed_once(tmp_path):
    p = tmp_path / "old.db"
    s = Store(p)
    s.save_answer(
        "ask",
        "m",
        Request(prompt="Where are giraffes?" + WISH),
        Decision(tier=Tier.private, task="chat", candidates=[]),
        "In Kenya.",
    )
    for (name,) in s.db.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
        s.db.execute(f"DROP TRIGGER {name}")
    s.db.execute("DROP TABLE recall")
    s.db.commit()
    s.db.close()
    for _ in range(2):
        s = Store(p)
        assert len(s.db.execute("SELECT rowid FROM recall WHERE recall MATCH 'giraffe'").fetchall()) == 1
        assert not s.db.execute("SELECT rowid FROM recall WHERE recall MATCH 'passage'").fetchall()
        s.db.close()


def test_it_still_works_after_the_database_is_encrypted(tmp_path):
    p, key = tmp_path / "x.db", "a" * 64
    s = Store(p)
    save = lambda s, q: s.save_answer(
        "ask", "m", Request(prompt=q), Decision(tier=Tier.private, task="chat", candidates=[]), "yes"
    )
    save(s, "giraffes")
    s.db.close()
    crypto.convert(p, None, key)
    s = Store(p, key)
    save(s, "zebras")
    assert [
        len(s.db.execute(f"SELECT rowid FROM recall WHERE recall MATCH '{w}'").fetchall()) for w in ("giraffe", "zebra")
    ] == [1, 1]
    s.db.close()
    assert b"giraffe" not in p.read_bytes()


def test_mail_is_never_copied_into_the_database_that_is_backed_up(full):
    recall.find(full, "noodles lunch euros", now=NOW)
    full.store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"oodl" not in raw(full.store.db) and b"Noodles" not in b"".join(
        p.read_bytes() for p in desk.path().parent.glob("*.db") if p.name != "desk.db"
    )


def test_nothing_is_made_for_someone_without_the_assistant(conf):  # noqa: F811
    s = Session()
    recall.find(s, "budget")
    assert not desk.path().exists()


# For a model


def test_a_model_gets_little_to_read(full):
    text = "\n".join(t for _, _, t in recall.passages(full, "print costs of the budget", now=NOW))
    assert "900 euros" in text and len(text) < 6500


def test_the_wish_for_sources_is_not_part_of_the_question():
    r = Request(prompt="Where?", context="x", cite=True)
    assert r.prompt == "Where?" and CITE.strip() in messages(r)[-1]["content"]
    assert CITE.strip() not in messages(Request(prompt="Where?", context="x"))[-1]["content"]


def test_sources_have_names_a_person_knows(full):
    text = as_context(recall.passages(full, "print costs of the budget", now=NOW))
    assert "[mail from Priya Nair, Wed 23 Dec]" in text
    assert "[plan.md:1]" in as_context(recall.passages(full, "three parts", ["file"], now=NOW))


def test_weak_results_are_not_read_by_a_model(full):
    found = recall.find(full, "print costs of the budget", now=NOW)
    assert len(recall.passages(full, "print costs of the budget", now=NOW)) < len(found)
    assert recall.passages(full, "xylophone", now=NOW) == []


# In a terminal


def test_find_in_a_terminal(full):
    r = go.invoke(cli.app, ["find", "print", "costs"])
    assert r.exit_code == 0 and "Spring budget" in r.output and "900 euros" in r.output
    assert "Spring" not in go.invoke(cli.app, ["find", "budget", "--in", "note"]).output
    assert go.invoke(cli.app, ["find", "budget", "--in", "nowhere"]).exit_code == 2
    assert "nothing found" in go.invoke(cli.app, ["find", "xylophone"]).output


def test_find_never_prints_control_characters(full):
    put(full, [mail(id="9", subject="evil \x1b[31mred", text="zeppelin \x1b]0;x\x07")])
    out = go.invoke(cli.app, ["find", "zeppelin"]).output
    assert "evil" in out and "\x1b" not in out and "\x07" not in out


def test_an_answer_from_everything_stays_on_this_mac(full, ollama):  # noqa: F811
    r = go.invoke(cli.app, ["find", "print costs of the budget", "--ask"])
    assert r.exit_code == 0 and "sources:" in r.output and "Priya Nair" in r.output
    assert ollama[-1].tier == Tier.private and "900 euros" in ollama[-1].context and ollama[-1].cite


# On the dashboard


async def test_search_page_shows_all_kinds_and_marks_words(full, ollama):  # noqa: F811
    r = await Site().get("/search?q=budget")
    assert r.status_code == 200
    for want in (
        "Spring <mark>budget</mark>",
        "plan.md",
        "4471",
        "<mark>Budget</mark> review",
        "How do I plan a",
        "Mail from Priya Nair",
    ):
        assert want in r.text, want
    only = await Site().get("/search?q=budget&kind=note")
    assert "4471" in only.text and "plan.md" not in only.text
    assert (await Site().get("/search?q=budget&kind=other")).status_code == 200


async def test_search_page_never_runs_what_a_mail_says(full, ollama):  # noqa: F811
    put(
        full,
        [
            mail(
                id="9",
                subject="<script>alert(1)</script> zeppelin",
                mid='x"onmouseover=alert(1)',
                text="<img src=x> zeppelin",
            )
        ],
    )
    html = (await Site().get("/search?q=zeppelin")).text
    assert (
        "zeppelin" in html
        and "<script>alert" not in html
        and "<img" not in html
        and not re.search(r"<a[^>]*\sonmouse", html)
    )


async def test_chat_can_ask_everything_but_only_in_private(full, ollama):  # noqa: F811
    site = Site()
    r = await site.send(prompt="print costs of the budget", folder="@all")
    assert "Priya Nair" in str(r) and "900 euros" in ollama[-1].context and ollama[-1].tier == Tier.private
    saved = json.loads(full.store.db.execute("SELECT request FROM answers ORDER BY id DESC").fetchone()[0])
    assert saved["prompt"] == "print costs of the budget"
    n = len(ollama)
    r = await site.send(prompt="print costs of the budget", folder="@all", tier="public", chat="b" * 32)
    assert "always private" in str(r) and len(ollama) == n


async def test_chat_offers_everything(full, ollama):  # noqa: F811
    assert 'value="@all"' in (await Site().get("/")).text


def test_it_is_quick(conf):  # noqa: F811
    """Generous, so that it only fails when something is badly wrong."""
    import time

    s = Session()
    for i in range(1500):
        said(s, f"question {i} about budget", f"answer {i} " + "some words here " * 60)
    put(s, [mail(id=str(i), subject=f"mail {i}", text=f"budget {i} " + "more words " * 100) for i in range(600)])
    began = time.perf_counter()
    assert len(recall.find(s, "budget words 77", now=datetime.now())) > 5
    assert time.perf_counter() - began < 1
