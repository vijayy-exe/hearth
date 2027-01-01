# Changelog

Versions follow semantic versioning. Dates are the day the work was finished.

## 1.14.0, 2027-01-01

Added
- Earlier chats in new ones. A new chat, or another model, gets a few dated lines from your saved chats and notes that fit the
  question, instead of the whole history. They are chosen on this Mac with words and links, without a model
- Under each answer: what was used, when it is from, and how many notes were held back. Answer again without one, pin one, or
  say that a newer one replaced it. `ask why` shows the same
- `ask memory`, with `on`, `off`, `pin`, `unpin`, `replaced`, `restore`, `rebuild` and `measure`. For one question: `--memory` and `--no-memory`
- Delete one whole conversation: a button in Chat, or `ask forget NUMBER`

Changed
- On by default for private questions, for models on this Mac only. A public question uses earlier chats only if you choose it
  for that question, and then only public ones. A project keeps to itself
- A saved note joins private questions that it fits. Before, notes were used only with `--notes`

Fixed
- A long chat on the page lost its first messages, since only the newest turns were read again. Now all turns are, and what
  fits the question is picked from them
- A file too long for a local model was left out without a word. Now its beginning and the fitting parts are kept, and the
  text says that it was shortened

Known limits
- It looks for words, not meaning. A question in other words than the earlier chat can miss it
- A general question can get a note it does not need, 3 of 20 in the test. See `docs/DECISIONS.md`
- A small model can misread a note that it was given

## 1.13.0, 2026-12-30

Added
- A shortcut that opens Hearth from any app, and a menu bar item. Off until you run `ask menu on`. Control, Command and H then
  open a small window with the chat. Return sends, Esc closes, and the app you were in has the focus again
- Another key: `ask menu on --key option+space`. Keys that other apps need, such as Command C, are refused
- It needs no permission. macOS tells it about that one key only, never what you type elsewhere
- `ask menu off` leaves nothing behind, and `ask uninstall` removes it too

Known limits
- It is compiled on your Mac, so it needs Apple's free command line tools. `ask menu on` says so if they are missing
- Letters are taken by their place on a US keyboard

## 1.12.0, 2026-12-30

Added
- A second opinion: another model works the question out itself, then says whether it agrees with the answer. Press Check under
  an answer in Chat, or use `ask check`, `ask "QUESTION" --check`, or `/check` in a terminal chat. It happens only when you ask
- It stays in the privacy tier of the answer. A private answer is checked by a model on this Mac. A paid model checks only when
  you name it
- 26 made up answers to check, half of them wrong, in `evals/check.toml`. `ask eval --suite check` measures how well each of your
  models checks, and the better one is then asked first

Known limits
- Two models can make the same mistake, and a right answer can be doubted. It is a second opinion, not a proof
- A verdict that is unclear counts as not sure, never as agreement

## 1.11.1, 2026-12-30

Fixed
- `ask index` and `ask docs --search` work while Ollama is closed, by words alone. Before, `ask index` said that it failed
  although the words were indexed

## 1.11.0, 2026-12-30

Added
- Facts from Wikipedia for public questions. Off until you run `ask web on` or turn it on in Settings. Then use
  `ask "QUESTION" --public --web`, `/web QUESTION` in a public terminal chat, or Wikipedia under Sources in Chat. The answer
  names its pages and links to them. No account or key is needed
- It is used only when you choose it for a question. Only that question goes out. Private and internal questions are refused,
  and so is a question with a password or key anywhere in it

Fixed
- On the dashboard, asking a public question again could have been combined with your mail or files by a changed request. The
  page itself never sent that. The tier of the first question is now checked too

Known limits
- Tables and fact boxes on a Wikipedia page are not read, only its text
- Only the question is searched for, so a follow up such as "and how old is it?" has to name what it is about
- Wikipedia allows about 10 requests a minute to a program that does not say who runs it, and a question needs one or two

## 1.10.0, 2026-12-30

Added
- PDFs, scans, photos and screenshots: attach, drop or paste them in Chat, give them with `-f`, or index a folder. macOS
  reads the text on this Mac, and nothing is downloaded or sent for it. A source is named by its page: "bill.pdf, page 2"
- `ask index FOLDER --pictures` also reads the text in pictures. Without it they are only counted
- Each such file is opened by a process of its own, with no network and no way to read, write or start anything else

Known limits
- In a test, Hindi and Tamil in a picture were not read. In a PDF with real text they should be, which was not tested
- A PDF with a password is refused, with a word on what to do

## 1.9.0, 2026-12-30

Added
- Recall: one search over chats, mail, calendar, reminders, notes and indexed files. On the Search page it finds while you
  type. In a terminal it is `ask find WORDS`. It needs no model and stays on this Mac
- A name of a day counts: "what do I have tomorrow", "mail from yesterday"
- "Everything here" under Sources in Chat, and `ask find WORDS --ask`: a model on this Mac answers from what is found

Changed
- Questions about mail and calendar give the model only the parts that matter, at most about 6,000 characters instead of
  15,000, and its answer names the mail or the event it is from
- Mail that did not change is no longer written again at each refresh

## 1.8.0, 2026-12-30

Added
- Exact answers without a model for sums, percentages, units, dates and times in other cities. In a terminal the answer is
  there after 0.04 s. Only a whole question that can mean one thing counts, the rest goes to a model as before. Turn it
  off with `instant = false` in policy.toml
- `ask doctor` says when this Mac is short of memory, the main reason for slow answers on 8 GB
- The plan for version 2, in `docs/ROADMAP_V2.md`

Changed
- In a long chat, models on this Mac read the last turn, attached files and the turns that match the question, instead of
  up to 12,000 characters each time. On an 8 GB Mac short of memory the next answer took 10.5 s instead of more than 62 s

## 1.7.1, 2026-12-29

Fixed
- With Gmail read directly, a busy inbox was read only for its newest 300 mails, and nothing said so. It is now up to 1,000

## 1.7.0, 2026-12-28

Changed
- The local model loads when you begin to type, or when `ask chat` opens, so it is ready when you send. On an 8 GB Mac the
  first word came after 0.4 to 0.6 s then, instead of 4.3 to 6.8 s. Only the tier and model are sent for this, never your text. Turn it off with
  `warm = false` in policy.toml
- A free cloud model that has not begun after 10 seconds is left for the next one, and rests for a minute. It was 60 seconds
- A network that does not answer costs 3 seconds once, and not for each question

## 1.6.0, 2026-12-28

Added
- `ask gmail on` reads mail straight from Gmail, without the Mail app. It is off until you turn it on. It needs an app
  password from your Google account, which is kept in the Keychain. Hearth only reads, and `ask gmail off` deletes the
  password and the copy of the mail
- Up to 300 mails each of inbox and sent mail that way. After the first read only new mails are fetched

## 1.5.2, 2026-12-26

Changed
- The Today page no longer waits for Mail. It says how many mails were found so far, and shows them while the rest is read
- Mails that Hearth knows are refreshed by their id, which is quick. Only new ones are looked up, and a read that runs out of
  time goes on where it stopped

Fixed
- Asking Mail for 80 mails in one request, new in 1.5.1, made it hang on a real inbox. That is gone again
- After an update the page said that macOS had not allowed the calendar. It now says to press Read again

## 1.5.1, 2026-12-26

Fixed
- A big inbox still gave only a few mails. Mail takes seconds to find each mail by its place, so taking them one by one ran
  out of time, and then the ones already found were dropped. Hearth now asks once for the newest 80 and keeps what it finds

## 1.5.0, 2026-12-26

Added
- A question that holds what looks like a key or password is never sent to a cloud model, free or paid. A model on this
  Mac answers it instead. This covers the question, files, notes and earlier turns, and tasks for other coding tools

## 1.4.5, 2026-12-26

Fixed
- Only a few mails of a big inbox were read, or none. Hearth asked Mail to search the whole inbox by date, which took 56
  seconds in one read and over 86 in the next. It now takes the newest mails one by one and stops at the old ones
- A read that stops early keeps what it got and what was there before, and the missing texts follow two minutes later
- A mail that Hearth had no time to ask for no longer counts as one that failed

## 1.4.4, 2026-12-26

Fixed
- A mail that the Mail app was slow to hand over stayed without its text for good. It is now asked for up to three times
- One such mail no longer holds up the whole page. Sender, subject and date of every mail are read first, then the texts

## 1.4.3, 2026-12-26

Fixed
- Connecting Mail and Calendar crashed as soon as Reminders were read, so nothing was ever shown
- After you allowed an app, Hearth waited two more minutes before it went on
- A failed read was tried again about every 20 seconds and said nothing. It now waits, and the Today page says what failed
- One part that fails or is slow no longer loses the others
- Read again can ask macOS for permission. An update to the helper resets that permission
- Sample mail no longer offers a link to an original that does not exist

## 1.4.2, 2026-12-26

Fixed
- The browser tab kept showing the old logo after an update

## 1.4.1, 2026-12-26

Changed
- A new logo: an H whose bar is a glowing ember. In the dashboard it follows the light or dark theme

## 1.4.0, 2026-12-25

Added
- Cloudflare Workers AI as a free backup for Groq, with the same open model. It ships switched off
- `ask cloud` lists the free cloud models and turns one on. The Models page has a button that copies the command
- `effort` in allowlist.toml sets how long a free model thinks. Text from files and pages keeps the vendor's setting

Fixed
- `ask doctor`, setup and uninstall now know the Cloudflare Account ID, not only the token
- A new field in allowlist.toml no longer moves the comment beside the model's id

## 1.3.0, 2026-12-25

Added
- Grok and paid Gemini with your own API key, off by default and under the same monthly limit as Claude and OpenAI
- What to know before turning a paid model on, in the terminal and on the Models page

Changed
- Paid models may think for up to five minutes without sending text. Before, the wait ended after one

## 1.2.1, 2026-12-25

Added
- Claude and OpenAI on the Models page, with prices, key, spending and a command to turn each one on. Before, they
  showed only after the first one was turned on in a terminal

## 1.2.0, 2026-12-25

Added
- Today page and `ask today`: a brief, mail that needs an answer, promises, deadlines, clashes, free time and reminders
- `ask assistant` connects Mail, Calendar and Reminders on this Mac, read only
- Reply drafts by a local model, which open in your own mail app
- Reminders in plain words, with repeats, a notification and a calendar file
- Questions about mail and calendar in Chat
- Claude and OpenAI with your own API key, off by default, with a monthly limit: `ask paid`
- `⌘K` to find a page, ask or add a reminder

Changed
- New look for the whole dashboard, light and dark. It opens on Today
- `--model` takes short names such as claude, gpt or qwen3.5:4b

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
