# Basics 1: update, MCP screen, untrusted MCP, channels

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

**Contracts:** none of its own.

## A. Restart and update

The agent drains when it stops: it refuses new turns as `restarting`, waits up to 60 s, then stops what is left. An unhealthy update puts back commit, images and database and never revives a spent approval ([update](../get-started/update.md#if-the-new-version-is-not-healthy)). No checkpoint resume: it is a row the agent writes, so resuming one at boot would let a compromised agent start work nobody asked for.

## B. One MCP screen

Off writes every tool `off`, stops the room and keeps the old postures aside; On restores them. Three failed starts in a row rest the plugin for 5 minutes (doubling to 60), naming the time. Only the start (hostd's handover to the open session) counts, never a death mid-call; the agent can neither lift a rest nor cause one. A dead room is not retried: nothing tells a call that half ran from one that never did.

## C. Untrusted MCP

A `readOnlyHint` counts only where the checked list vouches; elsewhere the tool is a write that may send, starts at Ask and asks in a tainted chat even at Allow. One cleaner strips tag characters, bidi controls, zero-width space, word joiner and BOM from each parsed string, never raw bytes, and keeps joiners, direction marks and VS16; answers are cleaned before the secret strike. An unknown argument name is answered with the nearest one unless the schema allows extra names; schemas are not fully validated: strangers' are often wrong about types.

## D. Channels without restart

Remove stops obeying at once; a reply already streaming finishes for up to 120 s and follow-ups are refused. A Telegram album held 1.5 s quiet (5 s cap) is one inbound with every caption.
