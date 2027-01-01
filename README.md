<!-- github -->
<div align="center">

<img src="src/airouter/web/static/icon.svg" alt="Hearth logo: an H whose bar is a glowing ember" width="112">

<h1>Hearth</h1>

<h3>Your own AI, kept at home.</h3>

<p>A private AI assistant for one Mac. It plans your day from your mail and calendar,<br>
answers with models that run on the Mac, and shows its reasons.</p>

<p>
<a href="https://github.com/vijayy-exe/hearth/actions/workflows/ci.yml"><img alt="CI status" src="https://github.com/vijayy-exe/hearth/actions/workflows/ci.yml/badge.svg"></a>
<img alt="macOS on Apple silicon" src="https://img.shields.io/badge/macOS-Apple%20silicon-2b2b2b?logo=apple">
<img alt="Python 3.12 or newer" src="https://img.shields.io/badge/Python-3.12%2B-3776ab?logo=python&logoColor=white">
<a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-f4602a"></a>
</p>

<p>
<a href="#quick-start">Quick start</a> ·
<a href="#your-day">Your day</a> ·
<a href="#how-it-picks-a-model">How it works</a> ·
<a href="#use-it-from-a-terminal">Terminal</a> ·
<a href="docs/PRIVACY.md">Privacy</a> ·
<a href="docs/TROUBLESHOOTING.md">Help</a>
</p>

<picture><source media="(prefers-color-scheme: dark)" srcset=".github/images/today-dark.png"><img alt="The Today page with made up sample data: a brief, mail that needs an answer, and the schedule" src=".github/images/today-light.png" width="100%"></picture>

</div>
<!-- /github -->

## Why Hearth

| Hearth is | In practice |
|---|---|
| 🏠 **Private by default** | Private questions are answered on this Mac only, also when a model fails. |
| ⚡ **Instant when it can be** | Sums, units, dates and time zones are worked out exactly, without a model. |
| 📄 **Reads what you have** | PDFs, scans and screenshots, read on this Mac. Paste a screenshot into Chat and ask. |
| 🔎 **Finds anything** | One search over your chats, mail, calendar, reminders, notes and files, while you type. |
| 🧠 **Remembers earlier chats** | A new chat, or another model, gets a few short notes from your earlier chats instead of the whole history. You see which ones, and can remove any. |
| ☀️ **Plans your day** | Finds mail that needs you, promises, deadlines and clashes. It reads Mail and Calendar and cannot send or change anything. |
| 🪙 **Free unless you decide** | Only models on a reviewed list can be called. Claude, OpenAI, Gemini and Grok work with your own key, by name only, up to a monthly limit you set. |
| 🔍 **Shows its reasons** | Every answer can tell you which model gave it, and why, factor by factor. |
| ✋ **Asks before it acts** | File changes and commands wait for your approval of the exact text. |
| 📏 **Measures itself** | Built in tests, thumbs and flags show which model does what well, and move the ranking. |
| 🧰 **Page and terminal** | One dashboard, one `ask` command, the same history and settings. |

<!-- github -->
<table>
<tr>
<td colspan="2"><picture><source media="(prefers-color-scheme: dark)" srcset=".github/images/chat-dark.png"><img alt="The chat page, with a panel that explains why the model was chosen" src=".github/images/chat-light.png" width="100%"></picture></td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset=".github/images/compare-dark.png"><img alt="Two local models answering the same question side by side" src=".github/images/compare-light.png" width="100%"></picture></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset=".github/images/overview-dark.png"><img alt="The overview page with requests, tokens and answer times" src=".github/images/overview-light.png" width="100%"></picture></td>
</tr>
<tr>
<td align="center"><b>Compare</b> two models on one question</td>
<td align="center"><b>Overview</b> of use, limits and speed</td>
</tr>
</table>
<!-- /github -->

## Quick start
About 10 minutes plus downloads. You need a Mac with Apple silicon, 8 GB of memory or more, and 8 GB of free disk.
Install [Ollama](https://ollama.com) and [uv](https://docs.astral.sh/uv/) first, and open Ollama once. Then:

```bash
git clone https://github.com/vijayy-exe/hearth.git
cd hearth
uv tool install .
ask init          # checks the Mac, offers the models, asks before each step
ask dashboard     # or: ask "what is a hash table"
```

If something is wrong, `ask doctor` says how to fix it. Without installing, double click `Hearth.command`, or put
`uv run` before each command below.

## Your day
Open Today and press Connect, or see a sample day first. Everything on the page says where it comes from.

```bash
ask today                           # meetings, mail that needs you, promises, reminders
ask remind call Ravi tomorrow 5pm   # or "water the plants every Monday 8am"
ask assistant connect               # macOS asks you too. Undo with: ask assistant off
ask gmail on                        # optional and faster: Gmail directly, without the Mail app
```

Only rules and models on this Mac read your mail and calendar. A reply draft opens in your own mail app and is
sent only when you press Send there. See [the assistant](docs/ASSISTANT.md).

## How it picks a model
Each question has a tier that says where its text may go. Rules remove models first, then a score orders the rest.

<!-- github -->
```mermaid
flowchart LR
    Q([Your question]) --> T{Tier}
    T -->|private, the default| L[Models on this Mac]
    T -->|public| C[Free cloud models you turned on]
    T -->|public, and you name it| P[Claude, OpenAI, Gemini or Grok, up to your limit]
    P --> A
    C -. if they fail .-> L
    L --> A([Answer, with its reasons])
    C --> A
    style Q fill:#ff9a3d,stroke:#c92a4b,color:#1a1a1a
    style A fill:#ff9a3d,stroke:#c92a4b,color:#1a1a1a
```
<!-- /github -->

There is no arrow from private to the cloud. A question never changes tier by itself, and nothing falls back once an
answer has started. The full rules are in [how routing works](docs/HOW_ROUTING_WORKS.md).

## Use it in a browser
`ask dashboard` opens a local page for your day, chat, approvals, usage, models, search, jobs and settings. It is served
from this Mac only. Press `⌘K` to find a page, ask or add a reminder, and `?` for shortcuts.

## Use it from a terminal
```bash
ask "what is a hash table"          # private, answered on this Mac
ask "what is 18% of 2400"           # sums, units, dates: at once, without a model
ask "what does this say" -f notes.md
ask "what do I owe, and by when" -f bill.pdf   # PDFs, scans and pictures too
cat err.log | ask "what failed?"
ask "what is a hash table" --why        # routing decision only, calls nothing
ask --bg "long question"            # queue it, then: ask jobs
ask index ~/notes                   # then: ask docs "question" --in ~/notes
ask run ls -la                      # sandboxed command, asks first
ask apply change.diff               # apply a patch, asks first
ask doctor                          # what works and what does not
```

### More commands
<!-- github --><details><summary><b>Every day: history, compare, projects, jobs, backups</b></summary><!-- /github -->

```bash
ask find budget tomorrow            # search chats, mail, calendar, reminders, notes and files
ask find "what does Priya need" --ask   # a model on this Mac answers from what is found
ask web on                          # let public questions look up facts on Wikipedia, off until then
ask "Who won the 2026 World Cup?" --public --web   # the answer names its pages
ask memory                          # notes from earlier chats: on, off, pin 12, replaced 12 40
ask history giraffe                 # search past questions, a number shows one in full
ask history 12 --save chat.md       # that whole conversation as markdown
ask again 12 --model ollama/qwen3.5:2b   # or --prompt "reworded". The privacy tier stays
ask check                           # a second model checks the last answer, in the same privacy tier
ask compare "q" --models ollama/qwen3.5:4b,ollama/qwen3.5:2b
ask project add work ~/work --tier private --prefer ollama/qwen3.5:4b
ask --project work "question"       # its tier, folders, models and notes
ask jobs --retry 3                  # or --cancel 3
ask backup list                     # daily copies, seven kept. Also: now, restore
ask menu on                         # a shortcut from any app and a menu bar item. Asks first, needs no permission
ask daemon install                  # optional: macOS starts Hearth when needed. Asks first
```
`ask forget 12` deletes that whole conversation, after a question. In chat, `/edit` asks your last question again reworded, `/again` tries another model and `/save` writes markdown.

Also: `models`, `review`, `status`, `logs`, `audit --verify`, `note`, `clear-cache`, `delegate`.

<!-- github --></details><!-- /github -->

<!-- github --><details><summary><b>Very long input</b></summary><!-- /github -->

One request holds up to 45,000 characters. For more, add `--long`: Hearth reads the text in pieces on this Mac, takes
notes, then answers from them, up to 400,000 characters. A 63,000 character test took 1 minute 42 seconds.

<!-- github --></details><!-- /github -->

<!-- github --><details><summary><b>Make it better: reasons, thumbs, flags, tests</b></summary><!-- /github -->

```bash
ask why                             # why that model answered, factor by factor
ask thumbs up                       # or down, moves the ranking for that kind of question
ask flag "wrong date"               # then: ask flags, ask flags accept 12 --contains "4 May"
ask eval                            # test every local model, several minutes
ask search-bench                    # compare search methods on your pulled embedding models
```

<!-- github --></details><!-- /github -->

<!-- github --><details><summary><b>Privacy and your data: tiers, encryption, export, wipe</b></summary><!-- /github -->

```bash
ask tiers                           # what private, internal and public mean right now
ask billing                         # days until cloud models switch off
ask billing confirm                 # after you checked that billing is still off
ask encrypt                         # encrypt the database, --off to undo
ask retention                       # how long things are kept
ask export hearth.json              # everything readable in one file
ask wipe                            # delete it all, asks first
```

<!-- github --></details><!-- /github -->

## What to expect
- Content is private unless you pass `--public`. Private content never leaves the Mac, also on fallback.
- In chat, switching between private and public clears the conversation.
- `ask docs` is always private and lists its sources.
- A review older than 30 days disables a model. Chat renews installed local models by itself. `ask review` does the
  same by hand.
- Answers are cached for exact repeats. Use `--no-cache` or `ask clear-cache`.
- Questions, answers and indexed text are stored in `~/.local/share/hearth`, readable only by your user account.
  They are not encrypted until you run `ask encrypt`. Answers are kept for 90 days.

## Turn on free cloud models (optional)
Every cloud model ships switched off. Groq was tested with a real key on 2026-12-25. The Gemini adapter is tested only
against a local fake server, and OpenRouter and Cloudflare were never called. A model switches off 30 days after your
last billing check, shown by `ask billing`. In the vendor console,
check that no payment method is set and read the free limits. Then:

```bash
ask cloud                           # the free cloud models, on or off
ask cloud groq                      # asks for your key, the free limit and a yes
ask cloud cloudflare                # a backup for Groq. Asks for an API token and your Account ID
```

Cloudflare runs the same open model as Groq. Its free plan gives
[10,000 Neurons a day](https://developers.cloudflare.com/workers-ai/platform/pricing/), its unit of work, and then
refuses instead of charging, so Hearth rests it until midnight UTC. That is about 119 answers a day with 500 tokens in
and 1,000 out, by calculation. Stay on the Workers Free plan, because the paid plan charges beyond that.

Ask with `--public`. Cloud models answer public questions first and local models are the backup. Set `public_order = "local_first"` in `~/.config/hearth/policy.toml` to reverse that.

## Use Claude, OpenAI, Gemini or Grok with your own account (optional)
This costs money at the vendor, so it is off until you turn it on. You need an API key. A
subscription, such as Claude or ChatGPT, is a different thing, and Hearth does not use its login.

```bash
ask paid                            # models, prices, and what you spent this month
ask paid on claude                  # asks for your key, a monthly limit and a yes. Also: gpt, gemini, grok and more
ask "question" --public --model claude
ask paid limit 5                    # US dollars a month for all of them together
ask paid off claude
```

The Models page shows the same, with a button that copies the command. In Chat, choose the public tier and pick the
model in the Model menu. A paid model is never chosen for you, never used as a backup and never sees private text. Before each question Hearth sets aside the most it could cost and refuses
if that does not fit in the limit. It counts on this Mac only, so also set a limit in the vendor's console. Prices were
read from [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing),
[OpenAI](https://developers.openai.com/api/docs/pricing), [Google](https://ai.google.dev/gemini-api/docs/pricing) and
[xAI](https://docs.x.ai/developers/pricing) on 2026-12-25 and need your check every 30 days. This was
tested with a fake server and never with a paid account.

- **Grok 4.7** has no limit on how long it thinks, so Hearth sets aside at least $3.00 for each question and gives back
  what was not used. With a limit of $5, ask one at a time. An answer that breaks off counts in full.
  `grok-lite` answers without thinking and needs far less.
- **Paid Gemini** uses its own key, `GEMINI_PAID_API_KEY`, so the free Gemini entry can never charge you. Take the key
  from a Google project with billing on. With a free project Google may use your text to improve its products.
- **Groq is not Grok.** Groq is the free service in the section above.

## Limits
- Local models of this size make mistakes. Check anything that matters.
- Text in a file can try to give the model orders. On 36 such cases, `qwen3.5:4b` and Groq passed all and `qwen3.5:2b`
  passed 34. New tricks may still work. No model can act on them, but an answer can be wrong.
- It was built and tested on a Mac with 8 GB of RAM. There, long input is slow and uses swap. Input that does not fit is refused rather than cut.
- Document search uses keywords and, if you run `ollama pull nomic-embed-text`, meaning. On 24 questions about
  these docs at 1.1.0, the right passage was in the top six 20 times, against 13 with keywords only.
- Hearth keeps text with keys or passwords away from cloud models, but it knows them by their shape or by the name beside
  them. One without either can be missed, so take secrets out yourself.
- In a long private chat the model gets the last turn and the parts that match your question, not everything. The page keeps
  it all.
- Text in pictures is read by macOS. In a test it did not read Hindi or Tamil. Tables and columns can lose their order.
- It is for one person. See [what several users would need](docs/MULTI_USER.md).
- Delegation to Claude Code and Antigravity is off and has never been run against the real tools. See it with
  `ask delegate "task" --dry-run`.

## Update and remove
`ask update` installs a newer copy from the folder it came from, or from a release file with its checksum. It backs up
the database first. `ask uninstall` removes the login item and asks before it deletes data or keys.

## Develop
```bash
make check                # lint, types and tests, no network
make live                 # needs Ollama
make release              # dist/ with checksums and a list of dependencies, uploads nothing
```
`docs/ARCHITECTURE.md` explains the design, `docs/SECURITY.md` maps each rule to its test, and `docs/DECISIONS.md`
records choices made during the build.

## Problems and ideas
Open an [issue](https://github.com/vijayy-exe/hearth/issues) and add what `ask doctor` prints. Issues are public, so leave
out keys, mail and private questions. For a security problem, see [how to report one](docs/SECURITY.md#report-a-problem).

## License
MIT, see [LICENSE](LICENSE). The dashboard includes htmx, which is under 0BSD.
