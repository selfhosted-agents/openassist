# Design specs

For people changing the code: each spec is the rule a part holds to, close to the code. Read
[how it works](how-it-works.md) first; the [decisions](decisions.md) say why.

## The six parts

1. [Model lane](specs/1-model-lane.md): how one model call is bought, from which provider, at what cost.
2. [Tools](specs/2-tools.md): what the model can reach for.
3. [Gateway](specs/3-gateway.md): the sentinel that allows, asks or refuses every tool call.
4. [Loop](specs/4-loop.md): how a goal becomes steps, and background tasks.
5. [Memory](specs/5-memory.md): the notes it keeps and how it recalls them.
6. [Interface](specs/6-interface.md): the web UI, cards and the wire contract.

## By feature

- [Plugins](specs/plugins.md): rooms, admission and per-tool Allow, Ask and Off.
- [Skills](specs/skills.md), [spaces](specs/spaces.md), [channels](specs/channels.md) and the
  [browser](specs/browser.md).
- [Park and resume](specs/park-resume.md): a task's call that waits for the owner.
- [Phone](specs/phone.md): the console on the home screen, with push and passkeys, and no second backend.
- [Compaction and the run budget](specs/compaction-v2.md): a long chat inside the model's window.
- [Catching what a session read as it leaves](specs/read-leak.md) and the [shell reader](specs/shell-allowlist.md).
- [The analyst](specs/analyst.md): the security agent that reads the logs.
- [Basics 1](specs/basics-1.md): update, one MCP screen, untrusted MCP, channels without restart.

## Seams and formats

- [Seams](specs/seams.md), the places a part can be swapped, and the generated [seam graph](reference/seam-graph.md).
- [Contract formats](reference/contracts/README.md): the files a contributor writes and the HTTP API, generated from
  `contracts/`.
