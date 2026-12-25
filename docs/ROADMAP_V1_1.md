# Roadmap for v1.1

Written 2026-12-25 from the account holder's brief. One phase at a time: tests, ruff and mypy pass, docs updated, one
or more commits, a report, then stop until told to go on.

Facts that change the brief: this Mac has 8 GB of RAM, not 16 GB, and the repository is `~/Documents/ai-router`.

## Phase A: quality and safety. Built 2026-12-25
Order: safety first, then measurement, then the parts that use the measurements.
1. Long input: private analysis up to 45,000 characters, plain refusal above it, `--long` reads in pieces
2. Injection: delimiters, capability floor, corpus of 30 or more cases with a gate
3. Evals: case folder, results per model and commit, `ask flag` with review
4. Routing from evals, thumbs and latency, explained by `ask why`
5. Internal tier: flag, chat command, no train check
6. Search: keyword, optional local embeddings, optional rerank, line references, a benchmark to pick the model
7. Data at rest: optional encryption, retention, `ask export`, `ask wipe`
8. Billing: countdown and `ask billing confirm`

## Phase B: reliability and daily use. Built 2026-12-25
1. Doctor and provider health
2. Daemon: Unix socket, Keychain token, health, idle exit, crash recovery, log rotation, launchd agent
3. Jobs: survive sleep and restart, retry with backoff, notify
4. Backups: daily, keep seven, tested restore, encrypted when the database is
5. Projects
6. Conversation tools: history search, regenerate, compare, edit and resend, export
7. Delegation: Claude Code and Antigravity, mocks only

## Phase C: dashboard. Built 2026-12-25
1. Server and its security tests before any page
2. Chat and approvals, then overview, models, search, jobs, evals, audit, settings, docs
3. Headless browser smoke test with fakes

## Phase D: product. Built 2026-12-25, except the license, which the account holder has to choose
1. Rename with a tested data migration, `hearth` alias
2. `hearth init`, update, uninstall
3. Docs, changelog, license (to be chosen), CI, SBOM, dependency audit
4. Notes on what multi user use would need. Not built
