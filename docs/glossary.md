# Glossary

The words these docs use for the parts of OpenAssist. Where a part has several names, use the first; the
others appear in code and older pages.

| Term | What it is |
|---|---|
| **console** | The `console` container: the web UI, the HTTP API (`core/api/`), the scheduler's clock and the approval cards; older pages may say "core". |
| **agent** | The `agent` container, where the loop runs: it talks to the model, asks for tools and reads memory. It holds no key. Its code is `core/cell/`, also called the **cell**. |
| **gateway** | The component that decides every tool call: allow, ask you, or refuse. Its code is Go in `gateway/`; it runs as the **`sentinel`** container (older pages: "the guard"). |
| **vault** | The `vault` container: it holds provider keys and sign-in tokens, makes model calls on the agent's behalf and keeps the spend ledger. Its code is `hostd/`, so it is also called **hostd**. |
| **runner** | The `runner` container: it runs shell commands for the agent, with no network and no keys. |
| **edge** | The `edge` container: it fetches web pages and runs searches, on a ticket from the gateway. |
| **rooms broker** | The `rooms` container: the one process that holds the Docker socket; it starts and stops connector rooms (`core/rooms/`). |
| **room** | A connector's own sealed container, started by the rooms broker, holding only the secrets and hosts its spec names ([connectors](specs/plugins.md)). Older pages may say "the room" for the agent container. |
| **bridge** | The `bridge` container: it speaks MCP to a room's server, so a stranger's bytes are parsed away from the Docker socket (`core/rooms/bridge/`). |
| **MCP** | The Model Context Protocol: the open standard by which a server offers tools to a model. Every connector here is a community MCP server run in its own room. |
| **workspace** | The runner's scratch folder (`/workspace`), the only folder its shell commands see; a permission mode can let a write there pass without a card, and nowhere else. |
| **smokescreen** | The egress proxy (Stripe's) each process that reaches out goes through: it allows listed hosts and refuses private addresses. |
| **courier** | The console's routes the agent calls to ask the console to write something for it (`/api/v1/courier/*`: a memory change, a run report, a standing task). |
| **card** | An approval request shown to you: the exact action, with Allow once, Don't allow and often a wider allow. |
| **ticket** | A signed, single-use permission the gateway issues for one exact call; the runner, edge and rooms check it. |
| **capability** | A short-lived credential minted for one turn; the agent uses it instead of a standing password. |
| **posture**, **taint** | What a session has read: once it has read outside text (a web page, a connector's answer) it is tainted, and some writes and sends are held to stricter rules. |
| **lever** | A setting in Settings › Privacy and asking that says whether a class of action (send, private data leaving, unattended writes, read, write, spend and others) is allowed, asks, or is refused. |
| **space** | A data package that arranges your connectors for one part of your life: blocks, a memory area, watch rules, quick asks. |
