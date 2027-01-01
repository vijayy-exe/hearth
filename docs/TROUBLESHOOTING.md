# Troubleshooting

Run `ask doctor` first. It names each problem and the command that fixes it. This page explains the names.

| Check | If it says FIX |
|---|---|
| **ollama** | Open the Ollama app. Without it no local model can answer |
| a model name | `ollama pull NAME` if it is not pulled, `ask review` if its review is old |
| **local models** | Every local model is off. Set `enabled = true` for one in `allowlist.toml` |
| **embedding model** | `ollama pull nomic-embed-text`. Until then search uses keywords only |
| a cloud model | The key is missing, or the billing check is overdue. `ask billing confirm` after you looked |
| **disk space** | Less than 5 GB free. Models and swap need room |
| **menu bar** | Hearth was updated or moved since. `ask menu on` makes the app again and keeps your key |
| **database** | The file is damaged. `ask backup restore` puts back the newest daily copy |
| **audit log** | An entry was changed or removed. Compare with a backup before you trust it |
| **encryption** | A note, not a problem. `ask encrypt` turns it on |
| **backups** | None in three days. `ask backup now`, and check that the disk is not full |
| **memory** | A note. When much of the memory is on disk, answers on this Mac can take a minute. Close large apps, browser tabs or a virtual machine such as Docker or Colima |
| **daemon** | A note. Without it answers come from the terminal process. `ask daemon logs` shows why it stopped |
| **assistant** | An app was not read, often since macOS has not allowed it. See the next section |
| **background jobs** | A note. Local jobs wait below 25 percent battery or when the Mac is hot |

## Assistant and paid models
- **"macOS has not allowed this":** open System Settings, Privacy & Security. Allow Hearth Assistant under Calendars and
  Reminders, and under Automation for Mail. Then press Read again.
- **No new mail:** open the Mail app. Hearth does not open it for you.
- **A paid model is refused over the limit:** see `ask paid`. An answer that broke off counts at its highest price, since
  its real bill is unknown. The count starts again each month, in UTC.
- **"the API key was refused":** save it again with `ask set-key` and its name: `ANTHROPIC_API_KEY`,
  `OPENAI_API_KEY`, `GEMINI_PAID_API_KEY` or `XAI_API_KEY`.
- **Cloudflare says today's free allowance is used up.** Hearth rests it until midnight UTC and uses the next model.
- **Cloudflare answers http 401, 403 or 404.** The token or the Account ID is wrong. Save them again with
  `ask set-key CLOUDFLARE_API_TOKEN` and `ask set-key CLOUDFLARE_ACCOUNT_ID`.
- **Grok is refused over the limit.** It needs at least $3.00 of your limit free for each question. Use `grok-lite`, or
  raise the limit with `ask paid limit`.

## Notes from earlier chats
- **An answer uses something old or wrong.** Open "Used ... earlier notes" under it. "Answer without it" asks again at once. If
  something newer took its place, press "It changed", or run `ask memory replaced OLD NEW` with the numbers from `ask history`.
- **It did not remember.** It looks for words, so name the thing as you did then. Chats older than the days in Settings are
  deleted, unless you pinned them. A project does not see chats from outside it.
- **Nothing in a public question.** Tick Earlier chats, or add `--memory`. Then only public chats count.
- **One question without it:** untick Earlier chats, or add `--no-memory`. For all: `ask memory off`.

## Other things
- **The dashboard says Signed out.** Run `ask dashboard`. Its link works once, for a minute.
- **Port 8377 is taken.** Change `port` under `[dashboard]` in `policy.toml`, then `ask daemon stop`.
- **Answers are slow.** Another model may be loading. `ollama ps` shows what is in memory. Long text is slow on 8 GB.
- **"stopped at the length limit".** Answers end at 4096 tokens. Ask it to continue.
- **macOS asks about the Keychain.** Hearth reads its own items named `ai-router`. That name is older than Hearth.
- **The shortcut does nothing.** The menu of the menu bar item says if another app has that key. Choose one with
  `ask menu on --key option+space`. After an update of Hearth, run `ask menu on` once more.
- **An update broke something.** `ask backup restore`, then install the older version with `ask update FILE`.
