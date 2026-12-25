# Privacy

## What leaves this Mac
- Private questions: nothing.
- Public questions: the question, attached text and conversation go to the cloud model that answers. The vendor may
  keep or use them. Cloud models are off until you turn one on.
- `ask delegate`: your repository goes to the vendor of that tool. It is off, and asks each time.
- `ollama pull`: Ollama downloads a model. Your text is not part of that.
- Hearth has no telemetry, no account and no update check.

## What is stored, and where
| What | Where | How long |
|---|---|---|
| Questions, answers, attached text | `~/.local/share/hearth/hearth.db` | 90 days |
| Exact answer cache, jobs | same file | 30 days |
| Usage, without questions | same file | until you delete it |
| Audit log of approvals and changes | same file | until you delete it |
| Notes, projects, search index | same file | until you delete them |
| Backups | `~/.local/share/hearth/backups` | the last seven days that had one |
| Service log, without questions | `~/.local/share/hearth/logs` | about 4 MB |
| API keys and tokens | macOS Keychain | until you delete them |

Change the days in Settings, or with `[retention]` in `policy.toml`. Backups keep deleted text until they rotate out.
Only your user account can read these files. `ask encrypt` also encrypts the database and new backups.

## See it, take it, delete it
`ask export FILE` writes everything readable. `ask wipe` deletes the database. `ask uninstall` also offers to delete
backups, logs and keys. Deleted data can remain in Time Machine.

## Limits
Hearth cannot protect against software already running in your account, or against someone at your unlocked Mac.
`docs/SECURITY.md` lists each rule and the test that proves it.
