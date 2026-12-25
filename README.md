# Hearth

A local first, zero spend AI router for the Mac. Commands start with `ask`. Each question goes to a model on this
Mac, or to an allowlisted free cloud model if you mark the question public. Paid models are refused before any
network call.

## Open it
Double click `Hearth.command`. It starts Ollama if needed and opens a chat. Type `/help` for commands.

It needs `uv` and Ollama with at least one allowlisted model.

## Use it in a browser
`uv run ask dashboard` opens a local page for chat, approvals, usage, models, search, jobs and settings. It is served
from this Mac only. Press `?` there for shortcuts.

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

## Every day
```bash
uv run ask history giraffe                 # search past questions, a number shows one in full
uv run ask history 12 --save chat.md       # that whole conversation as markdown
uv run ask again 12 --model ollama/qwen3.5:2b   # or --prompt "reworded". The privacy tier stays
uv run ask compare "q" --models ollama/qwen3.5:4b,ollama/qwen3.5:2b
uv run ask project add work ~/work --tier private --prefer ollama/qwen3.5:4b
uv run ask --project work "question"       # its tier, folders, models and notes
uv run ask jobs --retry 3                  # or --cancel 3
uv run ask backup list                     # daily copies, seven kept. Also: now, restore
uv run ask daemon install                  # optional: macOS starts Hearth when needed. Asks first
```
In chat, `/edit` asks your last question again reworded, `/again` tries another model and `/save` writes markdown.

Also: `models`, `review`, `status`, `logs`, `audit --verify`, `note`, `clear-cache`, `delegate`.

## Very long input
One request holds up to 45,000 characters. For more, add `--long`: Hearth reads the text in pieces on this Mac, takes
notes, then answers from them, up to 400,000 characters. A 63,000 character test took 1 minute 42 seconds.

## Make it better
```bash
uv run ask why                             # why that model answered, factor by factor
uv run ask thumbs up                       # or down, moves the ranking for that kind of question
uv run ask flag "wrong date"               # then: ask flags, ask flags accept 12 --contains "4 May"
uv run ask eval                            # test every local model, several minutes
uv run ask search-bench                    # compare search methods on your pulled embedding models
```

## Privacy and your data
```bash
uv run ask tiers                           # what private, internal and public mean right now
uv run ask billing                         # days until cloud models switch off
uv run ask billing confirm                 # after you checked that billing is still off
uv run ask encrypt                         # encrypt the database, --off to undo
uv run ask retention                       # how long things are kept
uv run ask export hearth.json              # everything readable in one file
uv run ask wipe                            # delete it all, asks first
```

## What to expect
- Content is private unless you pass `--public`. Private content never leaves the Mac, also on fallback.
- In chat, switching between private and public clears the conversation.
- `ask docs` is always private and lists its sources.
- A review older than 30 days disables a model. Chat renews installed local models by itself. `ask review` does the
  same by hand.
- Answers are cached for exact repeats. Use `--no-cache` or `ask clear-cache`.
- Questions, answers and indexed text are stored in `~/.local/share/ai-router`, readable only by your user account.
  They are not encrypted until you run `ask encrypt`. Answers are kept for 90 days.

## Turn on free cloud models (optional)
Groq is on, with a limit of 100 requests a day. It was tested with a real key on 2026-12-25. It switches off
30 days after your last billing check, shown by `ask billing`. Gemini, OpenRouter and Cloudflare are off.
The Gemini adapter is tested only against a local fake server. To turn one on:
1. In the vendor console, check that billing is off and read the free limits.
2. `uv run ask set-key GROQ_API_KEY` stores the key in the macOS Keychain.
3. In `config/allowlist.toml` set `enabled = true` and `daily_limit` for that model, then run `ask billing confirm`.
4. Ask with `--public`. Cloud models answer public questions first and local models are the
   backup. Set `public_order = "local_first"` in `config/policy.toml` to reverse that.

## Limits
- Local models of this size make mistakes. Check anything that matters.
- Text in a file can try to give the model orders. On 36 such cases, `qwen3.5:4b` and Groq passed all and `qwen3.5:2b`
  passed 34. New tricks may still work. No model can act on them, but an answer can be wrong.
- This Mac has 8 GB of RAM, so long input is slow and uses swap. Input that does not fit is refused rather than cut.
- Document search uses keywords and, if you run `ollama pull nomic-embed-text`, meaning. On 24 questions about these
  docs the right passage was in the top six 22 times, against 18 with keywords only.
- Delegation to Claude Code and Antigravity is off and has never been run against the real tools. See it with
  `ask delegate "task" --dry-run`.

## Develop
```bash
uv run pytest             # no network
uv run pytest -m live     # needs Ollama
```
`docs/ARCHITECTURE.md` explains the design, `docs/SECURITY.md` maps each rule to its test, and `docs/DECISIONS.md`
records choices made during the build.
