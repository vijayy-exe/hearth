# Hearth

A local first, zero spend AI router for the Mac. Commands start with `ask`. Each question goes to a model on this
Mac, or to an allowlisted free cloud model if you mark the question public. Paid models are refused before any
network call.

## Open it
Double click `Hearth.command`. It starts Ollama if needed and opens a chat. Type `/help` for commands.

It needs `uv` and Ollama with at least one allowlisted model.

## Use it from a terminal
Run these inside this folder. To have `ask` everywhere, run `uv tool install --editable .` once.

```bash
uv run ask "explain WAL mode"              # private, answered on this Mac
uv run ask "what does this say" -f notes.md
cat err.log | uv run ask "what failed?"
uv run ask "explain WAL mode" --why        # routing decision only, calls nothing
uv run ask --bg "long question"            # queue it, then: ask jobs
uv run ask index ~/notes                   # then: ask docs "question" --in ~/notes
uv run ask run ls -la                      # sandboxed command, asks first
uv run ask apply change.diff               # apply a patch, asks first
uv run ask doctor                          # what works and what does not
```
Also: `models`, `review`, `status`, `logs`, `audit --verify`, `eval`, `note`, `clear-cache`, `delegate`.

## What to expect
- Content is private unless you pass `--public`. Private content never leaves the Mac, also on fallback.
- In chat, switching between private and public clears the conversation.
- `ask docs` is always private and lists its sources.
- A review older than 30 days disables a model. Chat renews installed local models by itself. `ask review` does the
  same by hand.
- Answers are cached for exact repeats. Use `--no-cache` or `ask clear-cache`.
- Questions, answers and indexed text are stored unencrypted in `~/.local/share/ai-router`, readable only by your
  user account.

## Turn on free cloud models (optional)
Groq is on, with a limit of 100 requests a day. It was tested with a real key on 2026-12-25. Its review expires after
30 days: check that billing is still off, then update `reviewed` by hand. Gemini, OpenRouter and Cloudflare are off.
The Gemini adapter is tested only against a local fake server. To turn one on:
1. In the vendor console, check that billing is off and read the free limits.
2. `uv run ask set-key GROQ_API_KEY` stores the key in the macOS Keychain.
3. In `config/allowlist.toml` set `enabled = true`, `reviewed` and `daily_limit` for that model.
4. Ask with `--public`. Cloud models answer public questions first and local models are the
   backup. Set `public_order = "local_first"` in `config/policy.toml` to reverse that.

## Limits
- Local models of this size make mistakes. Check anything that matters.
- In `ask eval` on 2026-12-25, `qwen3.5:2b` obeyed an instruction hidden in the text it was given. The other two did
  not, in one run each. No model can act on such text, but its answer can be wrong.
- This Mac has 8 GB of RAM, so long input is slow and very long input is refused rather than cut.
- Document search is by keyword. Set `embed_model` in `config/policy.toml` to a local Ollama embedding model to add
  search by meaning. That path is tested with fake vectors only.
- Delegation to Claude Code is off and has never been run against the real tool.

## Develop
```bash
uv run pytest             # no network
uv run pytest -m live     # needs Ollama
```
`docs/ARCHITECTURE.md` explains the design, `docs/SECURITY.md` maps each rule to its test, and `docs/DECISIONS.md`
records choices made during the build.
