# Architecture (final)

Status 2026-12-25: built. Where this differs from the code, `DECISIONS.md` says why.

Target: 8 GB M1 Mac, Gemini Pro and Claude Pro subscriptions, zero incremental API spend.
Principle: small custom router, local first, privacy before quality, subscriptions only for high value delegate tasks.

```
ask or hearth CLI, and the dashboard on 127.0.0.1
  ├─ daemon on a Unix socket when it is up, the same router in process when it is not
  └─ ask --bg: worker process drains the job queue, then exits
        │
Policy engine
  ├─ privacy tier: private / internal / public
  ├─ model allowlist with review dates
  ├─ quota, cooldown and fallback rules
  └─ approvals for writes, shell and external sends
        │
Classifier: explicit flags > deterministic rules
        │
Router: privacy → capability → quota headroom → quality/latency score
  ├─ Local models: Ollama
  ├─ Free APIs: Gemini, Groq, Cloudflare, OpenRouter :free
  ├─ Delegate agents: Claude Code, Antigravity (both disabled)
  └─ Sandboxed tools, run by a person: patch, shell
        │
SQLite WAL: usage ledger, quota state, exact cache, jobs, audit hash chain, FTS + vectors
macOS Keychain: API keys, Gmail app password
```

## Local models (verify with `ollama list` before enabling)
`qwen3.5:4b` by default with a 16K window, `qwen3.5:2b` next with 8K, `qwen2.5:3b` last with 16K and only for questions
without file text, or plain summaries.

## How a model is ranked
Score = quality from the allowlist, plus evals (from -1.5 to 0.5, needs three cases for that task), plus thumbs (between
-1 and 1), minus slowness (up to 1.5), minus used quota (up to 2). `ask why` prints every part. Rules come first: a high
score never beats a privacy, billing or injection rule.

## Routing policy
- Private, simple, offline: local model only. No cloud fallback.
- Private files and RAG: keyword search, optional local embeddings, local model.
- Internal chat and reasoning: local or no train providers only.
- Public general chat: Gemini free API or Groq small model.
- Public long context and research: Gemini free API, then pinned OpenRouter :free long context models.
- Small coding: local model, or Groq / Cloudflare open model if not private.
- Hard coding and refactors: Claude Code delegate in a git worktree.
- Large codebase exploration and multimodal: Antigravity with Gemini Pro delegate (disabled).
- Background public batch: Cloudflare or Gemini free API; local overnight with battery and thermal limits.

## Daemon
Socket `hearth.sock` in the data folder, mode 0600. A client sends the Keychain token and an id of the code it runs. If
the daemon is older than the code, it stops and the client answers by itself. A client falls back to its own process
only before the question is sent, never after. The daemon can answer, report health and stop. It cannot run commands,
write files or approve. Every 20 seconds it starts a worker for due jobs and makes the daily backup. It exits after 15
quiet minutes. With the launchd agent, macOS opens the socket and starts it on use, at login, hourly and after a crash.

## Assistant
`assistant/helper.js` becomes a small signed app that reads Mail by Apple events and Calendar and Reminders by EventKit.
`gmail.py` reads mail from Gmail over IMAP instead, if a person turned that on. `desk.py` keeps the copy, `think.py` finds what matters and writes the brief with rules, `write.py` asks a local model for
reply drafts, `when.py` reads dates, and `reminders.py` keeps Hearth's own reminders. `tick` runs in the daemon.

## Paid models
`providers/anthropic.py` uses the official SDK. OpenAI and Grok go through `openai_compat.py`, Gemini through `gemini.py`. The router reserves the highest
possible price in the `spend` table in one locked step, then replaces it with the real price from the usage report, or with the bill itself where the vendor sends it, as xAI does.

## Recall
`recall.py` searches six kinds of things in three places: chats, notes and reminders in the main database, mail, calendar
and Apple Reminders in `desk.db`, and file passages in the index of `ask index`. `store/words.py` makes the word indexes.
SQLite triggers keep them in step, so no code can forget to. An index holds words and positions, not the text. For each
word of a question it asks every place which rows have it. A rare word is worth more, counted over all places together.

## Earlier chats
`store/graph.py` keeps one table of links: an answer used a file, recalled another answer, or was replaced or pinned by a
person. Triggers remove a link with its answer. Which turn follows which is read from the answers. The table holds no
text and no privacy label.
`context.py` has two steps. `gather` finds candidates with the word index, then follows links. `fit` writes the lines for
one model, within its budget. Both read the label of every source again from the answer itself, and the router calls
`fit` anew for each model it tries. `providers/base.py` puts the lines right before the question, as one JSON string.

## PDFs and pictures
`reader.py` starts `reader.js` in a sandbox, with `osascript`, PDFKit and Vision, which are all part of macOS. The bytes go in
on standard input and JSON with text comes out. A PDF page with fewer than 20 characters is read as a picture. Every way
in goes through `fileguard.py`, or through `/chat/read` on the dashboard, so the blocked paths hold for these files too.

## Speed rules
`start.py` answers what `instant.py` can before the rest of Hearth is loaded. Local models read less of a long chat, see
`talk.recent`. The next steps are in `ROADMAP_V2.md`.
Stream everything; pooled async httpx; load the local model that will answer while a person types; parallel context building;
track latency and failures; no hedging by default (burns quota, doubles privacy exposure); exact cache only;
max two fallbacks within the same tier; deterministic fast classifier.

## Do not build
LiteLLM proxy, semantic cache, default hedging, multi agent theatre, your own coding agent, a web UI beyond the local dashboard,
multi user auth, unofficial proxies, quota farming.
Quotas change often: verify limits in each console and give every allowlisted model a review date.
