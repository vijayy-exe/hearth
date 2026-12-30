# How routing works

You ask a question. Hearth picks one model for it. Rules come first, scores second. `ask why` shows both for the last
answer, and `ask "question" --why` shows them without asking.

## 0. Some questions need no model
Sums, percentages, units, dates and times in other cities are worked out by code, at once and on this Mac: "18% of 2400",
"5 miles in km", "days until 14 January", "time in Tokyo". Only a whole question that can mean one thing counts. "24/7",
"3/4/2027" and "2x + 3" go to a model. So does a question with a file, or one where you chose a model or "Think first".
Turn this off with `instant = false` in `policy.toml`.

## 1. The tier says where your text may go
| Tier | Who may answer |
|---|---|
| private, the default | Models on this Mac |
| internal | This Mac, and cloud models whose no train policy a person checked in the last 90 days. None today |
| public | Also the free cloud models you turned on |

A question never changes tier by itself, also not when a model fails.

## 2. Rules remove models
A model is out if it is not in the allowlist, is off, has a review older than 30 days, is resting after an error, cannot
take that much text, or is a cloud model whose billing check is overdue. A question about a file also removes models
that failed the injection tests, except for plain summaries.

Paid models have one more rule. They are left out unless you name one, and then only for a public question whose highest
possible price fits in what is left of your monthly limit. If it fails, nothing else answers in its place.

## 3. The score orders the rest
| Part | Effect |
|---|---|
| quality | 1 to 4, from the allowlist |
| evals | from -1.5 to 0.5, after three cases of that kind. Checking an answer is a kind of its own |
| thumbs | from -1 to 1 |
| latency | up to -1.5 |
| quota | up to -2 as the free limit runs out |
| project | +3 for a model the project prefers |

For public questions, cloud models go before local ones. Change that in Settings, or with `public_order`.

## What a local model reads in a long chat
A model on this Mac reads the earlier turns again for each question. So it gets the last turn, turns with an attached file,
then earlier turns that share words with the question, then the newest others, up to about 4,000 characters. The saved
conversation stays whole. Cloud models get up to 12,000 characters. If a local model has forgotten something, name it in
your question.

## 4. If a model fails
Hearth tries at most two others in the same tier, and only if no text has arrived yet. After that it stops and says so,
so that you never get half of one answer and half of another.
