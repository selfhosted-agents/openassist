---
last_reviewed: 2027-01-02
---

# Chat

Where you talk to OpenAssist: send a message, watch it work, see where the answer went, and stop or retry it. Every turn
is compiled, routed, metered and traced, and an irreversible action pauses in the conversation instead of happening.

## conversations

![Chat](../assets/screens/chat.png)

The left column lists them as Pinned, Folders and Recent. A conversation's **⋯** menu pins it, forks it from the last
answer, moves it to a folder or space, renames it or deletes it (the second tap names the chat; what it cost stays in
Activity). A conversation is a URL: `/chat/<id>` can be sent to yourself, and a reload puts you back in it.

## the model menu

The pill in the composer's box names this conversation's model; its menu opens with **Auto**, then **Local**, **Free
cloud** and **Your endpoints**, each model with where it runs and how fast it usually answers, and **Manage models…**
last, the way to the Models page. **You pick the model.** Auto is your own chain from [Settings](settings.md), in
order, and the first member that can answer does; nothing else picks one. A member that is cooling is not offered, and
while every member is busy the pill counts down.

**The line under an answer names the model that ran.** A model its provider cannot reach ends the turn with the
reason and **Retry**; the composer's model menu picks another, and nothing answers in its place.

## the mode

The composer's **Mode** sets how much runs unasked in this chat: **Manual** asks before every edit and command
(read-only commands run), **Accept edits**, the default, lets edits in the workspace run, **Plan** shows a plan first,
and **Auto** also runs the workspace's deletes and fetched code. Settings sets the mode new chats start in.

## remember and forget

Start a message with **Remember this:** and it is in today's note before the answer is written; start one with
**Forget** and the claims saying it are struck through. The line under the answer quotes them, with **Undo**. A new
conversation reads `MEMORY.md` and the lines matching its question ([memory](memory.md)).

## reading an answer

While it works, the mark and a line beside it say what it is doing ("Reading a web page · 2 so far"), and a turn waiting
on a card says so; tap the mark for this turn's steps.

Under each answer the bar holds **Details**, **Copy answer**, **Regenerate** and **Fork from here** (a regenerated
answer gets `1 / 2` arrows), then the receipt: the model, and "Stayed on this machine" or "Left this machine:" and
where. **Details** opens the rest: each model call with its tokens, cost and time, each tool call with the room that ran
it and the rule that decided it (a denied call is red), and what was reused from cache. A model on this machine says
`local` ([the numbers](the-numbers.md)). A row in [Activity](activity.md) opens its turn here.

## when a turn pauses

A **Paused:** line in the thread, where the pause happened, shows the actual command, never the tool's name. The card
(Allow once, Don't allow, often more) opens in a sheet above the composer, and the run resumes from where it
stopped once you decide. A waiting turn is not stuck. What a card seals, when it expires and how to ask more or less:
[Approvals and tool settings](approvals.md).

## stopping and retrying

**Stop** takes Send's place while a turn runs (Esc twice does it too) and cuts the stream at your end; the run's budget
and wall-clock caps still bound anything already in flight. A message you send meanwhile waits for the agent's next
step, and the line under it says when it was seen. A failed turn shows one plain sentence with **Retry**; **Why** holds
the rest.

## scrolling

The view follows the answer only while you are at the bottom. Scroll up and it stops; **↓ jump to latest** puts you
back.

## when it looks wrong

- **"Could not read the models"**: not fatal, and **Retry** asks again; send anyway, and the server resolves an unknown
  name to `openassist-auto`.
- **The answer is a ⛔ line**: the router refused before spending anything; the reason is in the line (usually a
  namespace that cannot reach the tier the task needed).
- **Your prompt appears twice**: reload, and report it if it repeats.
