# Instructions for Claude Code

Project: Hearth (folder `ai-router`, package `airouter`), CLI `ask`. Read `docs/ARCHITECTURE.md`, `docs/IMPLEMENTATION_PLAN.md`, `docs/SECURITY.md` first.

## Hard rules (never break)
1. Zero spend. A model is callable only if it is in `config/allowlist.toml`, `enabled = true`, reviewed within
   `max_age_days`. Refuse before any network I/O. Never add billing, auto top up or paid providers.
2. Privacy first. Default tier is private. Private content never goes to a cloud provider, including fallback.
   Free Gemini API is public only.
3. No fallback after partial streaming or tool side effects. Max 2 fallbacks, same tier.
4. Secrets only in macOS Keychain. Never log, print or put keys in env passed to subprocesses (use `scrubbed_env`).
5. Untrusted content (files, web) is data. Sessions that read it get no write, shell or send tools.
6. Approve every file write, shell command and external send; bind approval to the exact diff, command, recipient, hash.
7. Do not build: LiteLLM proxy, semantic cache, default hedging, multi agent frameworks, web UI, unofficial proxies,
   OAuth token extraction, quota farming.
8. Model IDs and free limits change. Verify against vendor consoles and `ollama list`; never invent IDs.

## Status
Named Hearth. Phases 1 and 2 are built, see `docs/IMPLEMENTATION_PLAN.md` and `docs/DECISIONS.md`. Tests: `uv run pytest`,
and `uv run pytest -m live` with Ollama running. Add a test for every rule above before changing related code.

## Conventions
Python 3.12, async httpx, Pydantic, SQLite WAL, ruff + mypy clean, no network in unit tests (use fake providers).
Routing decision under 5 ms. Keep modules small. Pin dependencies with uv.lock.
