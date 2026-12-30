---
last_reviewed: 2026-09-30
---

# Activity (History)

The History screen, under Advanced: what this machine did and what it cost. Three numbers at the top, filter chips,
and one row per thing that happened, newest first, arriving live (`● live` says whether the stream is open). A row
opens its turn in Chat; a turn in a conversation opens the whole conversation.

## the three numbers

- **the honest number**: how many runs the room started, not what a screen showed.
- **shown, never checked**: tool results the model saw and nothing verified. A tool's output is the least
  trustworthy string on the screen, and the tile says so.
- **today's cost**: what today's calls cost on their endpoints. A day on a local model reads $0.00, a correct
  measurement: the hardware is yours.

## the filters

`all`, `decisions`, `spends`, `errors`, and a task chip when you came from a job card (`/activity/task/<name>`),
kept until you clear it. The plugin picker narrows the page to the gateway's decisions on one plugin's tools
(`/activity/plugin/<name>`); a removed plugin keeps its calls here. Every filter is a path you can refresh or send.
The page shows the newest 100 rows; the footer names the total.

## the rows

time · kind · model or tool · verdict · cost.

- **turn**: a chat turn or a terminal command, the prompt as typed.
- **job**: a scheduled task. The origin column tells "you asked" from "this happened at 3am".
- **tool**: a tool call with the gate's verdict: allowed, refused, or no gate decision.
- **held / you**: an approval the gateway parked, waiting on a human.

Verdicts: **answered** (it ran; a thin answer may carry the `constrained` flag, since a denied tool call does not
fail a run), **held · waiting on you** (it waited instead of deciding), **refused** (the reason is the rule),
**blocked** (a job that could not reach a local model; the reason is on the row).

Each run's row says "stayed on this machine" or "left this machine". Most of the ledger records no destination, so
the page invents none.

## inside a run

A row opens the turn in Chat, where the inspector holds the trace: prompt, model calls, thinking, tool calls, the
answer (`GET /runs/{trace_id}/trace`). The header restates the route (the rules that fired, in order), the router's
sentence for why, adapter and model, origin, start time and status, with a denied or held call spelled out.

**compiled spec** (folded) holds your words as the model received them (nothing rewrites them) and, for a plan,
its steps. **memory handed to this run** is the note text injected, if any.

## the ledger rows

One row per model and tool call, from `/events`: events, value at market, paid, tokens in, cache read. `value` is
what the call would cost at published API rates; `paid` is what it cost (a local model reads $0.00). Read
[the numbers](the-numbers.md) before judging a low total.

## when it looks wrong

- **A run says `ok` but the answer is thin**: check for the `constrained` flag.
- **value is $0.00 on a real run**: the pricebook has no market price for that local model, or the run made no
  model call.
- **"No such run"**: the trace id is from another database or instance; each instance keeps its own ledger.
- **A ledger total disagrees with the home screen**: expected; the event table totals every row ever and home the
  current month. Filtered to one run they must agree exactly; if not, report it.
