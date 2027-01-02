# Extending OpenAssist

For authors of connectors, skills and spaces, and contributors of chat apps and model providers. Terms:
[glossary](glossary.md). Proof levels (**live**, **tests**) are [STATUS](../STATUS.md)'s words.

## The problem

A connector is someone else's program: an MCP server (Model Context Protocol, the open standard for tool servers). Most agent
apps take a local one in a single step. You paste the line its README gives (`npx -y some-server`) or an `mcpServers` block into a
config file, and it starts as a process with your account's permissions: what you can read or reach, it can, including every key
you put in its `env`. Its tools join the model's list.

That is fast, and it hands over the most authority when you have read the least. An unpinned line can bring a different version
later, and the model calling its tools may have just read a page written to steer it.

## The approach

A connector's server runs in its own sealed container, a **room**. The room holds only
the hosts, secrets and folders you accepted on one **install card**. Every tool has its own Allow, Ask or Off. Keys stay in the vault
and are lent to the room, never to the agent or the model. A version is pinned when you install, so the bytes cannot change behind the card.

How this compares with the usual way for a local server, checked against the current public documentation of Claude Desktop, Cursor and
Claude Code (each takes an `mcpServers` block; Claude Code also a `claude mcp add` line):

| Step | The usual way | OpenAssist |
|---|---|---|
| What you give | a line or a JSON block | the same line or block, a name from the checked catalogue or the MCP Registry, or a package URL with its SHA-256 |
| Which version | whatever the launcher resolves, unless the line names one | one exact version or image digest, fixed at install; a tool list that changes stops the room |
| Where it runs | a process of your user, with your files and network | a room with no network unless hosts are named, and only folders you picked |
| Its keys | `env` values in a config file, in the server's environment | typed into the vault; a read-only file inside the room at start, never in the agent |
| Before it runs | the line you pasted; Claude Code asks before using a server that a project's file brought | a card: hosts, secrets, folders, every tool and where it starts |
| Each call | Claude Desktop and Cursor ask before a tool call unless you allow it | Allow, Ask or Off per tool; Allow needs your password; a send after outside text was read asks again |

Asking before a tool call is not the difference. Where the server runs, who holds its key, and the pin are. The costs are in
[Trade-offs](#trade-offs).

## Which path fits

| You want to add | Where it lives, and who reviews it |
|---|---|
| Tools: an MCP server | a connector package in your repository, or a line the owner pastes; the owner, at the card |
| Instructions the model reads for a task | a skill inside a connector package; the owner, at the card |
| A page for one part of the owner's life | a space package (the owner, at the card), or a template here (a PR) |
| A connector this build vouches for | one file in [`config/plugins/checked/`](../config/plugins/checked/README.md); a PR here |
| A chat app, or a model provider | this repository; a PR here |
| A change to every turn, approval, room or the vault | core: an issue, and a design agreed before code |

| Path | Can | Cannot |
|---|---|---|
| Connector | run one MCP server in its room, with the hosts, secrets and folders it names and the owner grants | reach another host, set its own tier, loosen a tool, run outside its room |
| Skill | give the model instructions over its own connector's tools, once the owner has read its text | apply to every conversation, run a script |
| Space | arrange blocks, keep notes in a new memory area, repeat reads the owner set to Allow | run code, carry a server or a skill, read folders |

## How a connector gets in

There are four sources. All of them end at the same card.

| Source | What it is | Pinned by | Hosts | Starting tier |
|---|---|---|---|---|
| **Checked catalogue** | a connector this build vouches for, one reviewed file each | an exact version with its lock's hashes, or an image digest | exactly those the entry declares | from the risk profile: low, medium or high |
| **MCP Registry** | a server found by name in the official registry; npm only, over stdio | one exact version | guessed from a list of known hosts by the server's name, each marked *inferred* | high |
| **A pasted line** | an `npx`, `uvx` or `docker run` line, or an `mcpServers` block naming one server | the version on the line, or the one its registry calls latest at install; an image only by digest | none: the room reaches nothing | high |
| **A package** | an Agent Plugin tarball at an https address, or a GitHub tag | its SHA-256, which you type; at most 256 kB, no redirect | those its `permissions.json` declares | high |

A pasted line keeps only the variable *names* from its `env`. Each name becomes a field on the card, typed into the vault, so a key
pasted with the line is never stored. A line that joins commands with a shell, mounts a folder, publishes a port, or turns certificate
checks off is refused with a sentence saying why. A hosted server reached by URL has no room yet and is refused.

```mermaid
flowchart TB
  src["You type or tap a source<br/>(an agent can never start one)"] --> pin["The console resolves it<br/>to one exact version"]
  pin --> build["The rooms broker pulls or builds<br/>that image from its lock"]
  build --> list["An install room with no host,<br/>secret or folder lists the tools"]
  list --> card["The console files the install card<br/>from a template, never the server's prose"]
  card --> you{"You read it, type tokens,<br/>pick folders, set tools"}
  you -->|Install| store["Connector store written:<br/>spec, tools, settings"]
  you -->|Cancel| none(["nothing kept"])
  store --> first["First call in a turn:<br/>a room starts on a ticket"]
```

*What to see: nothing about the connector is written before your tap, and the tool list on the card comes from the server itself, run once
in a room that holds nothing.*

**What the card shows, and why.** The hosts the room may reach, any sign-in scopes, each secret by name, the folder slots, and every
tool with its description, what it does (read, write or send) and where it starts. It also shows the tier and the rule that set it, a
mark on anything inferred rather than declared, and each skill's whole text. The Can and Can't lines are drawn from those fields by a
fixed template. A server's own words never write them, because a hostile server would write "harmless". A higher tier asks you to open
more of the card before Install lights up. Approving an install or an update asks for your password, except, by default, when you reach the console over HTTPS or from this
machine only; handing the connector a token or a folder always asks. Proof: **tests**, and no outside
author has tried a package yet.

**The checked catalogue** is the connectors this build vouches for: [`config/plugins/checked/`](../config/plugins/checked/README.md).
Each entry pins exact bytes and declares every host, secret, folder and tool. One
entry is one PR, and a version bump is a new PR. **Listed is not audited:** the entry vouches for the pin and the declared reach,
not for the server's code. Connectors that reach a service on the owner's own network form an opt-in pack. A default install never
offers them.

**Updates.** Nothing updates itself. Update runs on your tap and says what changes; a version that reaches anything more (a host, a
scope, a folder, a non-read tool, a higher tier) files a new card. A package is pinned by its hash, so a new
version is a new source: remove the old one and install the new line.

## Where a connector runs

```mermaid
flowchart LR
  agent["agent<br/>(holds no key)"] -->|"each call"| sentinel["sentinel<br/>decides: Allow, Ask, Off"]
  sentinel -->|"ticket for this exact call"| broker["rooms broker<br/>(the one Docker socket)"]
  broker --> bridge["bridge<br/>speaks MCP, no network"]
  bridge -->|stdio| room["room: the connector's server<br/>uid 65520, read-only root,<br/>no capabilities"]
  vault["vault"] -->|"secrets as files, at start"| room
  room --> proxy["the room's own proxy<br/>its declared hosts only"] --> hosts((declared hosts))
```

*What to see: the agent never talks to a room directly, and the only way out of a room is its own proxy.*

- **One room per connector**, started on the connector's first call in a turn and stopped when the turn ends (at 50 minutes if it holds a
  secret). No server process runs in the agent's container.
- **A room with no hosts has no network at all.** One with hosts gets a network whose only peer is its own proxy, which passes exactly
  those hosts. A program that ignores the proxy has no route. Proof: **tests**, and the risk is narrowed, not closed (see STATUS).
- **Folders** are the ones you pick, at no wider a mode than the connector asked. System places, hidden folders and links on the way are
  refused at every start. A high-tier connector's folders are read-only.
- **The bridge** parses the server's bytes with no network and no Docker socket, so a parser bug is not one step from the host.
- **Drift.** The room's tool list is checked against the pin at every start. A changed list stops the room, and the connector's page says
  so.

## Allow, Ask or Off, per tool

Every tool has a position, kept in the connector store, which only the console writes.

- **Where a tool starts.** On a low or medium tier a read starts at Allow, everything else at Ask. On a high tier every tool starts at
  Ask. A server's "read-only" label is a hint. An unlabelled tool counts as a write, and a label never lowers what the checked entry
  says. Only you, or a checked entry that holds a tool off for good, set Off.
- **Loosening is proved, tightening is free.** Moving a tool to Allow, or back on from Off, asks for your password. Allowing a write
  or a send shows a warning first. Moving a tool from Allow to Ask, or to Off, never asks. A tool the checked entry marks ask-only can never be put at Allow.
- **Allow is not the last word.** Your safety settings still apply (if all sends ask, the tool asks). A send after the turn has read
  outside text asks again. A connector's answer is data: passing one connector's strings to another connector asks.
- **Ask shows the call.** The card carries the exact arguments, and an entry can require some of them (a mail's recipient, subject and
  body). The approval mints a ticket bound to the tool and those arguments, so it approves that call and no other.
- **The three legs.** A card marks which legs of the "lethal trifecta" a tool has: *private* (its connector holds a secret or folder),
  *untrusted* (a read that brings outside text back) and *exfil* (it can send arguments to a host). A tool with all three is the one
  to keep at Ask.
- **Test** on the connector's page runs one read at Allow through the same path a model's call takes. It proves the plumbing, not
  that a model will use the tool well.

## Credentials: lent, never seen

| Kind | Where it is kept | What the room gets |
|---|---|---|
| A token you type (on the card or the connector's page) | the vault | a read-only file inside the room's memory-only disk at each start, exported to the server just before it runs; nothing in the container's settings |
| A sign-in (Google Workspace, from the checked catalogue only) | the refresh token stays in the vault | a one-hour access token at each start; the room is stopped before it expires |

The vault hands a room its secrets only on a start ticket for that exact room, which the sentinel issued. The broker strikes the room's
own secret values from every answer before it reaches the agent. The agent container holds no key at all. Proof: **tests**, with the
container boundary as the wall (Docker on a shared kernel).

What this cannot stop: the connector's server holds the credential while it runs, and can misuse it within its own hosts. A tool's
position limits what the model can ask for, not what the server's code can do with the scopes you granted. A package cannot ask for a
sign-in; only a checked entry carries one.

## Write a connector

A package is four small files (a README or licence may ride along). The server is not in it: the package names a server already published (npm, PyPI, or an image on Docker
Hub or GitHub's registry) and pins one exact version. Start from `examples/hello-plugin`, at the root of a public repository of your own.

| File | Says |
|---|---|
| `plugin.json` | name, version, description, licence, repository |
| `mcp.json` | one stdio server; `command` is the program the published package installs, one word, never a shell line |
| `io.openassist/permissions.json` | the pinned image, hosts, secrets, folder slots, and the tools it tightens |
| `.gitattributes` | optional: what a tag's archive leaves out |

`permissions.json` can only restrict. A host, secret or folder it does not list is not available. For each tool you may tighten its
starting position to Ask and name the arguments its card must show. You cannot set the tier. Field by field:
[plugin.json](reference/contracts/plugin.md), [permissions.json](reference/contracts/permissions.md).

From a source checkout; a release install has no `uv`:

```
uv run openassist plugins validate ~/my-plugin      # offline; prints each problem with its fix, or the card
git tag v0.1.0 && git push origin v0.1.0
uv run openassist plugins pin https://codeload.github.com/<owner>/<repo>/tar.gz/refs/tags/v0.1.0
```

`pin` downloads once and prints the source line, `package:<url>#sha256=<hex>`, which the owner pastes on **Connectors › Marketplace**.
Use the tag's archive: a release asset's address redirects, and the install follows no redirect. For a package in a
subfolder, `openassist plugins pack` builds the tarball. It refuses dotfiles, links, archives and anything shaped like a credential,
naming the file but never the value. That is a net, not a guarantee: you answer for every file it lists. There is no install from a
local folder; pin a pre-release tag to try a change.

**The tier, and how to lower it.** A package, a pasted line or a Registry server computes as high: nobody reviewed it, or its reach is guessed. No
risk-profile row lowers that; only the owner's own override does (password, logged). On the checked list, the [risk profile](../config/risk-profile.json) decides: no host or only named
hosts and no send tool is low; a send tool is medium; many hosts, memory writes, remote shell or an upstream unmaintained for a year
is high. So the way down is the checked list, with the fewest hosts and send tools the server needs.

## Ship a skill

A skill is a `SKILL.md` in the [Agent Skills](https://agentskills.io/specification) format, at `skills/<name>/` inside a connector
package (`examples/hello-skill`). It ships only in a package, so it has a pinned version, a card and a fixed set of tools. A skill by
URL could tell the model to use any tool.

- `allowed-tools` is narrowed to the connector's own tools; a name outside them refuses the install.
- A skill that asks to apply to every conversation (`always:`) is refused. Only a built-in skill may.
- A skill with a `scripts/` folder is listed on the card and stays off; scripts are never installed.
- The card shows the whole text and a security scan's verdict. Approving grants exactly that text; a changed byte is refused.
- The model is told a package skill's text is a third party's, not the owner's instruction.

## Make a space

A space is a page for one part of the owner's life. It is data and runs no code. It holds data blocks (`list`, `table`, `stats`,
`status`), watch rules (reads of installed tools the owner set to Allow, repeated on a clock), up to eight quick asks, a memory area
of its own, and connectors it suggests (suggesting installs nothing). Start from `examples/hello-space` and install it like a connector.

A package carries a server or a space, never both. A package space gets a new memory area named after it, cannot index folders, and
its card says nobody reviewed it. A starting arrangement for the New space page is a template in `config/spaces/templates/`, by PR.
Fields: [space.json](reference/contracts/space.md).

## Chat apps: the channels service

Discord and Telegram reach the assistant through the `channels` service, so the owner talks from a chat app in the same
conversation as the browser. A channel holds a platform token and reaches out, so it is trusted code: a PR to this repository, never a
connector. No channel is loaded at run time.

- The vault lends the bot's token to the channels service alone, which reaches its platforms' hosts through its own proxy. The agent
  never talks to it.
- Only the enrolled owner's account is obeyed, checked by ids in the service and again in the console. A stranger, a bot or a webhook
  is dropped and counted. Enrolment is done from the signed-in browser only.
- Approvals are decided in the browser only. A run that waits says so in the chat.
- Proof: **tests**. Neither channel has been connected live; Telegram is DMs only.

Adding a platform takes an adapter that only translates and sends; a fake of the platform that the shared contract suite drives; and
one row in `core/channels/registry.py`. Three lines are added by hand, never generated, so nobody adds a host unreviewed: the proxy's
host list, a vendor row, and the dependency. Write the owner's setup page under `manual/`. `uv run pytest tests/channels` runs the
suite, and the repository's checks name any hand line still missing. Rows: [channels](reference/contracts/channels.md).

## Model providers

Try `custom` first: it takes any OpenAI-compatible endpoint (a local server, a gateway, a router), enrolled on the Models screen,
with its host approved on a card. A named row in `config/providers.json` is for a provider with a fixed URL or a thinking switch, on a
wire this build speaks (`anthropic-messages`, `openai-compat`); add its host to the vault's proxy list in `config/smokescreen/`. The
key lives in the vault, which adds it to each call. If the provider's usual key variable is set in the environment, the provider is
refused. A new wire is a design, agreed in an issue first. Rows: [providers](reference/contracts/providers.md).

## Why it is built this way

- **The room, not the model, is the wall.** A model can be talked into anything; a container with no route cannot. The worst a bad
  connector can do is misuse its own secret, hosts and folders.
- **Pins, not names.** A name is a promise from whoever publishes next; a hash is the bytes you approved.

## Trade-offs

- **Heavier.** Docker and 14 containers (2 one-shot), against one config line, and a room start on each turn's first call.
- **A pasted line reaches nothing.** It gets no hosts and no folders, and there is no screen to add them. A server that needs the
  internet has to come as a package, or from the checked catalogue.
- **Every room shares the host kernel** (Docker's default runtime), whatever its tier. A tier changes starting positions and folder
  modes, not isolation.
- **The server runs once before you see its card**, in a room with nothing, to list its tools.
- **Image builds fetch dependencies over the engine's network**, not a room's proxy. The lock and its hashes are the control.
## Not built

- A hosted (URL) MCP server; installing from a local folder; a hosted marketplace.
- A skill by URL, or a package of skills alone.
- A package with two servers, or with a server and a space; a sign-in in a package.
- Signing beyond the SHA-256 pin; a stronger room runtime shipped and tested (gVisor or Kata run only if you install them yourself).

Everything a contributor here edits: [a checked entry](reference/contracts/checked-list.md), [the stable HTTP API](reference/contracts/api.md).
The full rules, for people changing this code: [connectors](specs/plugins.md), [skills](specs/skills.md),
[spaces](specs/spaces.md), [channels](specs/channels.md).
