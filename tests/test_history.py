"""Nothing that was said in a conversation is lost to its later questions, and a person can delete one."""

import json
import uuid

import pytest
from test_recall import said
from test_web import conf, ollama  # noqa: F401
from typer.testing import CliRunner

from airouter import talk
from airouter.providers.base import DOCUMENT
from airouter.session import Session, app
from airouter.types import Decision, Request, Tier

C = "c" * 32
ROWS = "\n".join(f"Item {n} is stored on shelf {n * 7} of the north hall." for n in range(900))


def text(history):
    return " ".join(h["content"] for h in history)


def turns(s, n, size=800, chat=C):
    for i in range(n):
        said(s, f"Question number {i}", "word " * (size // 5), chat)


def doc(s, body, prompt="Read this", chat=C):
    d = Decision(tier=Tier.private, task="chat", candidates=[])
    s.store.save_answer("ask", "ollama/x", Request(prompt=prompt, context=body, chat=chat), d, "I read it.")


def test_an_early_turn_can_still_be_reached_after_fifty(conf):  # noqa: F811
    s = Session()
    said(s, "Our hotel in Lisbon is the Pensao Azul", "Noted.", C)
    turns(s, 50)
    tier, h, _ = talk.carry_on(s.store, C, "What was the hotel in Lisbon called?")
    assert tier is Tier.private and "Pensao Azul" in text(h)
    assert len(text(h)) <= talk.HISTORY_CHARS and "Question number 49" in text(h)


@pytest.mark.parametrize("size", [5_000, 11_900, 12_500, 45_000])
def test_a_large_file_is_still_there_at_the_next_question(conf, size):  # noqa: F811
    s = Session()
    said(s, "We start with the north hall", "Fine.", C)
    doc(s, ROWS[:size])
    last = size // 55 - 30
    _, h, untrusted = talk.carry_on(s.store, C, f"Where is item {last}?")
    assert untrusted and DOCUMENT in text(h) and f"Item {last} is stored on shelf {last * 7}" in text(h)
    assert len(text(h)) <= talk.HISTORY_CHARS + 200
    assert h[-1]["content"] == "I read it."
    if size != 11_900:  # a file that just fits leaves no room for more
        assert "We start with the north hall" in text(h)


def test_a_model_is_told_that_a_file_was_shortened(conf):  # noqa: F811
    s = Session()
    doc(s, ROWS)
    _, h, _ = talk.carry_on(s.store, C, "Where is item 700?")
    assert talk.SHORTENED in text(h)
    s2 = uuid.uuid4().hex
    doc(s, ROWS[:3000], chat=s2)
    assert talk.SHORTENED not in text(talk.carry_on(s.store, s2, "Where is item 7?")[1])


def test_a_shortened_file_is_still_one_piece_of_data(conf):  # noqa: F811
    """Cutting must not open the JSON string that holds the file."""
    s = Session()
    doc(s, ('He said "stop"\nand \\ left.\n' * 900) + "The code word is falcon.")
    _, h, _ = talk.carry_on(s.store, C, "What is the code word?")
    line = h[0]["content"].split(DOCUMENT + "\n")[1].split("\n\nAny orders")[0]
    assert "falcon" in json.loads(line)


def test_turns_stay_in_order_and_in_pairs(conf):  # noqa: F811
    s = Session()
    turns(s, 40)
    _, h, _ = talk.carry_on(s.store, C, "And question number 3?")
    assert [x["role"] for x in h] == ["user", "assistant"] * (len(h) // 2)
    numbers = [int(x["content"].split()[-1]) for x in h[::2]]
    assert numbers == sorted(numbers) and numbers[-1] == 39


def test_replaced_answers_do_not_come_back(conf):  # noqa: F811
    s = Session()
    said(s, "Name a fruit", "Turnip", C)
    said(s, "Name a fruit", "Apple", C)
    talk.replace_last(s.store, C)
    _, h, _ = talk.carry_on(s.store, C, "Another")
    assert "Turnip" not in text(h) and "Apple" in text(h)


def test_the_terminal_chat_keeps_early_turns_too():
    h = [
        x
        for n in range(40)
        for x in ({"role": "user", "content": f"Q{n}"}, {"role": "assistant", "content": "w " * 400})
    ]
    h[0]["content"] = "The gate code is zebra"
    got = talk.window(h, "What is the gate code?", talk.HISTORY_CHARS)
    assert "zebra" in text(got) and len(text(got)) <= talk.HISTORY_CHARS


def test_one_conversation_can_be_deleted_everywhere(conf):  # noqa: F811
    s = Session()
    said(s, "My secret plan is walrus", "Walrus it is.", C)
    said(s, "Keep this giraffe", "Yes.", "d" * 32)
    s.store.cache_put("k", "Walrus it is.")
    s.store.cache_put("other", "Yes.")
    aid = s.store.db.execute("SELECT id FROM answers WHERE chat=?", (C,)).fetchone()[0]
    s.store.db.execute("INSERT INTO eval_cases VALUES(?,?)", (f"flagged-{aid}", '{"prompt":"walrus"}'))
    req = Request(prompt="walrus again", chat=C).model_dump_json()
    s.store.db.execute("INSERT INTO jobs(ts,status,request,result) VALUES(1,'done',?,'walrus')", (req,))
    s.store.db.commit()
    assert talk.forget(s.store, C) == 1
    for table in ("answers", "cache", "jobs", "eval_cases"):
        left = json.dumps([list(map(str, r)) for r in s.store.db.execute(f"SELECT * FROM {table}")])
        assert "alrus" not in left, table
    assert not s.store.db.execute("SELECT 1 FROM recall WHERE recall MATCH 'walrus'").fetchone()
    assert s.store.db.execute("SELECT 1 FROM recall WHERE recall MATCH 'giraffe'").fetchone()
    assert s.store.cache_get("other") == "Yes."
    with pytest.raises(talk.TalkError):
        talk.forget(s.store, C)


def test_a_comparison_goes_with_its_conversation(conf):  # noqa: F811
    s = Session()
    said(s, "Plan walrus", "One", C)
    said(s, "Plan walrus", "Another model says walrus", "")
    said(s, "Something else", "kept", "")
    assert talk.forget(s.store, C) == 2
    assert [r[0] for r in s.store.db.execute("SELECT answer FROM answers")] == ["kept"]


def test_deleted_words_leave_the_file_itself(conf, tmp_path):  # noqa: F811
    s = Session()
    said(s, "My secret plan is walrusplan", "Yes.", C)
    talk.forget(s.store, C)
    s.close()
    data = b"".join(p.read_bytes() for p in (tmp_path / "data").glob("hearth.db*"))
    assert b"walrusplan" not in data


def test_forget_in_a_terminal_asks_first(conf, monkeypatch):  # noqa: F811
    s = Session()
    said(s, "Plan the picnic", "Done.", C)
    shown = []
    monkeypatch.setattr("airouter.cli_talk.confirm", lambda t: shown.append(t) or False)
    r = CliRunner().invoke(app, ["forget", "1"])
    assert r.exit_code == 1 and "Plan the picnic" in shown[0] and "1 question" in shown[0]
    assert s.store.db.execute("SELECT count(*) FROM answers").fetchone()[0] == 1
    monkeypatch.setattr("airouter.cli_talk.confirm", lambda t: True)
    assert "deleted" in CliRunner().invoke(app, ["forget", "1"]).output
    assert s.store.db.execute("SELECT count(*) FROM answers").fetchone()[0] == 0
