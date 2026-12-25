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
| **database** | The file is damaged. `ask backup restore` puts back the newest daily copy |
| **audit log** | An entry was changed or removed. Compare with a backup before you trust it |
| **encryption** | A note, not a problem. `ask encrypt` turns it on |
| **backups** | None in three days. `ask backup now`, and check that the disk is not full |
| **daemon** | A note. Without it answers come from the terminal process. `ask daemon logs` shows why it stopped |
| **background jobs** | A note. Local jobs wait below 25 percent battery or when the Mac is hot |

## Other things
- **The dashboard says Signed out.** Run `ask dashboard`. Its link works once, for a minute.
- **Port 8377 is taken.** Change `port` under `[dashboard]` in `policy.toml`, then `ask daemon stop`.
- **Answers are slow.** Another model may be loading. `ollama ps` shows what is in memory. Long text is slow on 8 GB.
- **"stopped at the length limit".** Answers end at 4096 tokens. Ask it to continue.
- **macOS asks about the Keychain.** Hearth reads its own items named `ai-router`. That name is older than Hearth.
- **An update broke something.** `ask backup restore`, then install the older version with `ask update FILE`.
