# Changelog

Versions follow semantic versioning. Dates are the day the work was finished.

## 1.1.0, 2026-12-25

Added
- Dashboard at 127.0.0.1: chat, usage, approvals, models, search, jobs, evals, audit, settings and docs
- Optional background process with a login item, daily backups and restore
- `init`, `update` and `uninstall`, and `hearth` as a second name for `ask`
- Projects, history search, ask again, compare, edit and resend, markdown export
- Jobs that retry, wait for power, notify, and can be cancelled
- Evals, thumbs, flags and `ask why`
- Long reading, search by meaning, an internal tier, encryption, retention, export and wipe
- MIT license
- A logo: an H that is a fireplace
- `doctor` says how to fix each problem
- Antigravity as a second delegate. Both delegates are off and were never run for real

Changed
- Data moves from `~/.local/share/ai-router` to `~/.local/share/hearth` when you run `ask init`
- Settings live in `~/.config/hearth`. The shipped defaults have every cloud model off
- Weak models no longer answer questions about files

## 1.0.0, 2026-12-25

First version: private by default routing between local and free cloud models, sandboxed commands, approvals, audit log.
