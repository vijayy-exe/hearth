from __future__ import annotations

import re
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class Tier(str, Enum):
    private = "private"
    internal = "internal"
    public = "public"


EXPOSURE = {Tier.private: 0, Tier.internal: 1, Tier.public: 2}  # how far a text may travel


class Request(BaseModel):
    prompt: str
    context: str = ""
    history: list[dict[str, str]] = Field(default_factory=list)  # earlier turns: role, content
    tier: Tier | None = None  # explicit flag wins
    task: str | None = None  # chat, code, long, reasoning
    model: str | None = None  # explicit override (still policy checked)
    think: bool = False
    long: bool = False  # read the context in pieces on this Mac first
    notes: str = ""  # saved by the user, so trusted, unlike context
    prefer: list[str] = Field(default_factory=list)  # model ids a project prefers
    chat: str = ""  # groups the turns of one conversation
    cite: bool = False  # answer only from the context, and name the passages
    check: str = ""  # an answer from another model. Judge it instead of answering
    untrusted: bool = False  # set when earlier turns carried file or pipe text
    project: str = ""
    used: list[str] = Field(
        default_factory=list
    )  # names of the files and pages behind the context, like file:lease.pdf
    memory: bool | None = None  # look in earlier chats. None means: as in the settings, and only if private
    without: list[str] = Field(default_factory=list)  # earlier things that a person took out, like answer:12
    card: str = Field(
        default="", exclude=True
    )  # text from earlier chats. Made for one model, and never saved or passed on

    @property
    def has_untrusted(self) -> bool:
        return self.untrusted or bool(self.context or self.check)

    def chars(self) -> int:
        said = len(self.prompt) + len(self.context) + len(self.notes) + len(self.check) + len(self.card)
        return said + sum(len(h["content"]) for h in self.history)


OPENAI = "https://api.openai.com/v1"
XAI = "https://api.grok.com/v1"
GOOGLE = "https://generativelanguage.googleapis.com/v1beta"
GOOGLE_KEY = "GEMINI_PAID_API_KEY"  # apart from the free key, so a free entry can never charge


class ModelEntry(BaseModel):
    id: str
    provider: str
    tiers: list[Tier]
    capabilities: list[str] = Field(default_factory=list)
    enabled: bool = False
    reviewed: str = ""
    base_url: str = ""
    key_name: str = ""
    quality: float = 0  # relative rank, higher is preferred
    daily_limit: int = 0  # requests per day, 0 means unknown
    max_context: int = 0  # tokens, 0 means unknown
    handles_untrusted: bool = False  # passed the injection evals, may answer questions about file text
    no_train_url: str = ""  # vendor page that promises no training on this traffic
    no_train_checked: str = ""  # date a person read it
    billing_confirmed: str = ""  # date the account holder confirmed billing is off
    billing_url: str = ""
    aliases: list[str] = Field(default_factory=list)  # short names for --model
    paid: bool = False  # charges the account holder for each answer
    price_in: float = 0  # US dollars for a million tokens, the highest rate that can apply
    price_out: float = 0
    price_url: str = ""
    max_output: int = 0  # tokens, thinking included
    effort: Literal["", "low", "medium", "high"] = ""  # thinking for plain questions to a free model
    max_thinking: int = 0  # tokens of thinking on top, for a vendor whose ceiling leaves thinking out
    note: str = ""  # what to know before turning it on
    spend_limit: float = 0  # US dollars a month for all paid models, always taken from policy.toml

    @property
    def name(self) -> str:
        return self.id.split("/", 1)[-1]

    @property
    def short(self) -> str:
        return self.aliases[0] if self.aliases else self.id

    @property
    def needs(self) -> list[str]:
        """Names of the secrets this model uses, the key first."""
        return [self.key_name or "GEMINI_API_KEY", *re.findall(r"\{(\w+)\}", self.base_url)]

    @property
    def vendor(self) -> str:
        if self.provider == "openai_compat":
            return {OPENAI: "OpenAI", XAI: "xAI"}.get(self.base_url, self.id.split("/")[0])
        return {"anthropic": "Anthropic", "gemini": "Google"}.get(self.provider, self.provider)

    @property
    def local(self) -> bool:
        return self.provider == "ollama"


class Usage(BaseModel):
    """Yielded by a provider beside text chunks. Never shown to the user."""

    tokens_in: int = 0
    tokens_out: int = 0
    usd: float | None = None  # the bill itself, from a vendor that sends it
    remaining: int | None = None  # requests left today, from rate limit headers


class Decision(BaseModel):
    tier: Tier
    task: str
    candidates: list[str]
    refused: dict[str, str] = Field(default_factory=dict)
    factors: dict[str, dict[str, float]] = Field(default_factory=dict)  # what made up each score
