---
last_reviewed: 2026-12-28
---

# Start here

What the screens are and the ideas they share, before you read a page for one of them. OpenAssist is a personal
assistant on your own machine. You chat with it; it reads the files and accounts you
connect, searches the web and remembers what you tell it. Every model and tool call leaves a record you can read,
and it asks before anything it cannot undo, such as sending a message or writing a file.

The [manual index](README.md) lists a page per screen. If a screen and a page disagree, the screen wins.

## The screens

The left rail lists Today, Chat, Memory, Connectors and Settings, Advanced at its foot; Tasks and Spaces join once used. On a phone the tab bar holds
Today, Chat, Activity and Memory, and More holds the rest.

**Today** — your day: what is on, what is waiting for you, and what the night's tasks left for you
to approve.

**Chat** — the conversation. Each answer carries a line (model, seconds, tokens, cost) that folds open to
its steps. When a step needs you, its card shows the exact action with Allow once, Allow for this task, or Deny.

**Memory** — what it knows about you: a folder of notes you can read, edit and undo.

**Tasks** — what runs without you: name, schedule, last and next run, and what it may do unattended.

**Spaces** — a space arranges the connectors you already have for one part of your life (work, home): its blocks, a memory area, watch rules and quick asks.

**Connectors** — the MCP servers you installed, each in a sealed room, and for each tool whether it is
allowed, asks first, or is off.

**Settings** — the model for each role, endpoints and keys, what asks first, memory, and your account.

**Advanced** — Activity (every log), System view (what is running now), the Map and Trace.

## The ideas everything else hangs off

**Memory is a folder you can read.** `MEMORY.md` on top, one note per day, a file per person, every
claim with where it came from and when.

**It asks before it acts.** By default a send, a delete, or a write outside the assistant's own
workspace and notes stops and waits for you. Spending is held by a daily ceiling, not asked per call.
A connector tool you set to Allow no longer asks. A task that hits a stop at night parks it as a card for
the morning instead of deciding for itself.

**Every call leaves a row**, with its cost; every total on every screen sums those rows.

**A model on your own machine costs nothing**, so a busy day can read $0.00. Read
[the numbers](the-numbers.md) before judging a cost figure.

## When something looks wrong

- An empty card says what would fill it. One that does not say why is a bug: report it.
