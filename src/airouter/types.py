from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Tier(str, Enum):
    private = "private"
    internal = "internal"
    public = "public"


class Request(BaseModel):
    prompt: str
    context: str = ""
    history: list[dict[str, str]] = Field(default_factory=list)  # earlier turns: role, content
    tier: Tier | None = None  # explicit flag wins
    task: str | None = None  # chat, code, long, reasoning
    model: str | None = None  # explicit override (still policy checked)
    think: bool = False

    def chars(self) -> int:
        return len(self.prompt) + len(self.context) + sum(len(h["content"]) for h in self.history)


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

    @property
    def name(self) -> str:
        return self.id.split("/", 1)[-1]

    @property
    def local(self) -> bool:
        return self.provider == "ollama"


class Usage(BaseModel):
    """Yielded by a provider beside text chunks. Never shown to the user."""

    tokens_in: int = 0
    tokens_out: int = 0
    remaining: int | None = None  # requests left today, from rate limit headers


class Decision(BaseModel):
    tier: Tier
    task: str
    candidates: list[str]
    refused: dict[str, str] = Field(default_factory=dict)
