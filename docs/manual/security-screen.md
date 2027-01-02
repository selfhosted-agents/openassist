---
last_reviewed: 2027-01-02
---

# How it works

One question: what stands between the model and your things, right now? Open it from **Settings > Safety > How it
keeps you safe**. It only reads: nothing on it changes a setting. If the safety check stops answering, the rail shows a
**Safety check** card that leads here.

## the four walls

A drawing of the path a call takes (you, the agent, the sentinel, the broker, one room per connector), coloured by where
the call goes: inside your network, out to the internet, or blocked. Under it, four cards in plain words:

1. **The agent holds nothing**: no keys, no tokens, no network route. It can only ask.
2. **The sentinel decides**: a separate check rules on each call against your switches and rules. If it cannot decide,
   it refuses.
3. **Each connector is sealed**: its own box, reaching only the addresses it lists.
4. **Keys stay in the vault**: the vault hands each connector only its own key and makes the model calls.

**How each wall is built** folds out the engineering. The design is [How it works](../how-it-works.md).

## rooms right now

One row per installed connector: **Running**, **Idle** or **Stopped**, the hosts it may reach (one on your own network
says so; "none · offline" is none) and how long it has been up. A room starts the first time a chat needs it, so
Idle is normal. A list that could not be read says so instead of drawing an empty one.

## recent blocks

The last six calls the sentinel refused: time, tool, the rule in words and a **Blocked** tag. "Nothing has been blocked
lately" is a good answer. **Full record** opens [Activity](activity.md#full-record).

## what a turn looks like

**Details** under any answer opens its waterfall: each model call, each tool call, which room ran it and the rule
that allowed it. **See an example** opens your latest chat's.

## who works for you

The agents roster: each agent's role, scope and box. It shows them and changes none; a card opens that agent's page.

## when it looks wrong

- **A room is Idle**: not a fault; nothing has used it yet.
- **A connector says "none · offline"**: it declared no host, so it can reach none.
- **Recent blocks you did not expect**: the line names the rule. Change the tool's switch on [Connectors](plugins.md),
  or read the call under [Activity](activity.md).
