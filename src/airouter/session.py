"""One process worth of state, and the helpers every command shares."""

from __future__ import annotations

import re
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path

import typer

from . import context, instant, reader
from .config import data_dir, db_path, find_config_dir, load_allowlist, load_policy, load_providers, mark_reviewed
from .fileguard import read_text
from .longread import take_notes
from .policy.engine import days_left, hard_rule
from .providers.anthropic import AnthropicProvider
from .providers.base import Provider, ProviderError
from .providers.gemini import GeminiProvider
from .providers.ollama import OllamaProvider
from .providers.openai_compat import OpenAICompatProvider
from .rag import Index, rerank
from .router.router import decide, run
from .secrets import get_secret
from .store import backup, crypto, upkeep
from .store.db import Store, sha
from .types import Decision, Request, Tier

DB_KEY = "HEARTH_DB_KEY"
BILLING_WARN_DAYS = 7
app = typer.Typer(add_completion=False, help="Hearth: a private AI assistant that runs on this Mac.")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text: str) -> str:
    """Drop control characters so a model or file cannot drive the terminal."""
    return CONTROL.sub("", text)


BIDI = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def visible(text: str) -> str:
    """For approvals: show characters that hide or reorder text instead of letting them act."""
    show = lambda m: f"<U+{ord(m[0]):04X}>"
    return BIDI.sub(show, CONTROL.sub(show, text))


def fail(msg: str, code: int = 1) -> typer.Exit:
    typer.echo(f"error: {clean(msg)}", err=True)
    return typer.Exit(code)


def confirm(show: str) -> bool:
    typer.echo(clean(show))
    try:
        with open("/dev/tty") as tty:  # approval comes from a person, never from piped input
            typer.echo("Approve exactly this? Type yes: ", nl=False)
            return tty.readline().strip().lower() == "yes"
    except OSError:
        return False


def _inside(path: Path, root: Path) -> bool:
    real = (path if path.is_absolute() else root / path).resolve()
    return real.exists() and root.resolve() in (real, *real.parents)


class Session:
    """Everything one process needs to route requests."""

    def __init__(self) -> None:
        try:
            self.policy, self.providers_cfg = load_policy(), load_providers()
            self.allow, self.max_age = load_allowlist()
            self.ollama = OllamaProvider(**self.providers_cfg.get("ollama", {}))
        except (OSError, ValueError) as e:
            raise fail(f"config: {e}", 2) from e
        self.providers: dict[str, Provider] = {
            "ollama": self.ollama,
            "gemini": GeminiProvider(**self.providers_cfg.get("gemini", {})),
            "openai_compat": OpenAICompatProvider(),
            "anthropic": AnthropicProvider(),
        }
        self.cloud_first = self.policy.get("public_order") == "cloud_first"
        self.default = Tier(self.policy.get("default_tier", "private"))
        self.files = self.policy.get("files", {})
        self.embed_model = self.policy.get("search", {}).get("embed_model", "")
        self.save = bool(self.policy.get("history", {}).get("save", True))
        self.backup_dir = Path(self.policy.get("backup", {}).get("folder") or data_dir() / "backups").expanduser()
        path = db_path()
        key = None
        if crypto.is_encrypted(path) and not (key := get_secret(DB_KEY)):
            raise fail(f"the database is encrypted and its key {DB_KEY} is not in the Keychain", 2)
        try:
            self.store, self.db_key = Store(path, key), key
            upkeep.prune(self.store, self.policy.get("retention", {}))
        except (crypto.CryptoError, ValueError) as e:
            raise fail(str(e), 2) from e

    def close(self) -> None:
        self.store.db.close()

    def backup(self, force: bool = False) -> Path | None:
        return backup.daily(self.store, self.backup_dir, self.db_key, force)

    def read(self, path: Path, *roots: Path) -> str:
        """Read one text file from any of the allowed folders."""
        root = next((r for r in roots if _inside(path, r)), roots[0])
        text = read_text(path, root, self.files.get("blocked"), int(self.files.get("max_bytes", 1_000_000)))
        return f"# {path.name}\n{reader.whole(text)}"

    def stream(
        self,
        req: Request,
        use_cache: bool = True,
        source: str = "",
        enforce_floor: bool = True,
        found: context.Found | None = None,
    ) -> AsyncIterator[str]:
        return run(
            req,
            self.allow,
            self.providers,
            self.store,
            self.max_age,
            self.policy["max_fallbacks"],
            self.default,
            use_cache,
            self.cloud_first,
            source if self.save else "",
            enforce_floor,
            found,
        )

    def warm(self, tier: Tier, model: str = "") -> None:
        """Load the model that would answer, while a person still types. Never one that is not on this Mac."""
        if not self.policy.get("warm", True):
            return
        q = Request(prompt="hello", tier=tier, model=model or None)
        first = next(
            iter(decide(q, self.allow, self.max_age, self.store, self.default, self.cloud_first).candidates), ""
        )
        entry = next((m for m in self.allow if m.id == first and m.local), None)
        if entry:
            threading.Thread(target=self.ollama.load, args=(entry,), daemon=True).start()

    def remember(self, req: Request) -> context.Found | None:
        """What earlier conversations have on this question. Only names, the text is read later for each model."""
        on = bool(self.policy.get("memory", {}).get("enabled", True))
        tier = req.tier or self.default
        if not self.save or not context.wanted(req.model_copy(update={"tier": tier}), on):
            return None
        return context.gather(self.store, req, tier)

    def exact(self, req: Request) -> str | None:
        """What code alone can answer, unless a person asked for a model."""
        if req.context or req.model or req.task or req.think or req.long or not self.policy.get("instant", True):
            return None
        return instant.answer(req.prompt, datetime.now())

    def instant(self, req: Request, source: str) -> str | None:
        """An exact answer without a model. Never cached, since the time and the date are part of it."""
        began = time.perf_counter()
        if not (text := self.exact(req)):
            return None
        tier = req.tier or self.default
        ms = int((time.perf_counter() - began) * 1000)
        self.store.log(
            model=instant.ID, tier=tier.value, task="instant", prompt_hash=sha(req.prompt), latency_ms=ms, ok=1,
            tokens_in=0, tokens_out=0, cached=0, error=None,
        )  # fmt: skip
        if source and self.save:
            self.store.save_answer(source, instant.ID, req, Decision(tier=tier, task="instant", candidates=[]), text)
        return text

    async def answer(
        self, req: Request, use_cache: bool = True, source: str = "ask", say: Callable[[str], None] = lambda _: None
    ) -> AsyncIterator[str]:
        """Stream an answer to a person. Code answers what it can, and long context is read in pieces when asked to."""
        if text := self.instant(req, source):
            yield text
            return
        if req.long:
            req = await take_notes(req, self.collect, say)
            say("answering from the notes")
        found = self.remember(req)
        async for chunk in self.stream(req, use_cache, source, found=found):
            yield chunk

    async def routed(
        self, req: Request, use_cache: bool = True, say: Callable[[str], None] = lambda _: None
    ) -> AsyncIterator[str]:
        """Through the daemon when it is up, in this process when it is not."""
        from . import client

        if text := self.instant(req, "ask"):  # quicker here than through the daemon
            yield text
            return
        try:
            async for chunk in client.ask(req, use_cache, say):
                yield chunk
            return
        except client.Unavailable:
            pass
        async for chunk in self.answer(req, use_cache, say=say):
            yield chunk

    async def show(self, req: Request, use_cache: bool = True) -> str:
        out = []
        async for chunk in self.routed(req, use_cache, lambda m: typer.echo(m, err=True)):
            out.append(chunk)
            sys.stdout.write(clean(chunk))
            sys.stdout.flush()
        print()
        if req.chat and self.save:
            q = "SELECT receipt FROM answers WHERE chat=? ORDER BY id DESC LIMIT 1"
            row = self.store.db.execute(q, (req.chat,)).fetchone()
            if line := context.summary(context.explain(self.store, row and row[0])):
                typer.echo(f"{line}. See: ask why", err=True)
        return "".join(out)

    async def search_docs(self, folder: Path, question: str, reorder: bool = True) -> list[tuple[str, int, str]]:
        """Passages from an indexed folder. Embeddings and reranking also run on this Mac."""
        idx, model, vec = Index(self.store), "", None
        try:
            if model := await self.embedder():
                vec = await idx.query_vector(question, model, lambda t: self.ollama.embed(model, t))
        except ProviderError:  # words alone find most things
            model = ""
        reorder = reorder and bool(self.policy.get("search", {}).get("rerank"))
        hits = idx.search(folder, question, k=12 if reorder else 6, vector=vec, model=model)
        return (await rerank(question, hits, self.collect))[:6] if reorder and len(hits) > 1 else hits

    async def collect(self, req: Request, use_cache: bool = True) -> str:
        return "".join([c async for c in self.stream(req, use_cache)])

    async def embedder(self) -> str:
        """The embedding model to use, or an empty string when none is set or it is not pulled yet."""
        if not self.embed_model:
            return ""
        have = await self.ollama.installed()
        return self.embed_model if {self.embed_model, f"{self.embed_model}:latest"} & have else ""

    def billing(self) -> list[tuple[str, int | None]]:
        """Enabled cloud models, paid ones too, with the days left before they switch off."""
        return [(m.id, days_left(m, self.max_age)) for m in self.allow if m.enabled and not m.local]

    def billing_notice(self, within: int = BILLING_WARN_DAYS) -> str | None:
        due = [(i, d) for i, d in self.billing() if d is None or d <= within]
        if not due:
            return None
        text = ", ".join(f"{i} {'is off' if d is None or d < 0 else f'has {d} days left'}" for i, d in due)
        return f"Billing check due: {text}. Run: ask billing confirm"

    async def review(self) -> tuple[list[str], list[str]]:
        """Renew local entries that Ollama confirms are installed. Cloud entries are never touched."""
        have = await self.ollama.installed()
        local = [m for m in self.allow if m.local and m.enabled]
        good = [m.id for m in local if m.name in have and not hard_rule(m, Tier.private)]
        if good:
            mark_reviewed(find_config_dir() / "allowlist.toml", set(good))
            self.store.audit("reviewed " + " ".join(good))
            self.allow, self.max_age = load_allowlist()
        return good, [m.id for m in local if m.id not in good]


def tier_of(private: bool, internal: bool, public: bool) -> Tier | None:
    picked = [t for t, on in ((Tier.private, private), (Tier.internal, internal), (Tier.public, public)) if on]
    if len(picked) > 1:
        raise fail("choose one of --private, --internal and --public", 2)
    return picked[0] if picked else None
