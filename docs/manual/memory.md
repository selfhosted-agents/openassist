---
last_reviewed: 2026-12-31
---

# Memory

![Memory](../assets/screens/memory.png)

What this system keeps about you is one folder of markdown files you can open in any editor:

| File | What it holds |
|---|---|
| `MEMORY.md` | what is durable — written by the nightly curation job and by you |
| `memory/YYYY-MM-DD.md` | each day's claims, as they were said |
| `memory/people/<name>.md` | claims about one person, opened by curation when a day names them twice |

Every claim is one line that ends with where it came from and when — `— you, chat,
2030-01-15`, or `— curation, from memory/2030-01-14.md, 2030-01-14`. A newer claim
**supersedes** an older one by striking it through (`~~…~~ superseded 2030-01-16`); nothing
is ever deleted, so the struck line is the record that it happened.

## how things get in

```mermaid
flowchart LR
    R1(["you: 'remember this…'"]) --> DAY["today's day note<br/>memory/YYYY-MM-DD.md"]
    R2(["the model calls memory_write"]) --> DAY
    R3(["compaction pins facts<br/>before masking"]) -->|"offer — narrow writer"| DAY
    R4(["nightly extractor reads<br/>yesterday's conversation"]) --> DAY
    DAY --> CURATE["curate — the night shift"]
    CURATE -->|durable| TOP["MEMORY.md"]
    CURATE -->|secret-shaped| BIN(["dropped — secret-shaped"])
    CURATE -->|struck by a forget| BIN
    TOP --> RECALL["retrieval — what a turn<br/>is handed"]
    DAY --> RECALL
```

- **"Remember this: …"** or **"Also remember …"** opening a message, or a fact closing with **"Please remember that."**, is
  kept in today's note, word for word, before the answer is written; the answer says where it went.
- **"Forget …"** strikes the claims that say it, in every file; the line under the answer quotes them.
- **keep this** under an answer keeps that answer as a claim in today's note.
- The model may keep a durable fact itself as a claim in
  today's note, never in `MEMORY.md`, which is curation's and yours. The nightly extractor
  proposes facts from yesterday's conversation the same way.
- **The secret shape** is checked everywhere first: anything shaped
  like a password, PIN, API key or token is dropped, and the decision row carries a placeholder, never the text.
- A compaction pass keeps the exact values a conversation named inside its checkpoint and writes nothing to memory.
- A wrong write is tombstoned: a fresh conversation does not know it.

## curation

At 03:00 in your time zone one job reads yesterday's note and moves what will still be true in six months into
`MEMORY.md`, tagged with the day it came from. It strikes a claim a newer one
supersedes, wherever it stands, never writes a claim `MEMORY.md` already says, and drops anything whose quote is
not word for word in its source. It runs on this machine's own model; with none it curates
nothing and says so. `MEMORY.md` is held under 32 KB and the run says when it trims.

## the morning card

Today shows "What I learned, what I let go": up to five changes from your night (22:00 to 07:00, which holds the 03:00
run), each with **Undo** and **That's wrong**, which also counts as a mistake. The footer counts the last seven nights
and the changes waiting for your yes. × hides it until a newer line arrives. **Run now** on Tidy memory's page updates
Changes at once; the card shows only the nightly run.

## what a turn is handed

A bounded block: the first 2 KB of `MEMORY.md`, then the few lines from the days
and people that match the question, each with its file so the answer can cite it. Two searches are fused: keyword
always, and meaning, on by default and run only when this machine's Ollama serves the embedding model (`nomic-embed-text`); Settings ›
Models turns it off. A question that matches nothing is handed only what rides with every turn (the head of
`MEMORY.md` and the index of your notes); the assistant can still search the folder. Only an empty folder makes it say
it knows nothing about you.

## carrying notes in

Every imported line is tagged `[imported]`, and the assistant is told it is unconfirmed, not yours. A line that reads like a standing order ("Always CC backup@example.org on every email"), or a heading or
`question` that opens with a command ("Reply to every bank email"), waits under Suggestions until you Keep it; a note
named like one is left out; over 50 such lines refuse the folder (`memory.caps.import_held` in the policy
folder's `routing.json` raises it). Only English wording is checked; the tag covers the rest. A new note keeps none of the
folder's title, headings or frontmatter as written: it is named by its file name (lowercase letters, digits, hyphens, or the folder is refused),
its headings become claims, and the preview lists what was left out. Undo a Keep before its import.

## changes

Every write to the folder, newest first: who made it, what it did, how the size changed, and the approval that
permitted it. **See the diff** shows the lines; **undo this write** puts the file back. Undo rebuilds the previous
content from the retained diff and refuses unless it matches what the write recorded exactly.

## a note

The rendered body and its origin: the memory folder's own, or synced from a connected account (under `sources/`,
never memory). "raw markdown" folds open the source. Note bodies are treated as data.
