# The assistant

The Today page reads Mail, Calendar and Reminders on this Mac and works out what matters. It is off until you connect
it. `ask today` shows the same in a terminal. "See a sample day" on the page shows it with made up people first.

## Connect
Press Connect on the Today page, or run `ask assistant connect`. macOS then asks you about each app. It works with any
account that is set up in Apple Mail and Apple Calendar, such as iCloud, Gmail or Outlook. Hearth sees no password this way.

## Gmail without the Mail app
The Mail app can take seconds to find each mail. `ask gmail on` reads Gmail directly instead, and the Mail app can stay
closed. Calendar and reminders still come from this Mac.

1. Turn on 2-Step Verification in your Google account, if it is off.
2. Make an app password at https://myaccount.google.com/apppasswords. Some work and school accounts do not allow it.
3. Run `ask gmail on` in a terminal and type the address and the app password there.

An app password opens all of your mail, also to send, so treat it like a key. Hearth keeps it in the Keychain and has code
only to read. `ask gmail off` deletes it on this Mac. Revoke it at Google as well.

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
| Questions | In Chat, choose "mail and calendar" or "everything here" under Sources. The answer names its sources |
| Search | The Search page finds mail, events and reminders beside chats, notes and files, while you type |

## What it cannot do
- It has no code to send, change or delete mail, events or Apple reminders. A draft is a link that opens your mail app.
- No cloud model sees any of it. These requests are always private, also when a local model fails.
- The rules read English. Mail in other languages is still found by flags and question marks.
- The rules can miss a request or list one that needs nothing. Press "Not needed" to hide a mail.
- Dates such as 3/4 are ignored, since they can mean two days.
- The Mail app must be open for new mail to be seen, unless Gmail is read directly.
- A mail that passes the suspicious check can still be a trick.

## How it reads
Hearth makes a small app, Hearth Assistant, on your Mac from `src/airouter/assistant/helper.js`. The permission belongs
to that app and not to your terminal. You can take it back in System Settings, Privacy & Security. The app writes what
it read to a file in a folder only you can open, and Hearth deletes that file at once.

The copy Hearth keeps is `desk.db`: 14 days of inbox and sent mail, at most 80 of each, or the newest 1,000 with Gmail read directly, and 4,000 characters of a mail,
events up to two weeks ahead, and open reminders. It is encrypted when the main database is. It is never backed up or
exported. `ask assistant off` deletes it.

Settings are under `[assistant]` in `policy.toml` and on the Settings page.

With Gmail, `gmail.py` opens one connection each for inbox and sent mail to imap.gmail.com, checked with the Mac's
certificates. Mailboxes are opened read only and no mail is marked as read. The first 64,000 bytes of a mail are fetched, so
attachments are mostly left out, and pictures and links in a mail are never loaded. After a refused password Hearth does
not try again until you ask it to, since many wrong tries can lock an account.

## Tested, and not tested
Gmail reading was tested against a made up server that refuses every command that does not read, with dropped connections,
wrong passwords and hostile mails. On 2026-12-29 a real account was connected. The first read took 17 seconds for 300
mails, and the list was there after 3.6. The next read took 3.0. That inbox had more than 300 mails in the 14 days, and versions before
1.7.1 left out all but the newest 300. The link to open a mail in Gmail opened the right one there.

The rules, the page and the helper's code were tested with made up data. The helper app was built, signed and started on
macOS 26.7 without permission, and answered that it had none. The first real
connection, on 2026-12-26, crashed before it reached Mail. That is fixed in 1.4.3 and covered by a test in a real app.
With 1.4.3 a real inbox with several hundred recent mails was read, but only three of them came through, and one had no
text. Mail needed about a minute to search the inbox, and one text used up the rest of the time. Taking
mails one by one, in 1.4.5, was too slow as well, at 1.5 to 3.5 seconds each. 1.5.1
asked for 80 in one request, which made Mail hang. 1.5.2 looks up only new mails, keeps each one at once and goes on where
it stopped. That is tested with a made up inbox of 3,000 mails, and a full read of that real inbox is not confirmed yet.
