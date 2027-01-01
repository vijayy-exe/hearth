# Roadmap for version 2

Written 2026-12-30. One phase at a time: tests first, measured before and after, then pushed.

## Aim
The fastest private way to get a right answer on one Mac. Small local models know less than the largest cloud models, and
no design changes that. Hearth can win on other things: it answers at once when no model is needed, it knows your own
mail, files and past answers, it keeps them on the Mac, and it shows its reasons.

## What was measured
On an 8 GB Apple silicon Mac that was short of memory, with `qwen3.5:4b`, one run each, so these are rough:

| Case | Result |
|---|---|
| Reading text before the first word | about 90 to 180 tokens a second |
| The same question sent twice | read again from the start, nothing was reused |
| First answer while memory was full | 70 seconds |
| About 2,000 tokens of earlier chat while memory was full | not finished after 2 minutes |

So the way to more speed is less work for the model, not a larger model.

## The four lanes
```
question
  1. Instant   code answers, no model: sums, units, dates, time zones
  2. Recall    one index over chats, notes, mail, calendar, reminders and files, shown before a model writes
  3. Model     the router as it is, with less to read
  4. Deep      only when asked: think first, long read, a second model that checks the first
```
Each question takes the first lane that is certain to be right. A lane that is not certain passes it on. Privacy tiers,
billing rules and approvals stay above all four, and no model gets tools.

## Phases
1. **Instant answers and shorter reading.** Lane 1. For local models, the newest turns and the earlier ones that matter to the
   question instead of the whole conversation. A health check that says when memory is short. Built in 1.8.0
2. **Recall.** One search box and one command over everything Hearth holds, with links to the source, also as a source in Chat.
   Built in 1.9.0
3. **Files as people have them.** PDFs, scans and screenshots, read on this Mac with what macOS already has.
   Built in 1.10.0
4. **Facts from the web, only for public questions.** Off until a person turns it on, since it sends the question to one
   more place. Pages count as untrusted text, and every fact names its page. Built in 1.11.0
5. **Better answers.** A second model checks the first on request, a larger set of test questions, and routing that learns from them.
   Built in 1.12.0
6. **Always at hand.** A shortcut from any app and a menu bar item. It turned out to need no macOS permission.
   It adds a login item, so it asks first. Built in 1.13.0
7. **Earlier chats in new ones.** A few fitting lines from saved chats instead of the whole history, for a new chat or another
   model. Chosen with words and links, without a model, and shown under the answer. Built in 1.14.0

## Left out
Larger local models by default, asking several models each time, answers reused for questions that only look alike, models that
run commands, and anything that sends private text away. The reasons are in `DECISIONS.md`.
