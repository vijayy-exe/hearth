"""Exact answers without a model, and less to read for the models on this Mac."""

import asyncio
import subprocess
import sys
from datetime import datetime

import pytest
from test_web import Site, conf, ollama, site  # noqa: F401
from typer.testing import CliRunner

from airouter import checks, cli, instant, start, talk
from airouter.providers import ollama as local
from airouter.providers.base import user_text
from airouter.session import Session
from airouter.types import ModelEntry, Request, Tier

NOW = datetime(2026, 12, 30, 9, 5)  # a Wednesday


def ask(q):
    return instant.answer(q, NOW)


@pytest.mark.parametrize(
    "q, a",
    [
        ("What is 17 * 6?", "102"),
        ("17x6", "102"),
        ("calculate 1,200 + 3,450.50", "4,650.5"),
        ("0.1 + 0.2", "0.3"),
        ("(3 + 4) * 2^3", "56"),
        ("what is 18% of 2,400", "432"),
        ("2400 + 18%", "2,832"),
        ("2400 - 10%", "2,160"),
        ("20% off 500", "400"),
        ("7/8 + 1/8", "1"),
        ("4 x (2 + 1)", "12"),
        ("12 divided by 5", "2.4"),
        ("10 / 4 =", "2.5"),
        ("square root of 144", "12"),
        ("-5 + 3", "-2"),
        ("1,00,000 + 1", "100,001"),
        ("2 ** 100", "1,267,650,600,228,229,401,496,703,205,376"),
    ],
)
def test_sums_are_exact(q, a):
    assert ask(q).endswith(f"= {a}")


def test_a_rounded_sum_says_so():
    assert ask("10 / 3").endswith("≈ 3.333333333")
    assert "≈ 1.414213562" in ask("sqrt(2)")
    assert "zero" in ask("5 / 0 + 1")


@pytest.mark.parametrize(
    "q, a",
    [
        ("5 miles in km", "8.04672 km"),
        ("convert 72 f to c", "≈ 22.22222222 °C"),
        ("100 celsius to fahrenheit", "212 °F"),
        ("how many feet in 2 metres", "≈ 6.56167979 ft"),
        ("5 ft 8 in in cm", "172.72 cm"),
        ("10 in in cm", "25.4 cm"),
        ("2.5 crore in million", "25 million"),
        ("90 minutes in hours", "1.5 hours"),
        ("how many minutes in a day", "1,440 minutes"),
    ],
)
def test_units(q, a):
    assert ask(q).endswith(a)


@pytest.mark.parametrize(
    "q, a",
    [
        ("What day is it?", "Wednesday, 30 December 2026"),
        ("what's the date today", "Wednesday, 30 December 2026"),
        ("what is today's date?", "Wednesday, 30 December 2026"),
        ("what time is it", "09:05"),
        ("what day is 15 August 2027?", "15 August 2027 is a Sunday"),
        ("what day of the week was 2000-01-01", "1 January 2000 was a Saturday"),
        ("how many days until 14 January", "15 days until Thursday, 14 January 2027"),
        ("days until christmas", "360 days until Saturday, 25 December 2027"),
        ("days since 1 December 2026", "29 days since Tuesday, 1 December 2026"),
        ("how many days between 1 March 2027 and 1 April 2027", "31 days"),
        ("what date is 45 days from now", "Saturday, 13 February 2027"),
        ("what was the date 2 weeks ago", "Wednesday, 16 December 2026"),
        ("days from 1 december to 5 january", "35 days"),
        ("how many days between christmas and new year", "7 days"),
        ("days until tomorrow", "1 day until Thursday, 31 December 2026"),
    ],
)
def test_dates(q, a):
    assert a in ask(q)


def test_time_zones(monkeypatch):
    monkeypatch.setattr(instant, "here", lambda: instant.ZoneInfo("Asia/Kolkata"))
    assert ask("what time is it in New York?") == "22:35 on Tuesday, 29 December in New York"
    assert ask("time in tokyo") == "12:35 on Wednesday, 30 December in Tokyo"
    assert ask("3pm in London to New York").startswith("10:00 on Wednesday")
    assert ask("3:30 pm new york in bangalore").startswith("02:00 on Thursday, 31 December")


@pytest.mark.parametrize(
    "q",
    [
        "what is 24/7",
        "what is 9/11?",
        "2026-12-30",
        "1/2",
        "555-1234",
        "what is love",
        "42",
        "today",
        "",
        "what is 5 pounds in dollars",
        "how many days until I finish",
        "what day is 3/4/2027",  # it can mean two days
        "time in the usa",  # it has several
        "time in prison",
        "what is 7 % 3",
        "what day is 31 February 2027",
        "17 * 6 and explain how to multiply",
        "9 ** 9 ** 9",
        "2 ** -100000",
        "(" * 60 + "1" + ")" * 60 + " + 1",
        "007 + 1",
        "how many days are in a plan",
        "5 miles in kg",
        "١٧ * ٦",
        "what is __import__('os').system('ls') + 1",
        "9" * 200 + " + 1",
        "what day is 2027-13-45",
        "99999999999 days from now",
        "convert 5 cups to ml",
        "2x + 3",  # algebra
        "-2 ^ 2",  # people read it two ways
        "2x+3",
        "solve 2x - 4",
        "3x(2+1)",
        "+91-9876543210",  # a phone number
        "+1 555 1234",
        "10 - 12 - 2026",  # dates
        "2026 / 12 / 30",
        "1920x1080",  # a screen
        "1.2.3 + 1",
        "days until 1 december 2020",
    ],
)
def test_anything_unsure_goes_to_a_model(q):
    assert ask(q) is None


def test_no_text_can_make_it_fail_or_wait():
    import random
    import time

    rnd, bits = (
        random.Random(3),
        [
            "17",
            "%",
            " of ",
            "days until ",
            "x",
            "(",
            ")",
            "**",
            "9" * 30,
            " in ",
            "km",
            ".",
            ",",
            "-",
            "\0",
            "½",
            "time in ",
        ],
    )
    began = time.perf_counter()
    for _ in range(4000):
        ask("".join(rnd.choice(bits) for _ in range(rnd.randint(1, 12))))
    assert (time.perf_counter() - began) / 4000 < 0.002


def collect(s, req, **kw):
    async def go():
        return "".join([c async for c in s.answer(req, **kw)])

    return asyncio.run(go())


def test_no_model_is_called_and_history_keeps_it(conf, ollama):  # noqa: F811
    s = Session()
    assert collect(s, Request(prompt="what is 17 * 6?", tier=Tier.private)).endswith("= 102")
    assert not ollama
    a = talk.get(s.store)
    assert a["model"] == instant.ID and a["task"] == "instant"
    assert s.store.db.execute("SELECT count(*) FROM audit WHERE event LIKE 'external%'").fetchone()[0] == 0
    assert s.store.db.execute("SELECT count(*) FROM cache").fetchone()[0] == 0  # the time would go stale


@pytest.mark.parametrize(
    "more", [{"context": "a file"}, {"model": "ollama/qwen3.5:4b"}, {"think": True}, {"task": "code"}]
)
def test_a_person_who_wants_a_model_gets_one(conf, ollama, more):  # noqa: F811
    collect(Session(), Request(prompt="17 * 6", tier=Tier.private, **more))
    assert len(ollama) == 1


def test_it_can_be_turned_off(conf, ollama):  # noqa: F811
    p = conf / "policy.toml"
    p.write_text(p.read_text().replace("instant = true", "instant = false"))
    collect(Session(), Request(prompt="17 * 6", tier=Tier.private))
    assert len(ollama) == 1


async def test_the_dashboard_shows_it(site, ollama):  # noqa: F811
    got = await site.send(prompt="what is 18% of 2400")
    assert "432" in got[-1][1]["html"] and not ollama
    why = (await site.get(f"/why/{got[-1][1]['id']}")).text
    assert "No model was needed" in why
    await site.send(prompt="and now tell me a story")
    assert len(ollama[-1].history) == 2  # it is part of the conversation


def test_the_terminal_says_why_and_calls_nothing(conf, ollama):  # noqa: F811
    r = CliRunner().invoke(cli.app, ["ask", "17 * 6", "--why"], input="")
    assert "no model needed" in r.output and not ollama
    assert Session().store.db.execute("SELECT count(*) FROM answers").fetchone()[0] == 0


# The way in


@pytest.fixture
def way_in(conf, monkeypatch):  # noqa: F811
    """Runs `ask ...` and tells whether the rest of Hearth was needed."""
    loaded = []
    monkeypatch.setattr(cli, "main", lambda: loaded.append(1))
    monkeypatch.setattr(start, "later", lambda work: work())

    def go(*args, tty=True):
        loaded.clear()
        monkeypatch.setattr("sys.argv", ["ask", *args])
        monkeypatch.setattr("sys.stdin", type("In", (), {"isatty": lambda self: tty})())
        start.main()
        return bool(loaded)

    return go


def test_a_sum_is_answered_before_hearth_is_loaded(way_in, capsys):
    assert not way_in("17 * 6")
    assert capsys.readouterr().out == "17 × 6 = 102\n"
    assert not way_in("ask", "what is 18% of 2400")
    assert talk.get(Session().store)["model"] == instant.ID  # and history has it


@pytest.mark.parametrize(
    "args",
    [
        ["today"],
        ["review"],
        [],
        ["--help"],
        ["17 * 6", "--public"],
        ["17", "*", "6"],
        ["why does it rain"],
        ["note", "1 + 1"],
    ],
)
def test_commands_and_other_questions_go_the_usual_way(way_in, args, capsys):
    assert way_in(*args)
    assert capsys.readouterr().out == ""


def test_piped_text_goes_the_usual_way(way_in):
    assert way_in("17 * 6", tty=False)  # the text could matter to the question


def test_the_way_in_respects_the_setting(way_in, conf):  # noqa: F811
    p = conf / "policy.toml"
    p.write_text(p.read_text().replace("instant = true", "instant = false"))
    assert way_in("17 * 6")
    p.write_text("this is [not toml")
    assert way_in("17 * 6")  # the usual way explains what is wrong


def test_the_quick_way_stays_light():
    code = "import sys, airouter.start as s; s.quick('17 * 6'); print(sorted({'pydantic','httpx','typer','sqlite3','asyncio'} & set(sys.modules)))"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "[]"


# Less to read


def turn(q, a, context=""):
    return [{"role": "user", "content": user_text(q, context)}, {"role": "assistant", "content": a}]


def test_a_short_conversation_is_sent_whole():
    h = turn("one", "two") * 3
    assert talk.recent(h, "next") == h


def test_a_long_one_keeps_the_newest_and_what_the_question_is_about():
    h = turn("Where should Priya stay in Lisbon?", "Alfama, near the castle. " * 20)
    for n in range(12):
        h += turn(f"Filler number {n}", "word " * 140)
    h += turn("Newest question", "Newest answer")
    got = talk.recent(h, "What did you say about Lisbon?")
    text = " ".join(x["content"] for x in got)
    assert len(text) < talk.LOCAL_CHARS + 200 < sum(len(x["content"]) for x in h)
    assert "Alfama" in text and got[-1]["content"] == "Newest answer"
    assert [x["role"] for x in got] == ["user", "assistant"] * (len(got) // 2)
    asked = [x["content"] for x in got[::2]]
    assert asked == [x["content"] for x in h[::2] if x["content"] in asked]  # still in order


def test_an_attached_document_stays_readable():
    h = turn("Summarize", "It is a lease.", "The rent is 900. " * 400)
    for n in range(12):
        h += turn(f"Filler {n}", "word " * 140)
    assert "rent is 900" in " ".join(x["content"] for x in talk.recent(h, "And the second point?"))


def test_the_newest_answer_is_never_cut():
    h = turn("Old", "x" * 3000) + turn("Write it", "y" * 9000)
    assert talk.recent(h, "Shorter please") == h[2:]


async def test_only_local_models_read_less_and_history_keeps_all(server):
    h = [x for n in range(12) for x in turn(f"Question {n}", "word " * 200)]
    req = Request(prompt="next", history=h)
    p = local.OllamaProvider()
    seen = {}

    class Fake:
        def stream(self, method, url, json):
            seen.update(json)
            raise local.httpx.ConnectError("stop here")

    p.client = Fake()
    m = ModelEntry(id="ollama/x", provider="ollama", tiers=["private"], max_context=16384)
    with pytest.raises(local.ProviderError):
        [c async for c in p.stream(m, req)]
    assert sum(len(x["content"]) for x in seen["messages"]) < talk.LOCAL_CHARS + 500
    assert len(req.history) == 24


# Memory


@pytest.mark.parametrize("used, words", [(5.4e9, "short of memory"), (0.3e9, "enough")])
def test_health_says_when_memory_is_short(conf, ollama, monkeypatch, used, words):  # noqa: F811
    monkeypatch.setattr(checks, "memory", lambda: (used, 8.6e9))
    found = {c.name: c for c in asyncio.run(checks.run_all(Session(), daemon=False))}
    assert words in found["memory"].detail and found["memory"].state != "fix"


def test_an_unreadable_memory_figure_is_left_out(conf, ollama, monkeypatch):  # noqa: F811
    monkeypatch.setattr(checks, "memory", lambda: None)
    assert "memory" not in {c.name for c in asyncio.run(checks.run_all(Session(), daemon=False))}


def test_random_sums_match_python():
    import random
    from fractions import Fraction

    rnd = random.Random(11)

    def make(depth):
        if depth == 0 or rnd.random() < 0.3:
            n = rnd.choice([rnd.randint(1, 999), round(rnd.uniform(0.1, 99), 2)])
            return str(n), Fraction(str(n))
        (a, x), (b, y), op = make(depth - 1), make(depth - 1), rnd.choice("+-*/")
        if op == "/" and y == 0:
            op = "+"
        return f"({a} {op} {b})", {"+": x + y, "-": x - y, "*": x * y, "/": x / y if y else x}[op]

    done = 0
    while done < 400:
        q, want = make(3)
        q = q[1:-1] if q.startswith("(") else q
        if len(q) > instant.LONGEST or not any(f" {o} " in q for o in "+-*/"):
            continue
        got = ask(q)
        assert got and got.split("= " if "=" in got else "≈ ")[1] == instant.show(want)[0], q
        done += 1
