# Architecture (final)

Status 2026-12-25: built. Where this differs from the code, `DECISIONS.md` says why.

Target: 8 GB M1 Mac, Gemini Pro and Claude Pro subscriptions, zero incremental API spend.
Principle: small custom router, local first, privacy before quality, subscriptions only for high value delegate tasks.

```
ask CLI
  ├─ runs router in process
  └─ ask --bg: worker process drains the job queue, then exits
        │
Policy engine
  ├─ privacy tier: private / internal / public
  ├─ zero spend model allowlist with review dates
  ├─ quota, cooldown and fallback rules
  └─ approvals for writes, shell and external sends
        │
Classifier: explicit flags > deterministic rules
        │
Router: privacy → capability → quota headroom → quality/latency score
  ├─ Local models: Ollama
  ├─ Free APIs: Gemini, Groq, Cloudflare, OpenRouter :free
  ├─ Delegate agents: Claude Code (disabled)
  └─ Sandboxed tools, run by a person: patch, shell
        │
SQLite WAL: usage ledger, quota state, exact cache, jobs, audit hash chain, FTS + vectors
macOS Keychain: API keys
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
- Large codebase exploration and multimodal: Antigravity with Gemini Pro delegate (not built).
- Background public batch: Cloudflare or Gemini free API; local overnight with battery and thermal limits.

## Speed rules
Stream everything; pooled async httpx; keep one large local model warm; parallel context building;
track latency and failures; no hedging by default (burns quota, doubles privacy exposure); exact cache only;
max two fallbacks within the same tier; deterministic fast classifier.

## Do not build
LiteLLM proxy, semantic cache, default hedging, multi agent theatre, your own coding agent, web UI,
multi user auth, unofficial proxies, quota farming.
Quotas change often: verify limits in each console and give every allowlisted model a review date.
