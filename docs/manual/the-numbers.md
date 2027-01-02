---
last_reviewed: 2027-01-02
---

# The numbers

Every money figure comes from one table, one row per model call and per tool call: nothing estimated, nothing stored
twice. They are on **Activity > Usage**; one answer's own figures are under its **Details**.

## cost

One number per call: the tokens it moved times the price book's price for the model that ran it. **A model on this
machine says `local`**, a correct measurement: the hardware is yours. **An endpoint you declared free, such as a router,
says `not priced`** and adds nothing to any total, since no price was measured. When the price book is old, Usage says
how old: its prices may be out of date.

## where it went

Usage lists this week's cost by model and by the agent that spent it, and what each task cost. Connectors show calls, failures and tokens sent back, with no price. A
connector's calls may be free, yet its tool results are fed back to the model, so a chatty one costs tokens; that
token figure is an estimate.

## cache reuse

`cache_read` is input tokens served from a cache instead of re-billed; `cache_write` is tokens paid to put them
there. **Prompt cache hits** on Usage, and "% cached" beside each agent, is the share of the input that came from
cache. A cache read bills at a fraction of a fresh token and changes nothing about the answer. A sustained drop with
no change in use means something in the prompt changed.

## overhead, and whose work it was

Calls where the assistant works on your request instead of answering it (compiling an intent, classifying a note,
writing a summary) are marked overhead, with what they were for, in the answer's Details. **A row with no such mark
is your work.** An agent's total on Usage counts both.

## what the ledger cannot tell you

- **Rows written before a column existed stay empty.** Migrations only add, and history is never backfilled with a
  guess.
- **Prices change under you.** What a model charges is configuration, so a rate that moved since a row was recorded
  makes older rows wrong in a way nothing can detect. When a price changes, the table of rates is the whole edit.
