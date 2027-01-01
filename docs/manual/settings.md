---
last_reviewed: 2026-09-28
---

# Settings

The levers you go looking for on purpose, on one screen.

## the rows

**name** — what the assistant calls itself.

**chat models, in order**: `models.chain`. The first member that can answer does; the composer's Auto is this
chain. Each member's health is read live; a pick set before the chain changed stays visible instead of silently
becoming Auto.

**background tasks** — `models.background`. The chain for work nobody is watching: light tasks and the memory jobs. Empty means this machine's own model while it fits, else your chat models, and the setting says which.

**utility model** — `models.utility`. Titles, summaries, compaction — small jobs that
should be cheap.

**endpoints** — where a question and the notes it needs are sent. Rows are grouped on
this machine, on your own key, anything else.

- A key goes to the vault at once. It is never returned, logged, written to the events table or kept in your
  browser: the screen can say *configured*, never *what*.
- A base URL files an approval and waits: a card shows the exact host and nothing reaches it until you press **Allow
  this endpoint**, which stands until you revoke it under **Activity > Permissions** (that forgets the key too).
- A server on this machine is `host.docker.internal`, not localhost. If it only answers to localhost, give it an API
  key and paste that key here. A refused call shows the endpoint's own first line.
- **Test** makes one real call and bills it.
- **Forget** drops the key and the approved endpoint at once, with no approval: what leaves the box stops for a
  tap, what stops leaving does not.

**daily ceiling** — `caps.metered_budget_usd_per_day`. The most your key may cost a day. It can lower the
vault's own cap, never [raise it](../running/configuration.md#limits-you-may-move).

**what asks first** — which kinds of call run, pause for you, or are refused: read,
write, send, spend, irreversible shell. The allow/ask/deny list for the whole
machine.

**connect mail / connect calendar**: no OAuth client yet (set it; it goes straight to the credentials process and
never comes back); a client and no consent (Connect); connected (Disconnect, confirmed with the manifest's sentence
on what disconnecting does). `openassist connect` in a terminal lists what could be connected and what is.

**password** — changing it ends every other signed-in session.

**sign out** — Settings › You. Signs this browser out and clears what it kept; other devices stay signed in.

**time zone** — `assistant.tz`, Settings › You. Your days, quiet hours and task times follow it; unset, it is `OPENASSIST_TZ` (installer-set), else the overnight tidy-up's zone, else UTC. First-run steps and "Use this browser's zone" save it in one tap.

**new chats start in** — `chat.mode`, Settings › Assistant. Ask, Plan or Act; each chat can still switch in the composer.

**background tasks at once** — `subagents.slots`, Settings › Assistant. A stepper up to the machine's cap (`max_subagent_slots` in the policy file).


**tidy memory now** — the Memory page's head: shows what the tidy-up would change in today's notes; Tidy up makes it, with one Undo.

**notes** — Memory › Notes: the memory folder's files, to read, edit or delete (with a confirm). Every write shows in History and can be undone.

**theme** — system, light or dark, kept in this browser only (the sign-in page follows it).

## what this screen cannot reach

Security rails are not preferences. The zero-egress namespaces, the credential boundary, the approval chokepoint
and the loopback binding live in `config/policy.json`, are reviewed in a diff and pinned by tests.
