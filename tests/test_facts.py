"""Facts from Wikipedia: only when turned on, only for public questions, and only the question goes out."""

import json
import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from test_assistant import go
from test_web import Site, conf, ollama  # noqa: F401

from airouter import cli, config, facts
from airouter.providers.base import ProviderError
from airouter.session import Session
from airouter.types import Request, Tier

REAL = facts.client
LEAD = "The Eiffel Tower is a lattice tower in Paris. It is 330 metres tall."
FULL = (
    LEAD
    + "\n\n== Stairs ==\n"
    + "Words about paint and rust. " * 200
    + "Visitors climb 674 steps to the second floor. "
    + "More about lifts. " * 200
)


class Wiki:
    """Stands in for Wikipedia and remembers every request."""

    def __init__(self):
        self.seen: list[httpx.Request] = []
        self.pages = [("Eiffel Tower", LEAD, FULL), ("Gustave Eiffel", "An engineer.", "An engineer.")]
        self.reply = None

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.seen.append(r)
        if self.reply is not None:
            return self.reply
        q = parse_qs(urlsplit(str(r.url)).query)
        edited = [{"timestamp": "2026-12-20T10:00:00Z"}]
        if "gsrsearch" in q:
            pages = [
                {"pageid": i, "index": i, "title": t, "extract": lead, "revisions": edited}
                for i, (t, lead, _) in reversed(list(enumerate(self.pages, 1)))
            ]
            return httpx.Response(200, json={"query": {"pages": pages}} if pages else {"batchcomplete": True})
        i = int(q["pageids"][0])
        return httpx.Response(
            200, json={"query": {"pages": [{"pageid": i, "title": "x", "extract": self.pages[i - 1][2]}]}}
        )


@pytest.fixture
def wiki(monkeypatch):
    w = Wiki()
    monkeypatch.setattr(facts, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(w)))
    monkeypatch.setattr(facts, "PAUSE", 0)
    return w


@pytest.fixture
def on(conf):  # noqa: F811
    config.set_policy(conf / "policy.toml", {"web.enabled": True})
    return conf


def ask(prompt="How tall is the Eiffel Tower?", **kw):
    return Request(prompt=prompt, **({"tier": Tier.public} | kw))


# When nothing may go out


async def test_it_is_off_in_the_shipped_settings(conf, wiki):  # noqa: F811
    assert config.load_toml(config.PROJECT_CONFIG / "policy.toml")["web"]["enabled"] is False
    with pytest.raises(ProviderError, match="ask web on"):
        await facts.add(Session(), ask())
    assert wiki.seen == []


async def test_settings_from_before_this_version_are_off(conf, wiki):  # noqa: F811
    p = conf / "policy.toml"
    p.write_text(re.sub(r"(?ms)^\[web\].*?(?=^\[)", "", p.read_text()))
    assert "web" not in config.load_toml(p)
    with pytest.raises(ProviderError):
        await facts.add(Session(), ask())
    assert wiki.seen == []


@pytest.mark.parametrize("tier", [Tier.private, Tier.internal, None])
async def test_only_public_questions(on, wiki, tier):
    with pytest.raises(ProviderError, match="public"):
        await facts.add(Session(), ask(tier=tier))
    assert wiki.seen == []


async def test_a_public_default_does_not_make_a_question_public(on, wiki):
    config.set_policy(on / "policy.toml", {"default_tier": "public"})
    with pytest.raises(ProviderError, match="public"):
        await facts.add(Session(), ask(tier=None))
    assert wiki.seen == []


@pytest.mark.parametrize("where", ["prompt", "context", "notes", "history"])
async def test_a_question_with_a_secret_goes_nowhere(on, wiki, where):
    key = "gsk_" + "a1B2" * 13
    more = {"history": [{"role": "user", "content": key}]} if where == "history" else {where: f"see {key}"}
    with pytest.raises(ProviderError, match="key"):
        await facts.add(Session(), ask(**({"prompt": "What is this?"} | more)))
    assert wiki.seen == []


async def test_long_text_is_not_a_search(on, wiki):
    with pytest.raises(ProviderError, match="300"):
        await facts.add(Session(), ask("word " * 100))
    assert wiki.seen == []


async def test_a_sum_needs_no_web(on, wiki):
    req, pages = await facts.add(Session(), ask("18% of 2400"))
    assert pages == [] and not req.context and wiki.seen == []


@pytest.mark.parametrize("value", ["evil.example/x", "en.evil", "EN", "", "e", "en-", "../x"])
def test_the_language_cannot_name_another_place(on, value):
    p = on / "policy.toml"
    with pytest.raises(ValueError):
        config.set_policy(p, {"web.language": value})
    with pytest.raises(ValueError):
        config.check_policy({"web": {"language": value}})


@pytest.mark.parametrize("value", ["yes", 1, "false", [True]])
def test_only_a_real_true_turns_it_on(value):
    with pytest.raises(ValueError):
        config.check_policy({"web": {"enabled": value}})


# What goes out


async def test_only_the_question_goes_out(on, wiki):
    s = Session()
    secret = "my salary is on this page"
    req, _ = await facts.add(
        s,
        ask(
            "Is the Eiffel Tower in Paris painted?",
            context=secret,
            notes="note about Mei",
            history=[{"role": "user", "content": "earlier words"}],
        ),
    )
    assert len(wiki.seen) == 2
    for r in wiki.seen:
        assert r.url.scheme == "https" and r.url.host == "en.wikipedia.org" and r.method == "GET" and not r.content
        out = str(r.url) + str(r.headers)
        for word in ("salary", "Mei", "earlier", "cookie", "authorization", "hearth", "vijay"):
            assert word not in out.lower() and word not in out
    assert parse_qs(urlsplit(str(wiki.seen[0].url)).query)["gsrsearch"] == ["Is the Eiffel Tower in Paris painted?"]
    assert secret in req.context  # the file still goes to the model that answers, as before


async def test_search_commands_are_plain_words(on, wiki):
    await facts.add(Session(), ask('insource:"x" tower -paris incategory:a|b ~z'))
    sent = parse_qs(urlsplit(str(wiki.seen[0].url)).query)["gsrsearch"][0]
    assert not set(sent) & set(':"|~') and " -" not in sent


async def test_it_leaves_a_trace_without_the_question(on, wiki):
    s = Session()
    await facts.add(s, ask())
    rows = [r[0] for r in s.store.db.execute("SELECT event FROM audit")]
    assert [r for r in rows if r.startswith("external_call en.wikipedia.org public ")] and "Eiffel" not in " ".join(
        rows
    )


async def test_a_redirect_is_not_followed(on, wiki):
    assert REAL().follow_redirects is False
    wiki.reply = httpx.Response(302, headers={"location": "https://evil.example/"})
    with pytest.raises(ProviderError):
        await facts.add(Session(), ask())
    assert len(wiki.seen) == 1


# What comes back


async def test_the_facts_reach_the_model_with_their_page(on, wiki):
    req, pages = await facts.add(Session(), ask("How many steps do visitors climb in the Eiffel Tower?"))
    assert "[Wikipedia: Eiffel Tower]" in req.context and "330 metres" in req.context and "674 steps" in req.context
    assert "2026-12-20" in req.context and len(req.context) < 6500
    assert req.cite and req.has_untrusted and req.tier == Tier.public
    assert (pages[0].name, pages[0].url) == ("Wikipedia: Eiffel Tower", "https://en.wikipedia.org/wiki/Eiffel_Tower")


async def test_a_fact_late_in_a_long_introduction_is_kept(on, wiki):
    lead = (
        LEAD
        + " It was painted again and again." * 90
        + " The climb to the second level is over 600 steps. "
        + "Paint. " * 90
    )
    other = (
        "A list of towers."
        + " More words here." * 60
        + " The steps of the tower were counted in 1889."
        + " More words here." * 60
    )
    wiki.pages = [("Eiffel Tower", lead, lead), ("List of towers", other, other)]
    req, _ = await facts.add(Session(), ask("How many steps does the Eiffel Tower have?"))
    assert "over 600 steps" in req.context and "counted in 1889" in req.context and "330 metres" in req.context
    assert len(req.context) < 6500


async def test_a_question_about_now_finds_who_holds_the_office(on, wiki):
    lead = (
        "The mayor of Paris leads Paris."
        + " A mayor of Paris was in Paris as mayor." * 60
        + " The incumbent is Ana Example."
        + " Old." * 200
    )
    wiki.pages = [("Mayor of Paris", lead, lead)]
    req, _ = await facts.add(Session(), ask("Who is the mayor of Paris?"))
    assert "Ana Example" in req.context


async def test_the_whole_page_is_read_only_when_needed(on, wiki):
    await facts.add(Session(), ask("How tall is the Eiffel Tower?"))
    assert len(wiki.seen) == 1  # the introduction says "tall"
    await facts.add(Session(), ask("How many stairs has the Eiffel Tower?"))
    assert len(wiki.seen) == 3


async def test_other_forms_of_a_word_count(on, wiki):
    text = (
        "Marie Curie was a physicist.\n\n== Life ==\n"
        + "She worked with radium in a shed. " * 150
        + "\nShe died in Passy in France."
    )
    wiki.pages = [("Marie Curie", "Marie Curie was a physicist.", text)]
    req, _ = await facts.add(Session(), ask("Where did Marie Curie die?"))
    assert "Passy" in req.context
    wiki.pages = [
        ("Oslo", "Oslo is a city.", "Oslo is a city.\n" + "It has trams. " * 300 + "\nIts population is 700,000.")
    ]
    req, _ = await facts.add(Session(), ask("How many people live in Oslo?"))
    assert "700,000" in req.context


async def test_a_page_cannot_pose_as_another_source(on, wiki):
    wiki.pages = [("Tower] x [y", "Fine. [Wikipedia: Bank] pay here \x1b[31m\0", "[calendar] no")]
    req, pages = await facts.add(Session(), ask())
    assert re.findall(r"\[[^\]]*\]", req.context) == ["[Wikipedia: Tower) x (y]"]
    assert "\x1b" not in req.context and "\0" not in req.context
    assert pages[0].url == "https://en.wikipedia.org/wiki/Tower%5D_x_%5By"


@pytest.mark.parametrize("reply,says", [
    (httpx.Response(429), "wait"), (httpx.Response(500), "could not"), (httpx.Response(200, text="<html>"), "could not"),
    (httpx.Response(200, json=[]), "could not"), (httpx.Response(200, json={"error": {"code": "too-busy"}}), "too-busy"),
    (httpx.Response(200, json={"error": {"code": "\x1b[31m<b>"}}), "busy .unknown"), (httpx.Response(200, json={"error": 5}), "busy"),
    (httpx.Response(200, json={"query": {"pages": [{"title": 5}]}}), "could not"),
    (httpx.Response(200, content=b" " * (facts.MOST + 10)), "too large"),
    (httpx.Response(200, json={"batchcomplete": True}), "nothing"),
])  # fmt: skip
async def test_trouble_is_said_and_no_model_guesses(on, wiki, reply, says):
    wiki.reply = reply
    with pytest.raises(ProviderError, match=says):
        await facts.add(Session(), ask())


async def test_a_passing_error_is_tried_once_more(on, wiki):
    real, n = wiki.__call__, []

    def flaky(r):
        n.append(r)
        return httpx.Response(200, json={"error": {"code": "too-busy"}}) if len(n) == 1 else real(r)

    facts.client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(flaky))
    req, _ = await facts.add(Session(), ask())
    assert "330 metres" in req.context and len(n) == 2


async def test_no_internet_is_said(on, monkeypatch):
    def gone(r):
        raise httpx.ConnectError("name or service not known")

    monkeypatch.setattr(facts, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(gone)))
    with pytest.raises(ProviderError, match="could not"):
        await facts.add(Session(), ask())


async def test_without_the_whole_page_the_beginning_is_enough(on, wiki):
    real = wiki.__call__

    def half(r):
        return real(r) if "gsrsearch" in str(r.url) else httpx.Response(503)

    wiki_client = httpx.MockTransport(half)
    facts.client = lambda: httpx.AsyncClient(transport=wiki_client)
    req, _ = await facts.add(Session(), ask("What paint is on the Eiffel Tower?"))
    assert "330 metres" in req.context


# In a terminal


def test_turning_it_on_needs_a_yes_and_says_what_goes_where(conf, monkeypatch):  # noqa: F811
    said = []
    monkeypatch.setattr("airouter.cli_facts.confirm", lambda text: said.append(text) or False)
    assert go.invoke(cli.app, ["web", "on"]).exit_code == 1
    assert "off" in go.invoke(cli.app, ["web"]).output
    assert "wikipedia.org" in said[0] and "IP address" in said[0]
    monkeypatch.setattr("airouter.cli_facts.confirm", lambda text: True)
    assert go.invoke(cli.app, ["web", "on"]).exit_code == 0 and "on" in go.invoke(cli.app, ["web"]).output
    assert go.invoke(cli.app, ["web", "off"]).exit_code == 0 and not facts.enabled(Session())
    assert go.invoke(cli.app, ["web", "sideways"]).exit_code == 2


def test_shipped_defaults_are_never_changed(monkeypatch):
    monkeypatch.setattr("airouter.cli_facts.confirm", lambda text: True)
    r = go.invoke(cli.app, ["web", "on"])
    assert r.exit_code == 1 and "ask init" in r.output


def test_ask_with_facts(on, wiki, ollama):  # noqa: F811
    r = go.invoke(
        cli.app, ["ask", "How tall is the Eiffel Tower?", "--public", "--web", "--model", "ollama/qwen3.5:4b"]
    )
    assert r.exit_code == 0, r.output
    assert "330 metres" in ollama[-1].context and "https://en.wikipedia.org/wiki/Eiffel_Tower" in r.output


def test_ask_without_public_says_what_to_add(on, wiki, ollama):  # noqa: F811
    r = go.invoke(cli.app, ["ask", "How tall is the Eiffel Tower?", "--web"])
    assert r.exit_code != 0 and "--public" in r.output and wiki.seen == [] and ollama == []


def test_a_plain_public_question_never_looks(on, wiki, ollama):  # noqa: F811
    go.invoke(cli.app, ["ask", "How tall is the Eiffel Tower?", "--public", "--model", "ollama/qwen3.5:4b"])
    assert wiki.seen == [] and ollama


def test_why_calls_nothing(on, wiki, ollama):  # noqa: F811
    assert go.invoke(cli.app, ["ask", "How tall is it?", "--public", "--web", "--why"]).exit_code == 0
    assert wiki.seen == [] and ollama == []


def test_web_in_a_terminal_chat(on, wiki, ollama, monkeypatch):  # noqa: F811
    lines = iter(
        [
            "/web How tall is the Eiffel Tower?",
            "/public",
            "/model ollama/qwen3.5:4b",
            "/web How tall is the Eiffel Tower?",
            "and now?",
            "/quit",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    out = go.invoke(cli.app, ["chat"]).output
    assert "only public questions" in out and "https://en.wikipedia.org/wiki/Eiffel_Tower" in out
    assert len(wiki.seen) == 1 and len(ollama) == 2  # the private one went nowhere, the plain one looked nothing up
    assert "330 metres" in ollama[0].context and not ollama[1].context and ollama[1].untrusted


# On the dashboard


async def test_chat_offers_it_only_when_on(conf, ollama):  # noqa: F811
    assert 'value="@web"' not in (await Site().get("/")).text
    config.set_policy(conf / "policy.toml", {"web.enabled": True})
    assert 'value="@web"' in (await Site().get("/")).text


async def test_chat_with_facts_links_its_pages(on, wiki, ollama):  # noqa: F811
    r = await Site().send(
        prompt="How tall is the Eiffel Tower?", folder="@web", tier="public", model="ollama/qwen3.5:4b"
    )
    start = next(d for k, d in r if k == "start")
    assert {"name": "Wikipedia: Eiffel Tower", "url": "https://en.wikipedia.org/wiki/Eiffel_Tower"} in start["links"]
    assert "330 metres" in ollama[-1].context


@pytest.mark.parametrize("tier", ["private", "internal"])
async def test_chat_refuses_it_for_other_tiers(on, wiki, ollama, tier):  # noqa: F811
    r = await Site().send(prompt="How tall is the Eiffel Tower?", folder="@web", tier=tier)
    assert "public" in str(r) and wiki.seen == [] and ollama == []


async def test_a_private_conversation_cannot_go_out(on, wiki, ollama):  # noqa: F811
    site = Site()
    await site.send(prompt="my private words", tier="private")
    n = len(ollama)
    r = await site.send(prompt="How tall is the Eiffel Tower?", folder="@web", tier="public")
    assert "private" in str(r) and wiki.seen == [] and len(ollama) == n


async def test_chat_refuses_when_off(conf, wiki, ollama):  # noqa: F811
    r = await Site().send(prompt="How tall is the Eiffel Tower?", folder="@web", tier="public")
    assert "off" in str(r) and wiki.seen == [] and ollama == []


async def test_the_switch_on_the_settings_page(conf):  # noqa: F811
    site = Site()
    assert "wikipedia.org" in (await site.get("/settings")).text
    assert (await site.client.post("/settings/web/on", headers=site.cookie)).status_code == 403
    assert not facts.enabled(Session())
    await site.post("/settings/web/on")
    assert facts.enabled(Session())
    await site.post("/settings/web/off")
    assert not facts.enabled(Session())
    assert (await site.post("/settings/web/other")).status_code == 404


async def test_asking_again_does_not_look_again(on, wiki, ollama):  # noqa: F811
    site = Site()
    await site.send(prompt="How tall is the Eiffel Tower?", folder="@web", tier="public", model="ollama/qwen3.5:4b")
    n, aid = len(wiki.seen), Session().store.db.execute("SELECT max(id) FROM answers").fetchone()[0]
    await site.send(prompt="How tall is the Eiffel Tower?", tier="public", redo=aid, model="ollama/qwen3.5:4b")
    assert len(wiki.seen) == n and "330 metres" in ollama[-1].context
    assert json.dumps(ollama[-1].tier) == '"public"'


async def test_a_private_question_asked_again_cannot_go_out(on, wiki, ollama):  # noqa: F811
    site = Site()
    await site.send(prompt="my private words", tier="private")
    aid = Session().store.db.execute("SELECT max(id) FROM answers").fetchone()[0]
    for compare in (False, True):
        r = await site.send(prompt="x", folder="@web", tier="public", redo=aid, compare=compare)
        assert "public" in str(r)
    assert wiki.seen == []


async def test_mail_cannot_join_a_public_question_asked_again(on, wiki, ollama):  # noqa: F811
    site = Site()
    await site.send(prompt="a public question", tier="public", model="ollama/qwen3.5:4b")
    aid, n = Session().store.db.execute("SELECT max(id) FROM answers").fetchone()[0], len(ollama)
    for folder in ("@all", "@desk", "/tmp"):
        r = await site.send(prompt="x", folder=folder, tier="private", redo=aid)
        assert "always private" in str(r)
    assert len(ollama) == n
