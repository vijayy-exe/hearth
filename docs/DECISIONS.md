# Decisions, 2026-12-25

- **Name.** The product is Hearth. The command stays `ask`, and the Python package, Keychain service and data folder
  keep their old names.
- **No socket daemon.** The plan had a Unix socket daemon with a token and launchd. The only feature that needed it
  was `ask --bg`. A worker process that drains the SQLite queue and exits does that with no open socket, token or
  login item. Ollama already keeps the model warm.
- **Config is not read from the current directory.** A cloned repository could otherwise ship its own allowlist.
- **Hard rules live in code.** Private content to a cloud provider, Gemini outside public, Ollama cloud models and
  OpenRouter models without `:free` are refused even if the config allows them.
- **Local reviews renew themselves in chat.** The review of a local model is that Ollama reports it installed, so a
  program can do it. Cloud reviews need a person.
- **8 GB of RAM.** The plan assumed 16 GB. The 9B model is replaced by the three models already installed. Windows
  are 8K tokens, and 16K for the long input model. Changed for v1.1, see below.
- **Tools are commands for a person.** No model can call a tool, so an instruction hidden in a file has nothing to
  trigger.
- **No reranker.** Changed for v1.1, see below. Keyword and vector ranks are merged instead. A reranker needs another model in memory.
- **Phase 3 is mostly out.** Notes are built. The agent loop and MCP servers are not: they need new dependencies and
  would let models call tools.
- **Public questions go to the cloud first.** Chosen by the account holder on 2026-12-25 for better and faster answers.
  Local models take over if the cloud model fails before output or its quota ends. Private routing is unchanged.

# Decisions for v1.1, 2026-12-25

- **A local dashboard is allowed.** The account holder lifted the earlier ban on a web UI for one local page, because
  approvals, routing and quota are easier to check on a page than in a terminal. The ban stays for anything reachable
  from another machine. Built in Phase C.
- **File text travels as a JSON string.** With marker tags, `qwen3.5:4b` passed 26 of 36 injection cases. On one half
  of the cases, line prefixes passed 17 of 18 and a JSON string 18 of 18. On the other half, not used for the choice, the
  JSON string passed 18 of 18.
- **The floor is measured, not assumed.** Full runs at commit 61bedd2: 4B 36 of 36, 2B 34, Groq 36. `qwen2.5:3b` passed 15
  of 18, below the gate, when the flag was set, and 32 of 36, 89 percent, later. It may only summarize untrusted text. A
  stored result below 90 percent switches a model off for file questions even if the config says otherwise.
- **The cases are ours.** They are short and synthetic. Passing them does not prove safety against a new attack.
- **4B window is 16K.** It answered from 43,000 characters in 71 seconds. Swap grew by about 1.8 GB while it did.
- **Answers stop at 4096 tokens** and say so. `qwen2.5:3b` was seen generating for 11 minutes without an end.
- **Long reading takes notes locally,** also for public questions, then answers from the notes in the chosen tier.
- **SQLCipher instead of an encrypted volume.** One file, no mounting, and easy to check: the header and a search for
  known text show whether it is encrypted. It adds the `sqlcipher3` package. It is optional and off.
- **Reranking uses the chat model already in memory.** On 12 questions about these docs it raised the right passage in
  first place from 5 to 7, for about 7 seconds more per question. Keyword search already had it in the top six 12 of 12
  times, so reranking is off by default.
- **Internal is local only for now.** No vendor policy has been checked by a person, so no cloud model qualifies.
- **Answers are kept for 90 days** so that `ask why`, thumbs and flags work. Set `save = false` to stop that.

# Phase B decisions, 2026-12-25

- **The daemon is back.** The 1.0 reason to leave it out was that only `ask --bg` needed it. Backups, retries after a
  restart and the dashboard need it too. It stays optional: every command works without it.
- **The launchd agent is only installed on request,** because it is a login item.
- **Retries** wait 30 seconds, 2 minutes and 10 minutes, then stop. Refusals by a rule are not retried. If a model had
  already begun to answer, the retry uses the same model, so the no fallback rule holds across tries.
- **Battery and heat hold local jobs only.** A public job that goes to the cloud passes a held local one.
- **Notifications name the job number only,** since they can show on a locked screen.
- **Projects are stored in the database, not in the folder,** so a cloned repository cannot set its own tier. Their notes
  are left out when a question is more exposed than the project.
- **Asking again keeps the tier** the question had.
- **Embedding model: `nomic-embed-text`.** Measured with `ask search-bench` on 24 questions, 12 of them reworded to share
  few words with the docs. Top six: keywords 18, with nomic 22, with embeddinggemma 22. First place: 8, 10, 10. They tie,
  so the smaller download wins. On the 12 plain questions alone, keywords did one better in the top six.
  With the longer docs of 1.1.0 the top six are 13 for keywords and 20 with nomic.
- **Antigravity** has an official headless command, `agy -p`, in its docs. It is not installed here and open issues
  report that it hangs or prints nothing under another program, so its entry is unverified and off.

# Phase C decisions, 2026-12-25

- **The daemon serves the dashboard,** on 127.0.0.1 only. With the launchd agent, macOS holds the port, so a bookmark
  works while the daemon sleeps.
- **Sign in is a link, not a password.** `ask dashboard` gets a link over the private socket. It works once, for 60
  seconds, and sets the session cookie.
- **No Alpine and no chart library.** The brief named both. About 250 lines of plain JavaScript cover the chat, and the
  server draws the charts as SVG. That leaves one vendored file, htmx, and a policy without inline or evaluated code.
- **Links and images in answers stay plain text.** A file could talk a model into writing a link that carries private
  text to another site when it is loaded or clicked.
- **Approvals can be given in the terminal or on the page,** whichever comes first. The page shows the text, the payload
  and the hash, and the choice counts only for that hash. The command still runs in the terminal that asked.
- **The cost avoided has no default price.** Sources found on 2026-12-25 disagreed about Groq's price and its pricing page
  could not be read, so the account holder enters one with its source.
- **Models can be switched off on the page but not on.** Turning one on needs its limits read first, by hand.

# Phase D decisions, 2026-12-25

- **Hearth is the product name, `ask` stays the short command.** `hearth` does the same. The Python package is still
  `airouter`, and Keychain items are still filed under `ai-router`, because renaming them would only risk the keys.
- **Data moves by renaming the folder,** which is one step on the same disk. It is refused while anything uses the
  database, and nothing is ever moved onto newer data.
- **Shipped settings are neutral.** The account holder's review dates and the Groq switch moved to `~/.config/hearth`, so
  nobody inherits a billing check they did not make.
- **Updates come from a folder or a file on this Mac.** Hearth never downloads itself. A checksum shows that a file
  arrived whole. It does not prove who made it, unless you got the checksum from someone you trust.
- **`init` never installs Ollama** and asks before each download, cloud model and login item.
- **The name `hearth` is taken on PyPI** by another project, seen 2026-12-25. Install from this folder or a release file,
  never with `uv tool install hearth`.

# Version 1.2 decisions, 2026-12-25
- **Paid models are allowed, narrowly.** The account holder chose own API keys with a monthly limit over no paid models.
  Rule 1 in CLAUDE.md changed to match. Everything else in it stays.
- **No subscription logins.** Anthropic does not let other apps offer Claude.ai login or send requests through a plan's
  credentials (https://code.claude.com/docs/en/legal-and-compliance, read 2026-12-25). Hearth takes API keys only.
- **The highest price is set aside first.** Bytes are counted as tokens and the longest allowed answer is assumed, so the
  limit holds without a price estimate. The cost is that a small limit refuses early. OpenAI input is priced at its cache
  write rate, 1.25 times the normal one, since that can apply by itself.
- **No server side fallbacks for Claude.** They can answer with a model outside the allowlist at another price.
- **Mail through the Mac's own apps.** The alternatives were a mail password or a Google sign in, which need secrets and a
  registered app. Apple Mail and Calendar already hold every account.
- **A helper app of its own.** Calendar access needs an app with a stated reason, and the permission should not go to the
  terminal. It is made on the user's Mac with osacompile, so nothing unsigned is downloaded.
- **Rules find, a model writes.** A first version let `qwen3.5:4b` write the brief. It took a meeting called Stand up for an
  order to stand up and invented a lunch break. The brief is now written by rules, so it is instant and cannot invent.
- **Drafts are mailto links.** Hearth needs no code that writes mail, and the person sees the text and address in their own
  mail app before sending.
- **The mail copy has its own file.** It can be read again, so it is not backed up. Reminders cannot, so they are.

# Version 1.3 decisions, 2026-12-25
- **Grok and paid Gemini are allowed.** The account holder asked for both. Rule 1 in CLAUDE.md now names four vendors.
- **Grok 4.7 sets aside its whole context.** xAI says `max_completion_tokens` does not count thinking
  (https://docs.x.ai/developers/rest-api-reference/inference/chat-completions, read 2026-12-25), and no other setting
  limits it. The context of 500,000 tokens does, which is $3.00 at the output price. The other choice was to guess a
  usual amount, but then the monthly limit could be passed.
- **Grok 4.3 never thinks.** It is the one Grok that can turn thinking off, so its price has a real ceiling.
- **xAI's own bill is used.** Each answer carries the exact price. A question it refuses with status 403 counts in full,
  since xAI bills questions that break its rules.
- **Paid Gemini has a key of its own.** Google uses one kind of key for free and paid use. With one shared name, turning
  on billing would have made the free entry charge.
- **The API address is api.grok.com.** xAI's documentation at docs.x.ai now forwards to docs.grok.com and names it.

# Version 1.4 decisions, 2026-12-25
- **Groq keeps its own thinking setting.** Light thinking was built to make it quicker and then measured on the real
  service with ten questions, each asked once both ways. The middle time to the first word was 0.30 s against 0.50 s with
  light thinking on five easy questions, and 0.48 s against 0.62 s on five harder ones. The seven answers that were
  checked against a known result were right both ways. Light thinking used 22 percent fewer output tokens (1,610 against 2,074), but Groq's
  limit of 100 questions a day is reached first.
- **Cloudflare uses light thinking,** because its free allowance counts tokens.
- **Cloudflare ranks just below Groq** until its speed is known. No independent figure was found.
- **Cloudflare gets no file or web text** until it passes the injection evals there.
- **Weak terms are shown before a yes.** Free Gemini and the NVIDIA model on OpenRouter may use text to improve products.
- **An answer length is sent to Cloudflare.** Its model page gives 256 tokens as the default, which cuts answers short.

# Version 1.5 decisions, 2026-12-26
- **Keys and passwords stay on this Mac.** The idea came from [traz](https://github.com/mithilgirish/traz), which hides
  them before it saves anything. The code and patterns here are Hearth's own.
- **The question is moved, not changed.** Hiding the key and sending the rest could still send a part of it, or change
  what was asked. A model on this Mac answers the whole question instead.
- **There is no switch to send it anyway.** A false alarm costs a slower answer, a miss can cost an account.
- **For a task given to another coding tool, only the task text is checked,** not the repository that tool can read.

# Version 1.6 decisions, 2026-12-28
- **Gmail can be read directly.** The account holder chose it, since the Mail app took 0.5 to 3.4 seconds to find each mail.
  Rule 8 in CLAUDE.md changed to match. The Mail app stays the default.
- **An app password, not a Google sign in.** A sign in that reads mail needs an app registered with Google, and a public
  project cannot ship one safely. The cost is that an app password can do more than read. So the code only holds commands
  that read, and the tests use a server that refuses the rest.
- **IMAP with Python's own library.** No new dependency.
- **The address is kept with the password.** Both are in the Keychain, so the settings file names nobody.
- **Turning Gmail off also turns mail off.** A yes to Gmail was not a yes to the Mail app.

# Version 1.7 decisions, 2026-12-28
Measured on an 8 GB Apple silicon Mac with short questions, one to three runs each, so these are rough. Time to the first word:

| Case | Seconds |
|---|---|
| Groq | 0.41 to 0.53 |
| `qwen3.5:4b` already loaded | 0.4 to 0.9 |
| `qwen3.5:4b` not loaded | 4.3 and 6.8 |
| `qwen3.5:4b` not loaded, sent 3 s after the first letter | 2.1 |
| `qwen3.5:2b` not loaded | 3.7 |

Hearth's own part was 13 to 38 ms to start, 23 ms for the Keychain and 0.1 ms to choose a model.
- **Load the model early instead of choosing a smaller one.** Loading was most of the wait. A smaller model that happens to
  be loaded would be quicker too, but the answer would be worse without anyone asking for that.
- **Loading starts with the first letter,** not when the page opens, since the model fills much of 8 GB of memory.
- **No shared connections to Groq.** Reusing one made no difference that could be measured.
- **Still no asking two models at once.** It would use up the free limit twice as fast and send text to more places.

# Version 1.8 decisions, 2026-12-30
- **Code answers before a model does,** but only when the whole question matches and can mean one thing. A wrong answer that
  comes at once is worse than a slow one, so algebra, "24/7", phone numbers and dates like 3/4 go to a model.
- **It is not a tool for models.** No model calls it, and it changes nothing.
- **No currencies.** They need a rate from the internet.
- **These answers are saved in history but never cached,** since the time and date are part of them.
- **Local models read less of a long chat.** Ollama 0.40.26 read the same text again for each question here, also when nothing
  had changed, at about 90 to 180 tokens a second. One run each on an 8 GB Mac short of memory, `qwen3.5:4b`, a one word answer
  after a chat of about 11,500 characters: more than 62 s with all of it, 10.5 s with what is read now.
- **The cost is that a local model can forget** something said earlier that shares no word with the question. The last turn and
  attached files are always kept.
- **Ollama's own cache settings are left alone.** They are not Hearth's, and a cache on disk would hold private text.
- **Exact answers skip loading the rest of Hearth.** In a terminal they were there after 0.04 s, median of 7 runs. Starting any
  other command took 0.22 s, as before.

# Version 1.9 decisions, 2026-12-30
- **Recall uses words, not meaning.** It has to answer while a person types, and an embedding model needs seconds to load on an
  8 GB Mac. `ask docs` and a folder under Sources still use both.
- **Two indexes and not one.** Mail stays in `desk.db`, which is never backed up. A shared index would have copied its words into
  the backups.
- **SQLite's secure delete is on** for the word indexes, so the words of a deleted mail or answer do not stay in the file.
- **On 20 questions about made up data** the right result was first for 18 and in the first three for all 20. The ranking was
  tuned on the same questions, so expect less on others.
- **The model reads less.** For one question about made up mails with long texts, `qwen3.5:4b` got 2,179 characters instead of
  12,897. It answered correctly after 19 s. With the longer text it was not finished after 46 s. One run, on an 8 GB Mac short of memory.
- **New words to ask for sources.** With "cite the [file:line]" the model said that a mail did not hold the answer, though it did.
  The new wording was right on that mail and on a file. Two questions, one run each.
- **Recall is never used by itself.** A plain question does not search your things unless you choose a source. Changed in 1.14
  for earlier chats and notes only. Mail, calendar and files still need a choice.

# Version 1.10 decisions, 2026-12-30
- **macOS reads PDFs and pictures.** PDFKit and Vision are on every supported Mac, so there is no new package and no download. A
  vision model was not used: local models are slow on 8 GB, and a model can make text up.
- **The file is opened in a sandbox,** since a PDF can come from anyone and PDF readers have had many holes. The process has no
  network, cannot write, cannot start programs and cannot read the home folder, other disks or temporary files. Tests try each.
- **Measured on this 8 GB Mac,** on small made up files: a PDF with two pages of text 0.1 s, a screenshot 0.5 s, a scan with 40 pages 5.9 s.
- **What was read right:** white on black, HEIC, a photo on its side, German, French, Spanish and Chinese. Not read: Hindi and Tamil.
- **Limits:** 25 MB, 500 pages, and a minute for scanned pages. The text itself says how many pages were not read.
- **An index leaves pictures out unless asked,** since each takes about half a second and most photos hold no text.
- **The page gets the text back before you send.** You see that it was read, and nothing is kept until you ask.

# Version 1.11 decisions, 2026-12-30
- **Wikipedia and no general search.** It is free, needs no account or key, and names its sources. General search services need an
  account, a key or a card, or forbid programs. The cost is that news and small subjects are often missing.
- **Chosen for each question, never automatic.** Even when it is on, a public question goes there only with `--web` or the choice
  under Sources. A lookup sends the question to one more place, and that is for a person to decide.
- **The model does not search.** Code sends the question and picks the text, so no page and no model can cause a second search.
- **The program does not name itself.** Wikimedia asks programs for a contact and allows 200 requests a minute to those that give
  one, 10 to others (read 2026-12-30). A contact would tell Wikimedia that somebody uses Hearth. Hearth needs one or two a question.
- **Sentences are picked by their rare words.** The first try cut introductions at the end, and lost the answer to 2 of 5 questions
  though both pages held it.
- **Measured with real pages,** one run each, one free cloud model. Eleven general questions: 6 right
  without Wikipedia, 11 with it. Without it the model named a wrong World Cup winner and a former prime minister. The picking was
  tuned on the same questions, so expect less on others. A lookup took 0.6 to 1.6 s.
- **The text is data.** It goes to a model as one JSON string like a file does, only to models that passed the injection evals, and
  square brackets in it are changed, since those name a source.

# Version 1.12 decisions, 2026-12-30
- **The checker works the question out first.** Small models agree with what they are shown. On 13 made up answers `qwen3.5:2b`
  judged 4 right when it was asked whether the answer is right, and 12 when it first had to find its own answer.
- **A check on this Mac uses temperature 0** and at most 600 tokens. With Ollama's default, the same model doubted 3 of 12
  right answers, and agreed when some were asked again. With 0 it doubted none. Two of 52 checks had run on for a minute and a half.
- **Measured with 26 made up answers,** half of them wrong, one run each. Judged correctly: `qwen3.5:2b` 25, 4 s each.
  `qwen3.5:4b` 24, 6 s each. The free model at Groq 25, under 1 s each.
- **Measured with 14 real answers** of `qwen3.5:4b`, checked by `qwen3.5:2b`: both wrong ones were caught, none of the 12 right
  ones was doubted. The setting was chosen on the same answers, so expect less on others.
- **Not sure is a result.** Only a clear last line counts as agreement. Text in the answer that claims to be a verdict does not.
- **The same model at another vendor is not a second one.** Names are compared without the vendor.
- **A verdict moves nothing by itself.** The answer stays, no rating changes, and the check is no part of the conversation. A
  model must not teach the router that another model is bad. What the router learns from is your thumbs and the test questions,
  and how well a model checks is counted apart from how well it answers.
- **It is not saved.** The same check again comes from the cache. After a reload the page does not show it.
- **Never by itself.** It takes a second model in memory and more seconds, and that is for a person to decide.

# Version 1.13 decisions, 2026-12-30
- **An old call instead of a permission.** The usual ways to notice a key in other apps need the Accessibility or Input Monitoring
  permission, and then see every key. `RegisterEventHotKey` reports one combination and nothing else, and needs no permission.
- **So it cannot read what you have selected.** That would need the Accessibility permission. Copy and paste works.
- **A small app, compiled on this Mac.** Apple's own script tools cannot receive this event in a simple way, and a finished
  program in the repository could not be read before it runs. The cost is that Apple's command line tools must be there.
- **It shows the page Hearth already has.** Every check of the dashboard counts here too, and there is no second chat to maintain.
  Its sign in is in memory only. A link to a website opens in your browser, and only when you click it.
- **Control, Command and H by default.** Option with a letter types characters, Command with a letter belongs to the app you are
  in, and Command Space is Spotlight. Those are refused.
- **A hidden page is let go after ten minutes,** so Hearth can go to sleep and the memory is free again.
- **Measured on this 8 GB Mac,** one run each: about 50 MB and no processor time while it waits, about 185 MB with the page
  open. From the key to typing: 0.4 s while Hearth runs, 1.1 s when it was asleep, 1 ms when the page is still there.

# Version 1.14 decisions, 2027-01-01
Earlier chats in new ones. Asked for: an easy start in a new chat or with another model, without sending the whole history.
- **Lines from the chats, and no summary by a model.** A summary costs a local model many seconds, can be wrong, and loses where
  a fact is from. Each line has its date and can be opened.
- **Links and no second copy.** One table says what used, recalled, replaced or pinned what. Order comes from the answers. A plan
  with a table of nodes was dropped, since each node would have been a copy that can go stale or keep a deleted text.
- **A label is read from its source, twice:** when a note is found, and again when the lines are written for one model. So a
  wrong link, an old list or a changed tier cannot carry anything out.
- **Each model gets its own lines.** Before a second model is tried, they are made again within its budget and its rules.
- **On by itself for private questions only.** Those never leave the Mac. For a public question a person decides each time.
- **Not `traz`.** [traz](https://github.com/mithilgirish/traz) keeps a log for coding tools, which the tools write and search
  themselves. Its digest at the start of a session is the habit this borrows. It has no privacy tiers, which Hearth is built on. The
  nearest earlier work found is [TuringAgent](https://github.com/mcasillas17/TuringAgent): kinds of memory that may not leave the
  computer, links to sources, and replaced facts that can be restored.
- **Measured on made up chats,** in `evals/context`, with `ask memory measure`. The settings were chosen on the first set. The
  second and third were written before the first look at them. That look gave 88% and 91%. Then two rules were added with
  the second in view, and one that shortens the lines was checked on all three. Right means that the text a question needs was given to the model:

| | First, 26 questions | Second, 78 | Third, 44 |
|---|---|---|---|
| Nothing but the chat itself | 12% | 13% | 9% |
| Recall, as in `ask find` | 77% | 74% | 80% |
| The lines, without links | 92% | 87% | 84% |
| The lines | 96%, 227 tokens | 94%, 263 tokens | 91%, 209 tokens |
| The whole history | 100% | 100%, 10,991 tokens | 100%, 14,685 tokens |

- **One mark was missed.** At most 5% of general questions were to get a note they do not need. It was 15% on the third set, 3
  of 20: why bread rises, how far the moon is, and if dogs can eat grapes. Chats about baking, the moon and a dog were there.
  Both models still answered the ones they were asked correctly.
- **Real answers,** third set, one run each. `qwen3.5:4b` with the lines: 21 of 24 right, without them 6. `qwen3.5:2b` with them: 38 of 49.
- **traz 0.1.2 on the third set,** run without a network or its optional meaning search. The chats were put in whole, one event for each
  turn. With the steps of its own `ask` it found what 28 of 44 questions need, 64%, with 69 tokens each. Its start digest
  was about 100 tokens more. So it reads less and misses more. This is not what it was made for: there a coding model words the searches
  and can try again, which was not measured.
- **Orders hidden in earlier chats** were tried ten times on each local model. None was followed.
- **The introduction does not say JSON.** With "as a JSON string" in it, `qwen3.5:4b` wrote 4 of 7 answers as JSON. Without it, none.
- **A short reply to something you told is left out** unless it shares a word with the question. `qwen3.5:2b` repeated such
  remarks instead of the fact.
- **Speed.** With 10,000 saved answers the search took 5 ms, and under 11 ms for 95 of 100 questions. With other programs busy on
  the same Mac it was 11 ms and 29 ms. `qwen3.5:4b` began to answer after 1.5 s (median of 24). With the whole history it had not
  begun after 4 minutes, on this 8 GB Mac short of memory. One try.
