---
last_reviewed: 2026-12-28
---

# Connectors

A connector gives the assistant tools it does not have: read a GitHub issue, open a page in a browser, read your Obsidian
vault. Each one is a community server speaking MCP, the open standard for model tools, run in its own sealed
container. Connectors were called plugins before 0.3.

## Add a connector

![Install card](../assets/screens/plugin-install.png)

1. Open **Connectors > Marketplace** and search by name, or pick a checked connector during [first run](../get-started/first-run.md).
2. Read the **install card**. It lists the hosts the connector may reach, each secret by name, the folders it asks for,
   every tool with what it does (read, write or send) and where it starts. Nothing is written before you tap.
3. Type any token it needs (it goes to the vault), pick the folders it may see, then **Install**.

From a terminal, in the console container: `docker compose exec console openassist plugins seed <name>` installs a
checked connector, and `plugins install <source>` goes through the same card.

| Source | Where it comes from | Starts with |
|---|---|---|
| **Checked list** | one reviewed file in this build, pinned to exact bytes | the hosts it declares |
| **MCP Registry** | the official registry, by name (npm over stdio) | hosts guessed from its name and marked *inferred*; every tool at Ask |
| **A pasted line** | an `npx`, `uvx` or `docker run` line, or an `mcpServers` block | no host and no folder; every tool at Ask |
| **A package** | an Agent Plugin tarball at an https address, with the SHA-256 you type | the hosts its file declares; every tool at Ask |

Only the checked list vouches for a connector's read-only claims, and it is the only source that can sign in to a service
as you. **Listed is not audited:** the list vouches for the pin and the declared reach, not for the server's code.

## The six checked connectors

| Connector | Does | Tier |
|---|---|---|
| `filesystem` | work with folders you pick on this computer | low |
| `documents` | read PDF, Word, PowerPoint and Excel files in folders you pick, as text | low |
| `obsidian` | read an Obsidian vault: notes, tags, links, recent changes; reads only | low |
| `github` | repositories, issues and pull requests | medium |
| `browser` | a headless browser for the sites it lists | medium |
| `google-workspace` | Gmail and Calendar, with drafts and send: [Accounts](connectors.md) | medium |

The tier sets where each tool starts: on low and medium a read starts at Allow and the rest at Ask; on high everything
starts at Ask.

## What keeps a connector in bounds

- **A room per connector.** It starts on the connector's first call in a turn and stops when the turn ends. The browser keeps
  its room for the whole chat, so the page stays open, until 10 idle minutes pass (50 minutes if it holds a key). A room with no
  hosts has no network at all; one with hosts reaches only those, through its own proxy.
- **Folders are the ones you pick,** at no wider a mode than the connector asked. System places and hidden folders are
  refused.
- **Keys are lent, never seen.** A token you type lives in the vault and appears inside the room as a read-only file.
- **Each tool has Allow, Ask or Off:** [Approvals and tool settings](approvals.md).
- **A changed tool list stops the room.** The list is checked against the pin at every start, and the connector's page says so.
- **Nothing updates itself.** An update runs on your tap, and a version that reaches anything more files a new card.

Remove a connector from its page; its past calls stay in **Activity**.

**Proof:** tests. No outside author has tried a connector package, and none has been used live. The design, trade-offs
and the format for writing your own: [Extending](../extending.md).
