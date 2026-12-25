# Implementation status, 2026-12-25

Stack: Python 3.12, uv, Typer, httpx async, Pydantic, SQLite WAL, pytest, ruff, mypy.

## Phase 0 and 1: done
- [x] Local models verified with Ollama and enabled
- [x] Token counts, daily quota, rate limit headers, latency aware ranking
- [x] File guard with blocked paths, symlink resolution and size cap
- [x] Allowlist entries for Gemini, Groq, OpenRouter and Cloudflare, all disabled
- [x] `ask logs`, `ask audit --verify`
- [x] Tests against a local HTTP server, and a live Ollama test
- [x] Battery and thermal check for background jobs
- [x] ruff and mypy clean, `uv.lock` present

Left for you, because they need your accounts: confirm free limits in vendor consoles and create API keys.

## Phase 2: done, with changes
- [x] Queue and `ask --bg`, by a worker process instead of a daemon
- [x] Approvals bound to a hash, sandboxed shell and patch
- [x] File search with FTS5 and optional local embeddings, without a reranker
- [x] Delegate support in a git worktree. Only Claude Code has an entry, and it is disabled
- [x] Evaluation prompts, `ask eval`

## Phase 3
- [x] Notes, used only with `--notes`
- [ ] Agent loop and MCP servers. Not built, see `DECISIONS.md`
- MLX: Ollama already runs both qwen3.5 models on its MLX runner

## Risks
Free limits change. Model names go stale. Delegate terms need a check before use. Free tier data may be used by the
vendor, so cloud entries are public only.
