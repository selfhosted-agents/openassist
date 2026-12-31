---
last_reviewed: 2026-09-28
---

# The numbers

Every money figure comes from one table, one row per model call and per tool call: nothing estimated, nothing
stored twice.

## cost

One number per call: the tokens it moved times what the model that ran it charges. **A model on this machine
charges nothing, so a local row reads `0.00`**, a correct measurement.

## where it went

The home screen lists the models that ran in the window, biggest spender first, with their call counts.

## cache reuse

`cache_read` is input tokens served from a cache instead of re-billed; `cache_write` is tokens paid to put them
there. **Cache efficiency** on the home screen is the share of input tokens that came from cache. A cache read
bills at a fraction of a fresh token and changes nothing about the answer. A sustained drop with no change in use
means something in the prompt changed.

## overhead, and whose work it was

Calls where the assistant works on your request instead of answering it (compiling an intent, classifying a note,
writing a summary) are marked overhead with what they were for. **A row with no such mark is your work.** The home
screen shows overhead as a share, so the two are never silently added together.

## yesterday's tasks

A count of what finished and what finishing cost, split by whether a person or a schedule started it. A completed
occurrence includes all its attempts: a task that failed twice and succeeded the third time counts once and costs
three times.

## what the ledger cannot tell you

- **Rows written before a column existed stay empty.** Migrations only add, and history is never backfilled with a
  guess.
- **Prices change under you.** What a model charges is configuration, so a rate that moved since a row was recorded
  makes older rows wrong in a way nothing can detect. When a price changes, the table of rates is the whole edit.
