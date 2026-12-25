# How routing works

You ask a question. Hearth picks one model for it. Rules come first, scores second. `ask why` shows both for the last
answer, and `ask "question" --why` shows them without asking.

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
| evals | from -1.5 to 0.5, after three cases of that kind |
| thumbs | from -1 to 1 |
| latency | up to -1.5 |
| quota | up to -2 as the free limit runs out |
| project | +3 for a model the project prefers |

For public questions, cloud models go before local ones. Change that in Settings, or with `public_order`.

## 4. If a model fails
Hearth tries at most two others in the same tier, and only if no text has arrived yet. After that it stops and says so,
so that you never get half of one answer and half of another.
