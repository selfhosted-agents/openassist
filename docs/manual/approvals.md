---
last_reviewed: 2026-12-28
---

# Approvals and tool settings

When does OpenAssist stop and ask you, what exactly are you agreeing to, and how do you make it ask more or less? A
card is the stop. Allow, Ask and Off are the standing rules for a connector's tools. Modes and "when should it ask me"
tune the rest.

## The card

![Approval card](../assets/screens/approval.png)

```mermaid
flowchart TB
    CALL["a tool call's effects<br/>look risky"] --> GW["the gateway holds it"]
    GW --> FILE["an approval card is filed<br/>sealed: what you see is<br/>what you'd allow"]
    FILE --> PARK["the run parks"]
    PARK --> YOU{"only the owner decides"}
    YOU -->|Allow| GO["held call executes<br/>run resumes"]
    YOU -->|"Don't allow"| CLOSE["the run closes<br/>the held act never runs"]
    YOU -->|no answer in time| EXP["expired<br/>reads as a refusal"]
```

A **Paused** line in the thread shows the actual command, URL or message, never the tool's name. The card opens in a
sheet above the composer.

- **Allow once** runs that exact call and keeps nothing.
- **Allow for this task** lets the same call repeat until the task ends. In a chat it ends sooner, when the answer it
  was given in ends.
- **Don't allow** closes the run. The held act never runs.
- **Only you clear a card:** in Chat, or `openassist approve`. A task does not inherit its parent's yes.
- **The card cannot lie.** It carries a seal over exactly what would run; if what is shown and what would run differ,
  deciding is refused. An amendment you make is sealed too.
- **A card that waits too long** closes as a refusal, nothing runs, and the chat says to ask again. The time is
  `agent.approval_card_ttl_secs`, six hours as shipped. A card whose run already ended is kept as history, never offered
  as a question.
- **A card asks for your account password** when it cannot be undone or grants more than one call, and you are on a
  link that is not private (plain HTTP from another device). That is the default, `Auto`; **Settings > Privacy and
  asking** (Advanced) offers `Off`, `Risky` and `Always`.

## Modes: how much asks in a chat

Each chat has a **Mode** control in the composer; **Settings > Assistant** sets the mode new chats start in.

| Mode | What it asks |
|---|---|
| **Manual** | before every edit and command; read-only commands run |
| **Accept edits** (the default) | edits in the assistant's sandbox run; anything else asks |
| **Plan** | a plan card first, then Accept edits inside it |
| **Auto** | also runs the sandbox's deletes and fetched code |

In all four, sending data out asks, as does a search with words you never typed in a private chat.

## Allow, Ask or Off for each connector tool

Open **Connectors**, pick a connector: every tool it offers has one of three positions.

- **Allow:** runs without a card.
- **Ask:** every call shows a card with the exact arguments, and the tap approves that call and no other.
- **Off:** the tool cannot be called.

Where a tool starts: on a low or medium risk tier a read starts at Allow and everything else at Ask; on a high tier
every tool starts at Ask. An unlabelled tool counts as a write.

- **Loosening is proved, tightening is free.** Moving a tool to Allow, or back on from Off, asks for your password and
  shows a warning first for a write. Moving an on tool from Allow to Ask, or turning it Off, never asks.
- **Allow is not the last word.** Your safety settings still apply, a send after the turn read outside text asks
  again, and a tool that sends to people, or that the checked list marks ask-only, can never be set to Allow.
- **A card shows three marks:** *private* (the connector holds a secret or folder), *untrusted* (a read that brings outside
  text back) and *exfil* (it can send arguments to a host). Keep a tool with all three at Ask.
- **Test** on the connector's page runs one read through the same path a model's call takes.

## When should it ask me

**Settings > Privacy and asking** has a row for each kind of act: send, private data leaving, changes while you are
away, and, behind "More situations", read, write, spend and commands that cannot be undone. A lever can only narrow
what asks, never let a paused act through. **Things you've allowed** lists each standing grant; **Revoke** makes the
next call it covered ask again.

At night, a task that hits a stop parks it as a card for the morning on **Today** instead of deciding for itself.

How the sentinel decides: [How it works](../how-it-works.md#how-a-call-is-decided). Why a connector tool's reach is
bounded: [Connectors](plugins.md).
