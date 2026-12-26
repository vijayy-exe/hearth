# The assistant

The Today page reads Mail, Calendar and Reminders on this Mac and works out what matters. It is off until you connect
it. `ask today` shows the same in a terminal. "See a sample day" on the page shows it with made up people first.

## Connect
Press Connect on the Today page, or run `ask assistant connect`. macOS then asks you about each app. It works with any
account that is set up in Apple Mail and Apple Calendar, such as iCloud, Gmail or Outlook. Hearth never sees a password.

## What you get
| Part | How it is found |
|---|---|
| Brief | A few sentences, written by rules from the facts below |
| Needs you | Mail from a person that asks something, names a date or was flagged, and that you have not answered. Each one says why |
| Promises and deadlines | Sentences with a date, from others and from you, quoted word for word |
| Waiting on others | Questions you sent more than three days ago without an answer |
| Schedule | Events, clashes, free time from 9:00 to 18:00, and mail to read before a meeting |
| Suspicious mail | A reply address at another domain, or a name that shows a different address |
| Reminders | Written as you say them: "call Ravi tomorrow 5pm", "water the plants every Monday 8am" |
| Reply drafts | A model on this Mac writes the text. You edit it, and it opens in your own mail app |
| Questions | In Chat, choose "mail and calendar" under Sources. The answer names its sources |

## What it cannot do
- It has no code to send, change or delete mail, events or Apple reminders. A draft is a link that opens your mail app.
- No cloud model sees any of it. These requests are always private, also when a local model fails.
- The rules read English. Mail in other languages is still found by flags and question marks.
- The rules can miss a request or list one that needs nothing. Press "Not needed" to hide a mail.
- Dates such as 3/4 are ignored, since they can mean two days.
- The Mail app must be open for new mail to be seen.
- A mail that passes the suspicious check can still be a trick.

## How it reads
Hearth makes a small app, Hearth Assistant, on your Mac from `src/airouter/assistant/helper.js`. The permission belongs
to that app and not to your terminal. You can take it back in System Settings, Privacy & Security. The app writes what
it read to a file in a folder only you can open, and Hearth deletes that file at once.

The copy Hearth keeps is `desk.db`: 14 days of inbox and sent mail, at most 80 of each and 4,000 characters of a mail,
events up to two weeks ahead, and open reminders. It is encrypted when the main database is. It is never backed up or
exported. `ask assistant off` deletes it.

Settings are under `[assistant]` in `policy.toml` and on the Settings page.

## Tested, and not tested
The rules, the page and the helper's code were tested with made up data. The helper app was built, signed and started on
macOS 26.7 without permission, and answered that it had none. The first real
connection, on 2026-12-26, crashed before it reached Mail. That is fixed in 1.4.3 and covered by a test in a real app.
With 1.4.3 a real inbox with several hundred recent mails was read, but only three of them came through, and one had no
text. Mail needed about a minute to search the inbox, and one text used up the rest of the time. Taking
mails one by one, in 1.4.5, was too slow as well, at 1.5 to 3.5 seconds each. 1.5.1
asked for 80 in one request, which made Mail hang. 1.5.2 looks up only new mails, keeps each one at once and goes on where
it stopped. That is tested with a made up inbox of 3,000 mails, and a full read of that real inbox is not confirmed yet.
