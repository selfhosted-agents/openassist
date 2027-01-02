---
last_reviewed: 2027-01-02
---

# Activity

What it did for you, and what you allowed: one screen under Advanced, with a status line and seven tabs. Each tab is an
address, so a refresh or a link lands on the same rows, and rows arrive live.

## the status line

Above the tabs: **Idle** or **Working: …** with a **Watch** link to the running chat, then four figures:
**waiting on you**, **calls allowed today**, **refused** and **spent**. The calls figure counts the tool calls from your
chats and tasks that the safety check let through, the ones listed under Tool calls; the product's own background reads
are not in it.

## tool calls

One row per call, newest first, from the gateway's own record: the time, the call and its connector, the rule that
decided it in a few words ("Allowed · searched memory", "You allowed it once"), the host it reached and a tag:
**Allowed**, **Asked**, **Approved**, **Denied**, **Refused** or **Off**. A tap opens the call's sheet: the verdict, the rule
whole, where it ran and the way on to the turn.

- **All**, **Asked you** and **Refused, off or blocked** narrow the list; the connector picker narrows it to one.
- **Show background reads** adds the product's own reads, a room starting or a state check; the line under the list
  counts what is held back.
- A change you made to a connector's switch stands among the calls it changed.

## chats and runs

Every turn and task run, failed ones included. Two tiles, **Runs** and **Today's cost**, then the chips **runs** and
**errors**, and one row each: when, what, result, cost. A row opens its turn in Chat; **Details** shows the system's own
names. A task's **Runs** button lands on that task's rows.

## full record

Every call as a sentence ("You approved it, once"), the product's own reads included. The card on top is the daily
check of the decision ledger's hash chain: **Record checked, nothing altered**, **Record not checked yet**, or **Record
altered** with where it no longer matches. It is as old as its last run, and it says when. Filter by connector, verdict
or who made the call; **Export CSV** downloads the calls, without their arguments.

## keys

The access log of every read and write of a key or token, by name, never a value. To add, replace or forget one, open
**Settings > Safety > Vault**. What each key may do: [Connectors](plugins.md).

## permissions

Everything you allowed that still stands: a call allowed for a task, a private mark allowed in a chat (until Start
clean) and each model address you allowed, with **Revoke** (an address asks first, since it drops the key too). An
"Allow once" is spent, so it is in Tool calls instead.

## usage

**Today** against the daily cap (the cap field saves without a button), the last seven days, **prompt cache hits** and the
median cost per task; then the last 14 days as bars, cost by model this week, and the cost of each task. Connectors
show calls, failures and tokens sent back to the model, not money. Read [the numbers](the-numbers.md) before judging a low total.

## nightly check

A read-only agent reads last night's logs and ledger and files what looks wrong, critical first. **Run now** asks for a
run; it acts on nothing, and a finding's button is a link to the page that fixes it.

## when it looks wrong

- **A chat failed and Tool calls has nothing**: a run that made no tool call is in Chats and runs only.
- **A cost reads "local" or "not priced"**: a model on this machine says local; an endpoint you declared free says not
  priced and adds nothing to the totals.
- **A call refused that you expected to ask**: the row's rule says why; **Settings > Privacy and asking** changes it.
- **The Record card says it has not run**: the check runs once a day; it has not yet.
