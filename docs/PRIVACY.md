# Privacy

## What leaves this Mac
- Private questions: nothing.
- Notes from earlier chats, in a private question: nothing. In a public question they are used only if you choose it for
  that question, and only from chats that were public. They then go to the model that answers.
- Public questions: the question, attached text and conversation go to the cloud model that answers. The vendor may
  keep or use them. Cloud models are off until you turn one on.
- Cloudflare, if you turn it on: the same. It says it does not train on this text or keep it once it is not needed, with
  [listed exceptions](https://developers.cloudflare.com/workers-ai/platform/data-usage/), read on 2026-12-25.
- Claude, OpenAI, paid Gemini or Grok, if you turn one on: the same, for a public question where you picked that model. Claude Opus 5.6
  requires 30 days of data retention at Anthropic. xAI keeps questions and answers for 30 days and says it does not
  train on them without permission. Google says it does not use paid text to improve its products, but may use text sent
  with a key from a free project.
- A check by a second model: the same as the question it checks. For a private answer nothing leaves this Mac.
- Wikipedia, if you turn it on with `ask web on`: the words of a public question for which you chose it, and nothing else.
  Wikipedia also sees your IP address, as any website does. The audit log notes each time, without the question.
- Mail, calendar and reminders: nothing. A draft you open and send goes out from your own mail app.
- PDFs and pictures: nothing. macOS reads them here. Their text then follows the tier of your question.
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
| Reminders you add, spending on paid models | same file | until you delete it |
| Copy of recent mail, events and Apple reminders | `~/.local/share/hearth/desk.db`, no backup | 14 days of mail, until `ask assistant off` |
| Notes, projects, search index | same file | until you delete them |
| Word index of chats, notes and reminders | same file | leaves with the text it is from |
| Links between chats, such as which answer used which, and pins | same file | leave with the answer |
| Word index of mail and calendar | `desk.db`, never backed up | leaves with the mail |
| Backups | `~/.local/share/hearth/backups` | the last seven days that had one |
| Service log, without questions | `~/.local/share/hearth/logs` | about 4 MB |
| API keys and tokens | macOS Keychain | until you delete them |

Change the days in Settings, or with `[retention]` in `policy.toml`. Backups keep deleted text until they rotate out.
Only your user account can read these files. `ask encrypt` also encrypts the database and new backups.

## See it, take it, delete it
A chat question about your mail is saved like any other question, with the passages it used, so those are in backups.

An answer you pin is kept until you unpin or delete it. `ask forget NUMBER`, or Delete this chat on the page, deletes one
conversation with its cache, jobs and links.

`ask export FILE` writes everything readable. `ask wipe` deletes the database. `ask uninstall` also offers to delete
backups, logs and keys. Deleted data can remain in Time Machine.

## Limits
Hearth cannot protect against software already running in your account, or against someone at your unlocked Mac.
`docs/SECURITY.md` lists each rule and the test that proves it.
