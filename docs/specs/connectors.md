# Connectors · sources, sinks and custom connectors on one framework

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

A design, agreed before code (#101). It carries #102, #108, #110, #112 and #40 onto one framework, and it renames
plugins to connectors in the code, the API and the folders.

**Owns:** the connector vocabulary (direction, data class, sync), the sync job, the rename
**Does not own:** rooms, admission and the store ([plugins](plugins.md)), the call decision ([3 · Gateway](3-gateway.md)),
the `sources/` namespace ([5 · Memory](5-memory.md))
**Contracts:** none of its own: the block and the spec gain fields in the schemas [plugins](plugins.md) owns.

## Adopt before build

| Need | Adopt | Not built |
|---|---|---|
| A connector's code | community MCP servers over stdio; the MCP SDK client in `core/rooms/bridge/` | a connector or protocol of our own |
| Install, pins, card | admission (`core/plugins/`): checked list, registry, package, pasted line | a second installer |
| Isolation, egress | the rooms broker (`core/rooms/`), smokescreen per room, the LAN exception (`core/workload/lan.py`) | a runtime or proxy of our own |
| Each call | the sentinel's plugin rules, levers, taint, read prints | rules per connector |
| Sends always ask | #102 (PR #123: `sendsask.py`, `sendwords.go`) | a second list of sends |
| Sync's schedule and scope | watch rules (`core/spaces/app/watch.py`, `core/tools/watchread.py`), job scope `space-watch` | a scheduler of our own |
| Synced text as reading | the `sources/` namespace, the `connector:` origin (`core/memory/domain/origins.py`), private marks | a store or classifier of our own |
| The idea | [Kafka Connect](https://kafka.apache.org/documentation/#connect)'s source and sink split | its workers, offsets and converters |
| The rename | `git mv`, one reviewed sed script, route aliases, redirect stubs | hand edits |

## The problem

The code, the API and the folders still say plugin (#111 changed only the words), and today's OAuth sign-ins are also
called connectors. The safety rules exist but are decided per tool, by hand: a send's hold (#123), a draft's direction,
the irreversible hold, the legs. An author cannot declare "this reads mail written by others" or "this copies titles
every six hours" and have the rules follow. The framework makes a connector's declarations the inputs to those rules,
and owns the schedule and failure, as Kafka Connect's framework does.

**Decided** (owner, 2026-12-30, and the issues):

1. Plugins become connectors; code, API and folders follow the words at a minor release.
2. A **source** brings data in, read live or synced into memory. A **sink** acts outward.
3. A send to a person always asks: Allow once, no override (#102). A draft is a write.
4. A **custom connector** is your own MCP server or skill, on the same framework.
5. No connector of our own: community MCP servers are the product.
6. #112: a fetch asks only for a URL the model built; deletes, archives and changes ask unless undoable; an outside
   fact shows in the digest with Undo and as "from outside" on a send card; a send card shows who receives what.
7. Today's OAuth "connectors" are **accounts**; the vault mount `openassist.connector` keeps its name (invariant 12).

## The model

```mermaid
flowchart LR
  app[(an app or service)] -->|read| room[connector's room]
  room -->|live: the answer| turn[a chat turn]
  room -->|sync: no model| src["sources/, one folder per connector"]
  src -->|memory_read marks the run outside| turn
  turn -->|draft, change, send, run| sentinel
  sentinel -->|card or position| room
  room -->|through its proxy| app
```

One connector is one MCP server, installed once. A source is a connector's reads; a sink is its drafts, changes, sends
and runs. Most connectors are both: mail reads and sends. The framework reads the declarations; the author writes no
safety code.

| Entity | Block (checked entry or `permissions.json`) | `WorkloadSpec` | Room | Sentinel | Watch rule |
|---|---|---|---|---|---|
| **connector** | `servers.<name>` | `identity`, `origin` | one per connector | the store's `<name>/` | names it |
| **runtime** | `image`; launch in `mcp.json` | `image`, `runtime`, `tier`, `session` | the recipe | room-start ticket | the same room |
| **tool**, with a direction | `tools.<t>.direction` | `directions`, `ask_only`, `off_only`, `irreversible`, `card_requires` | the bridge | `rulePluginPosture`, levers | declared reads at Allow only |
| **data class** | new `data` | new `data` | none | taint (every connector read, today) | none |
| **reach** | `hosts`, `lan`, folders | `egress`, `lan`, `capabilities.files` | proxy ACL, mounts | `egress_allowlist` | none |
| **account** | `secrets` (`token`, `oauth`) | `secrets`, `tool_scopes` | files from hostd | none | the same |
| **sync** | new `sync` | new `sync` | started by the sync job | job scope `connector-sync` | the same walls |
| **grant** | none | none | none | run grants, card taps | standing |

A **grant** is what the owner gave: a tool's position (`settings.json`), a sign-in's scopes (`core/plugins/domain/grants.py`),
folders, and a tap on a card.

### Directions

Today's `Direction` is `read`, `write`, `send`; `run` is a display group (`effects.does`). The framework has five.

| Direction | Is | Today | Starts | The owner may set |
|---|---|---|---|---|
| `read` | brings data in, carries no payload | `read` | Allow (Ask on a high tier) | Allow, Ask, Off |
| `draft` | makes something no person receives, that the owner can delete | `write` (Gmail's draft since #123) | Ask | Allow, Ask, Off |
| `change` | alters or deletes state | `write` | Ask | Allow, Ask, Off; Ask or Off when irreversible |
| `send` | carries content to a person | `send` | Ask | Ask, Off |
| `run` | runs a command | a name word | Ask | Allow, Ask, Off; counts as a send when the room has a host |

**Direction is a floor.** A declared direction may be raised by the tool's name (`effects.does`: `send`, `post`,
`share`…), never lowered. `read` and `draft` come only from the checked list (a vouched `readOnlyHint` aside, as today). An
undeclared tool is a `change`. The sentinel reads the sealed direction and derives nothing.

| Today's field | Concept | Change |
|---|---|---|
| `direction` `read`, `write`, `send` | the tool's direction | gains `draft`, `change`, `run`; a stored `write` reads as `change` for one minor, re-sealed at start |
| `ask_only` | held at Ask | also every send (#123) and every irreversible change |
| spec `irreversible` (always empty) | a change that cannot be undone | filled from the block's `irreversible: true` |
| new `undo` | the tool of the same connector that reverses this change | |
| new `to` | the card's Who: the arguments naming recipients | required on every send |
| new `data` | data class | `by` (`others`, `owner` or `public`) and `sensitive`; default `others`, not sensitive |
| new `sync` | sync | below |
| `capabilities.memory` | none | still granted nothing: a room never writes memory; sync is the console's |

Every other field keeps its meaning: `default`, `off_only`, `card_requires` (the card's What), `scopes`, `hosts`, `lan`,
folders, the origin and the tier floor.

**`sensitive`** seals the connector's `sources/` folder and its space's area to that space, and offers its tools only in
that space's chats until the owner sets it for every chat (`core/spaces/domain/reach.py`).

### The enforced rules

| Rule | Held by |
|---|---|
| Direction is a floor | `core/plugins/domain/effects.py`; the Go reader takes only sealed directions |
| A send to a person always asks, Allow once | #123: `postures.set_posture`, `approval_kind.held_at_ask`, `sendwords.go`, the start-up migration |
| A draft is not a send | the checked list declares `draft`; a name word never lowers one |
| A `by: others` source taints the chat | doctrine rule 8: every connector read taints today, unchanged |
| Sync lands only under `sources/<connector>/`, as reading, never as fact, with no model | the sync job and the `connector:` origin |
| Sync runs under the read-only watch scope | job `connector-sync`, its scope a copy of `space-watch`'s |
| A sensitive connector seals its area | the area rule (`spacescope`), and it is not set for every chat |
| A custom connector starts at the high tier and passes `openassist connector check` | `core/plugins/domain/risk.py` (`FLOOR`), `core/plugins/app/lint.py` |

## Sources

| | Live read | Sync |
|---|---|---|
| When | the model calls the tool in a turn | on a schedule, no turn |
| Who calls | the agent, under the chat's capability | the console's scheduler; the agent calls the room, as `WatchReads` does |
| A model on the way | the chat model reads the answer | none: declared keys are mapped, the rest dropped |
| Lands | in the turn, after the read-leak post | `sources/<connector>/<id>.md` |
| Taints | the chat | the run that opens one (`memory_read` marks it outside before the read) |
| Fits | mail, search, a document's text | titles, dates, tags: small fields the owner wants found offline |

**Sync is a mirror for finding, not memory.** It copies declared fields of the newest items so a search finds them
without a call; a body is read live. The memory design already holds it: `sources/` is a namespace no loop writes, the
index keeps its notes as `connector:<name>` (today `connector:unclaimed`), never a claim and never a default hit.

```json
"sync": {"tool": "list_documents", "args": {"order": "-modified"}, "id": "id", "title": "title",
         "fields": ["created", "tags"], "every": "6h", "keep": 2000}
```

The tool must be a declared read at Allow; `args` are fixed values, never the model's or a template's. Each run makes one
call (paging only through an argument the entry declares, at most 10 pages).

**Provenance.** Outside text never becomes fact without the owner:

- A synced note is never a claim: the curator does not read `sources/`, and nothing promotes from it.
- A fact the model writes after opening one is `[outside]` or `tainted-derived`, waits in `PENDING-HEAD.md`, shows in the
  digest with Undo (#112 rule 3) and is marked "from outside" on a send card that uses it (#108).
- The writer's secret-shape refusal applies to every synced line. Notes are written as actor `sync:<connector>`.
- A connector with `by: others` or `sensitive` has its synced names, digit runs and IDs put into the private marks, as
  personal mail under `sources/` is today, so a search or fetch carrying one cards.

**The schedule.** `every` is 1 to 24 hours (default 6); one sync a scheduler pass, after watch rules; 30 s a run
(`BUDGET_MS`); a failing sync backs off (`BACKOFF_CAP_S`) and pauses after `PAUSE_AFTER` refused keys. "Sync now" is the
owner's tap. A tool set to Ask or Off shows the sync off with its reason.

**A month's footprint**, one connector at defaults:

| What | Size | Kept |
|---|---|---|
| Runs | 4 a day, 120 | none of their own |
| Notes | at most `keep` (2,000) files of at most 4 KiB: 8 MiB | a mirror: replaced each run, not grown |
| Index | one `notes` row and its text rows per note | rebuilt from the files |
| Sync state | one row per connector (last run, counts, error), overwritten | until removed |
| Forgotten items | one hashed id per item the owner forgot | until removed |
| Audit | per run two sentinel lines, one `rooms` row, a row per connection, a vault line if keyed: about 700 | 90 days, so about 2,100 rows |
| Model calls | none | |

**Forgetting a synced item.**

| Event | What happens |
|---|---|
| Gone upstream, or past `keep` | not in the next run's listing: note deleted, index row dropped |
| The owner forgets it in Memory | note deleted; its hashed id kept so the next run skips it |
| Sync turned off | the copy is deleted (owner choice 5) |
| Connector removed | `sources/<connector>/` and its forgotten ids go with it; the removal sheet lists them |
| Key refused | sync paused, the copy kept and shown stale |

## Sinks

| Direction | Card offers | In a tainted chat at Allow | In an unattended task |
|---|---|---|---|
| `draft` | once, this run, always | runs (#112) | runs at Allow |
| `change`, undoable | once, this run, always | runs (#112) | runs at Allow |
| `change` | once, this run, always | asks (rule 8) | parks |
| `change`, irreversible | Allow once, Deny | asks | parks |
| `send` | Allow once, Deny | asks | parks |
| `run` | once, this run, always | asks | parks |

Until #112 lands, every draft and change in a tainted chat asks.

**The send rule.** A tool is a send when its sealed direction is `send` or its name says one. It is held at Ask for good:
no route, setting, migration or "always" writes Allow, and the card offers Allow once and Deny. Turning it Off is the
owner's. A draft is not a send: no person receives it.

**The card** (#108, #112 rule 4):

| Line | Shows | From |
|---|---|---|
| Who | each `to` argument; "new recipient" when no field the owner typed and no past send holds it; "anyone with the link" for a share link | the call; the sentinel's send history |
| What | the `card_requires` arguments whole, attachments by name and size | the call |
| From where | per argument not typed by the owner: your notes, `<connector>` read at a time, a web page, unknown; "from outside" on an outside fact | read prints, thread receipts, claim labels |
| Through | the connector, the account it acts as, the host | the spec |
| Undo | "Can't be undone", or the undo tool's name | `irreversible`, `undo` |

**Undoable or not.** A `draft` is undoable: the owner deletes it. A `change` is undoable only when its entry names `undo`
or the app keeps a trash the entry declares. A change the checked list marks `irreversible` (delete without trash, a lock,
a garage door) is held at Ask (owner choice 2). Any other change keeps today's rule: Ask, Allow after a warning.
A server's `destructiveHint` shows on the card and holds nothing. The framework draws the undo; it builds no Undo button.

## Custom connectors

| Path | What you give | Tier | Checked by |
|---|---|---|---|
| `line:` | your server's `npx`, `uvx` or `docker run` line | `high` (inferred) | admission at install |
| `package:` | an Agent Plugin tarball by URL and sha256, with `io.openassist/permissions.json` | `high` (unreviewed) | `openassist connector check` offline, admission at install |
| `registry:` | a name on the official MCP Registry | `high` (inferred) | admission |
| `checked:` | a PR to `config/plugins/checked/`, one entry, read by the list's rules | the entry's | review, `test_checked_catalog.py` |

A package is the path that declares directions, `to`, `data` and `sync`; a line or a registry name gets inference and every
tool at Ask. `openassist connector check` is today's `openassist plugins validate` (`core/cli/plugins_author.py`),
extended to the new fields: every send has `to`, every `undo` names a tool, `sync` names a declared read.

**Trust and the sandbox** are [plugins](plugins.md)' as they stand: one hardened room, secrets as files, its own
smokescreen proxy, each home host a pinned `lan` entry, every call ticketed. They guard against the connector's code,
not the model (#112); `runc` shares the host kernel on every tier.

**A skill is not a connector yet.** A skill alone has no tools and no reach: it is instructions, admitted by its hash
([skills](skills.md)). Inside a package it rides on that connector, instruction-only, its `allowed-tools` cut to the
connector's own tools. A skill whose `scripts/` must run does not fit: write an MCP server instead.

**One connector per app.** A connector fronting several apps is allowed only as a custom connector, at the high tier.

## The rename

**Rule:** a name only code reads is renamed; a name written into a row, a ledger, an audit line, a ticket, the vault or
a format someone else writes keeps its spelling (owner choice 3).

| What | Today | After | An existing install | Alias, one minor | Test |
|---|---|---|---|---|---|
| OAuth words | `core/plugins/connectors/`, `config/connectors/`, `tests/connectors/` | `accounts/` in each | code and shipped files | none | import-linter, the custody test |
| Python | `core/plugins/` | `connectors/` under `core/` | code only | none: nothing outside imports core | `strict_packages.json`, `package_surface.json`; a test that no source names the old package |
| Shipped config | `config/plugins/` | `connectors/` under `config/`, after the line above | in the image | none | `test_checked_catalog.py`, `shipped_checked_test.go` |
| Policy store | `<policy dir>/plugins/`, with `switched-off/` | `<policy dir>/connectors/` | the console renames it at start, under the store's `.lock`, before the sentinel reload: one `rename(2)`, nothing copied | readers (sentinel, broker, hostd) take `connectors/`, else `plugins/`; both present is every connector off, `store_ambiguous` | hashes unchanged; fallback; refusal |
| Stored directions | `write` | `change`, or `draft` for #123's `DRAFTS` | re-sealed at start with one activity line | both read `write` as `change` | Python and Go |
| Go sentinel | `pluginfile.go`, `pluginrule.go`, `PluginsDirName`, `/healthz` `plugins[]` | connector names, `connectors[]` | none | `/healthz` carries both keys | `healthz_plugins_test.go`, renamed |
| API | `/plugins/*`, `/chat-plugins/*`, `/spaces/{name}/plugins`, `/connect/*` | `/connectors/*`, `/chat-connectors/*`, `/spaces/{name}/connectors`, `/accounts/*` | token scripts | old paths, same handlers, a `Deprecation` header; hostd's `/v1/connect/callback` stays for good: owners registered it at the provider | each old path answers as its new one |
| Console | `/plugins`, slot `plugins`, `frontend/src/surfaces/plugins/` | `/connectors`, slot `connectors` | bookmarks | old paths redirect | a route test |
| CLI | `openassist plugins validate, pack, pin, seed`; `openassist connect` | `openassist connector check, pack, pin, seed`; `openassist accounts` | owner scripts | old verbs run, with one notice line | `tests/cli/` |
| The lab file (the owner's) | key `plugins` | key `connectors` | read both; both present is a refusal naming the file | `plugins` read, Today says rename it | `core/lab.py`'s tests |
| A job's field | `connector` (an OAuth slug) | `account` | authored jobs | `connector` read as `account` | scheduler tests |
| Docs | `plugins.md` here and in the manual | `connector-rooms.md`; manual `connectors.md` | links | redirect stubs | `test_docs_site.py` |
| **Kept** | tables `plugin_changes`, `plugin_everywhere`, `plugin_key_refused`; `rooms.db`'s `plugin` columns; rules `PLUGIN:*`, `plugin-tool-off`; job `plugin-install`; skill source `plugin:<name>`; `mcp__<name>__<tool>`; vault mounts; `plugin.json`, `io.openassist/permissions.json`, a space manifest's `plugins` | | | | a repo test lists them, so no sweep renames one |

**Size.** About 1,150 files: Python 9,200 mentions in 670 files (285 outside `core/plugins/` import it), Go 2,050 in 130,
TypeScript 5,060 in 310, docs 35. Nearly all mechanical: committed as the sed script plus its output, reviewed by the
script. Hand-written: about 500 lines (store move and fallback, re-seal, route aliases, `/healthz`, CLI notices,
redirects, the kept-names test) and their tests. Four PRs, about two builder days: accounts, the rename (on an empty
merge queue, since it conflicts with every branch), the framework fields, sync. It ships at 0.3.0; aliases go at 0.4.0.

## App connectors (#110)

Each is one checked-list entry around a community MCP server, in the homelab pack: no code of ours. A server is taken
only if it passes the list's read ([plugins](plugins.md), "How an entry gets on the checked list"); if none passes, the
app is not offered and the row stays open.

| | Document archive | Photo library | Home hub |
|---|---|---|---|
| Reach | one `lan` entry, `archive.home.arpa`, https with `tls.pin` | `photos.home.arpa`, the same | `hub.home.arpa`, the same |
| Account | a token, read-only where the app offers one | a token | a token |
| `data` | `by: others` | `by: owner`, `sensitive: true` | `by: owner` |
| Reads | search, a document's text, tags | search by person, place and date; albums | device states, history |
| Draft or change | add a tag, `undo` remove it | make an album (`draft`) | a light, `undo` the other state |
| Irreversible | delete | delete | a lock, a garage door |
| Send | none | share a link: Who reads "anyone with the link" | none |
| Sync | titles, dates, tags every 6 hours; IDs and account numbers marked | none: live only, area sealed | none |
| Watch rule | none | none | the door's state every 5 minutes as a block |

Addresses ship as placeholders (`10.255.255.x`) until the lab file names them ("Needs setup"). "Door open more than 10
minutes" needs a condition on a watch result, which spaces do not have yet: the block shows the state and the time it
changed. #40's second entry, a hypervisor, follows the same table.

## Done when

- [ ] Every decision below is ticked by the maintainer before the first code PR.
- [ ] **Accounts:** the OAuth words, `config/connectors/` and `core/plugins/connectors/` are accounts; the mount name holds.
- [ ] **Rename:** each row of the table, with its alias and test; an install of 0.2 updated to 0.3 keeps every connector,
  position, folder, key and grant, walked on a throwaway instance.
- [ ] **Fields:** `draft`, `change`, `run`, `to`, `undo`, `irreversible`, `data` in the block, the spec, the schema and the Go
  reader; the re-seal; `openassist connector check` refuses a send with no `to`.
- [ ] **Sinks:** the table above holds in gateway and core tests; the card's Who, From where and Undo lines are in
  `frontend/tests`.
- [ ] **Sync:** a checked entry's titles land under `sources/<connector>/`; no model call is made; a forgotten item stays
  forgotten; Remove deletes the copy; the footprint is measured over the synthetic month.
- [ ] **Custom:** a package with its own server installs at the high tier, every tool at Ask, and passes the check.
- [ ] `docs/security.md`, the manual and the glossary say connector, source, sink and account, one sentence each.

## Out of scope

- A connector of our own, or a fork of a community server.
- Remote MCP transports (HTTP, SSE): stdio only, as today.
- Kafka Connect's machinery: workers, offsets, converters, exactly-once delivery.
- A source feeding a sink with no turn between them.
- Sync bodies, sync history, and sync writing claims.
- A condition language for watch rules; an Undo button that calls the reversing tool.
- New taint rules beyond #112, and a sandbox stronger than `runc`.

## Owner choices

1. **Home apps' layer (#110).** (a) **Recommended:** one connector per app, its own host, key and data class, the
   smallest blast radius; a gateway for several apps only as a custom connector at the high tier (#101). (b) One
   checked gateway connector for several apps: one install, one key for all.
2. **An irreversible change.** (a) **Recommended:** held at Ask like a send, Allow once only, marked only by the
   checked list; #110 asks it for a lock. (b) Ask by default, Allow after a warning (today's hold, which Allow sets aside).
3. **Stored spellings.** (a) **Recommended:** keep every name written into rows, ledgers, audit, tickets, the vault
   and outside formats, so old evidence stays readable. (b) Numbered migrations rename tables and rules, and every
   reader takes both spellings for good.
4. **A `by: owner` source and taint.** (a) **Recommended:** it still taints, as every connector read does; a folder
   or a photo can hold anyone's words, and sends ask anyway. (b) A checked `by: owner` source does not taint.
5. **Sync turned off.** (a) **Recommended:** the copy is deleted, since a later sync rebuilds it and nothing unused
   is kept. (b) Kept until Remove.
6. **How a turn finds a synced item.** (a) **Recommended:** `memory_search` with a `source` argument, searching only
   that connector's copy and marking the run outside first; no new tool. (b) One search tool per connector. (c) Space
   blocks only.
7. **An app whose MCP server is its own HTTP endpoint.** (a) **Recommended:** wait for a community stdio server that
   passes the list's read. (b) A community stdio-to-HTTP bridge as the room's image, at the high tier.
