# Plugins · rooms, admission and per-tool control

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

Terms: [glossary](../glossary.md).

A plugin is someone else's program that gives the assistant new tools: an MCP server (the Model Context Protocol, the open
standard for tool servers), alone or inside an Agent Plugin package (a folder with `plugin.json`, `mcp.json` and skills). You
install one from the Plugins page, either from the list of plugins this build has checked or from a source you type. Each
plugin's server runs in its own sealed container, a **room**, that holds only the secrets and reaches only the hosts the plugin
declared and you accepted. Every tool call it gets goes through the gateway first, and you set each tool to Allow, Ask or Off.

**Owns:** `core/plugins/` (admission, the install card, the plugin store), `core/rooms/` (the rooms broker, the one Docker
socket holder), `core/workload/` (the spec and room vocabulary both share), `core/rooms/bridge/` (the MCP client process),
`core/tools/mcp.py` and `core/tools/mcp_session.py` (the agent's side of a room), `core/lab.py`, `config/plugins/`,
`config/risk-profile.json`, `contracts/workload-spec.schema.json`, `core/api/v1/plugins_*.py`, `frontend/src/surfaces/plugins/`
**Does not own:** credential custody and the consent flow ([2 · Tools](2-tools.md): hostd and `core/plugins/connectors/`), whether a call
is allowed beyond a plugin's own rules ([3 · Gateway](3-gateway.md)), how a call is chosen ([4 · Loop](4-loop.md))
**Contracts:** [`plugin.schema.json`](../../contracts/plugin.schema.json), [`permissions.schema.json`](../../contracts/permissions.schema.json), [`checked-list.schema.json`](../../contracts/checked-list.schema.json), [`workload-spec.schema.json`](../../contracts/workload-spec.schema.json), [`room-secret-layout.schema.json`](../../contracts/room-secret-layout.schema.json) and [`room-oauth-grant.schema.json`](../../contracts/room-oauth-grant.schema.json) (reference: [extend/reference](../reference/contracts/README.md))

This page is the one home for these packages' rules; [`core/rooms/bridge/README.md`](../../core/rooms/bridge/README.md) and
[`core/workload/README.md`](../../core/workload/README.md) add the bridge's and the shared spec's file maps.

---

## Where it is now

```
browser ─► console   installs, files the cards, writes <policy dir>/plugins/<name>/{spec,tools,settings}.json
agent   ─► sentinel  reads the plugin store, decides each call, mints the room-start and plugin-call tickets
agent   ─► rooms     the broker: images, rooms, each call; the only process with the Docker socket
rooms   ─► bridge    speaks MCP to the room's server; no network, no socket of the engine
rooms   ─► hostd     hands a room its secrets on the start ticket; mints OAuth access tokens
rooms   ─► room      uid 65520, no capability, read-only root ─► its own smokescreen proxy ─► its hosts
```

### What a plugin declares

A plugin is described by a **block** (`io.openassist/permissions.json` in a package, or the entry on the checked list), parsed
strictly and closed (`core/plugins/domain/block.py`): the image, the exact hosts it reaches, its secrets (`token`, typed by you;
`oauth`, minted from a sign-in), its folders, and per tool a `direction` (`read`, `write` or `send`), an optional `default` that
can only tighten to `ask`, and `card_requires` (the arguments an Ask card must show). Launch fields live in the package's
`mcp.json`, never in the block. Where a server has no block, inference fills hosts and secrets from its registry record and
`config/plugins/known-hosts.json`, marks each inferred field on the card, and floors the plugin's tier at `high`
(`core/plugins/domain/infer.py`, `risk.py`).

At accept the console seals all of it into a `WorkloadSpec` (`contracts/workload-spec.schema.json`) with **pins**: the image
digest or the built tree's hash, the source's digest, and a hash of every tool the server advertised.

### Install from the UI

Four sources, all through `POST /plugins/install {source}` (`core/api/v1/plugins_install.py`):

| source | what it is |
|---|---|
| `checked:<name>` | an entry of `config/plugins/checked/`: the plugins this build vouches for, each with its block, its image pinned by digest or version and a fixed tier. Today: `filesystem`, `documents`, `google-workspace`, `github`, `obsidian`, `browser`, and home-network plugins that need setup (below) |
| `registry:<namespace/name>` | a server of the official MCP Registry, found by a search of its name (`GET /plugins/registry?q=`) and installed by its exact name (`GET /plugins/resolve?name=` previews one), narrowed to one npm package at one exact version over stdio (`core/plugins/domain/registry.py`) |
| `package:<https URL>#sha256=<hex>` | an Agent Plugin tarball you paste, pinned by its sha256; its card names the host and says nobody reviewed it, and it is floored at `high` |
| `line:<pasted line>` | the `npx`, `uvx` or `docker run` line a server's README gives, or an `mcpServers` block naming one server (`core/plugins/domain/paste.py`): pinned to one exact version (the package registry's latest when the line names none) or an image digest, its env values dropped (each name becomes a vault field), and installed through the registry path with no host or folder and every tool on Ask (`tests/plugins/test_paste_install.py`) |

The Marketplace tab (`frontend/src/surfaces/plugins/Marketplace.tsx`) searches the checked list and the registry by name: one
`registry_search` through the edge as the `plugin-install` job, whose sentinel row admits
`GET /v0.1/servers?search=<one value>&limit=100&version=latest` and no other shape (`config/policy.json`); each server found is
read as its install would read it (`core/plugins/app/resolve.py`). A fetch starts only from a source you typed or tapped, never
from an install an agent proposed.

The install's page (`/plugins/install/<job>`) names what it is doing ("Adding …", "Updating …"), what it pulls or builds and for how long.
Nothing is written before the card, so **Cancel** (`POST /plugins/install/{job}/cancel`) stops the job at its next step,
and a pull under way finishes and is left unused; from the card on, the card's own Cancel says no.

The install runs in the console, never the agent, under the `plugin-install` job. The broker pulls or builds the image
(`oci` by digest; `npm` and `pypi` from a lock, with a checked `pypi` entry shipping its reviewed lock under
`config/plugins/locks/`), then starts an **install room** with no host, no secret and no folder, only to list the server's
tools. What the broker reports (image key, tool list, pin) is the only source of the spec's pins. The console then files one
**install card** (`PLUGIN:install`): hosts, sign-in scopes, secrets, folders, every tool with its description, direction and
starting position, the tier and the rule that set it, inferred marks, and Can and Can't lines rendered from those fields by a
template (`core/plugins/domain/installcard.py`), never written by a model from the server's own text.

On screen (`frontend/src/surfaces/plugins/CardView.tsx`) the tier sets the effort and never removes a position: a low card is
open and one tap; a medium card enables Install once Hosts and Tools were opened; a high card waits for every section that holds
something (folders aside) and starts every tool at Ask. An Allow on a tool that is not a plain read shows the plugin page's
warning, and the tap carries only the positions you changed (`postures` on the decide). A plugin's page (`/plugins/<name>`) is
the card made permanent, every switch live (`frontend/tests/plugin-install-card.test.tsx`).

Your tap (`core/plugins/app/accept.py`) re-checks the card against the console's own record of the install and re-scores the
tier (a tier that moved refuses), writes the three store files, registers the package's skills under `plugin:<name>`
(instruction-only: `scripts/` are listed, not loaded), starts the sign-in for any `oauth` secret not yet held, and has the
sentinel reload.

**The plugin store** is `<policy dir>/plugins/<name>/{spec,tools,settings}.json`, written by the console alone, each by rename as
`{"body", "sha256"}`, `settings.json` last with the hashes of the other two (`core/plugins/adapters/policystore.py`). Every other
process mounts it read-only. A file missing, torn or off its hash is a plugin that is **off**: nothing offered, nothing started.

**Update** runs only on your tap (`POST /plugins/{name}/update`), from a sheet that first says what it changes (`GET
/plugins/{name}/update`: the versions and what each runs, and what the checked entry now lets the plugin do, in the card's lines). The source is the origin the sealed spec records, read again;
the install room lists the new pin's tools; `core/plugins/domain/growth.py` compares the two specs. If anything grew (a host, a
scope or secret, a folder or a wider mode, memory access, a tool that is not a read, a higher tier, a dropped `card_requires`)
it files a `PLUGIN:update` card; otherwise it writes at once with a line in the plugin's activity. Your positions carry over.
Nothing auto-updates.

**Remove** (`GET /plugins/{name}/removal` reads what it would do, `DELETE /plugins/{name}` does it) stops the rooms, deletes the
files (`settings.json` first, so the plugin reads as off from that moment), its skills, its image if no other plugin runs it,
and its Google grant only when no other plugin still names it. A call still running is `409 call_running`. Removal needs no
approval: withdrawing reach is never gated.

### The sealed room

A plugin's server runs in a room the agent asks the broker to start on the plugin's first call in a turn, and stops when the
turn ends (`core/tools/mcp_session.py`). No server process ever runs in the agent container
(`tests/architecture/test_no_mcp_process_in_the_agent.py`).

- **Ticketed start.** The agent derives the room from the store (`core/plugins/app/roomspec.py`, no image and no folders) and asks
  the sentinel for a room-start ticket on its digest. The broker names the image from the store, fills the folders from
  `settings.json` only when the posted spec matches the stored one, and asks hostd for secrets; hostd spends the ticket,
  re-derives the room from the stored spec, and answers only on a matching digest (`hostd/routes/roomsecrets.py`).
- **Secrets are files, never environment.** Each is a 0400 file on the room's tmpfs (`core/workload/layout.py`); a variable the
  server needs is exported by the gate script just before it runs the server, so `docker inspect` shows none. The broker strikes
  the room's own secret values from every answer.
- **Hosts.** A room with no hosts has no network at all. One with hosts gets an internal network whose only peer is its own
  smokescreen proxy, whose ACL is exactly the spec's hosts (`core/workload/egress.py`): a process that ignores the proxy
  variables has no route. A checked or registry plugin's hosts must also be on the sentinel's `egress_allowlist`
  (`config/policy.json`) or the plugin is off (`host_not_admitted`); a package's own hosts are admitted for its room alone by your
  tap, and never widen the agent's own `web_fetch` reach. Every connection is kept as a row in the broker's audit file
  (`egress` in `rooms.db`, 90 days).
- **Hardening.** Every room gets the same shape whatever it asked for (`core/rooms/adapters/recipe.py`): uid 65520, no capability,
  no new privilege, read-only root, bounded memory, processes and CPU. Host networking, named networks, privilege and added
  capabilities are named refusals (`core/rooms/domain/policy.py`). Every install seals Docker's default runtime, `runc`, which
  shares the host kernel; no tier picks another. `runsc` (gVisor) or `kata` runs only if you install it on the engine and pick it in
  Settings › Advanced (it must be one the engine lists, `runtime_not_listed`); neither is shipped or tested.
- **Folders.** You pick the host folder; the plugin's spec sets the path and the widest mode. The broker re-checks every folder at
  every start (`core/rooms/domain/mounts.py`): system places, the engine's own state, hidden folders of a home and `~/Library`,
  links on the way, and on Docker Desktop anything outside your home are refused. A high-tier plugin's folders are read-only.
  A write to a read-only folder is refused before any card (`core/tools/folders.py`); the chat then shows a notice naming that folder
  and, where the plugin declared it read and write, "Allow changes in <folder>", which widens that one folder on your click through the
  Folders setting's route (`PUT /plugins/{name}/settings`), behind your password (rt-31). The folder is read from the refused call's record,
  never from the model's words. After outside text (`folder_read_only_outside`; your own memory head is not outside) the button carries a
  warning. Once widened, "Try again" sends a fixed sentence once, while the chat is idle.
- **The stdio bridge.** The broker attaches to the room's stdio and passes the stream's descriptor to the `bridge` service
  (`core/rooms/bridge/`), which runs the official MCP SDK's client over it under a deadline and a byte cap, one child process per room,
  at most `MAX_ROOMS` (8). The bridge has no network and no Docker socket, so a hostile server's bytes are parsed by a process
  with no authority over the engine.
- **Lifetime.** A room is stopped at the turn's end, at 50 minutes if it holds a secret (a Google access token lives an hour, and
  a room never outlives its token), or when idle (`core/rooms/app/sweep.py`).

### How each tool call is mediated

The agent offers `mcp__<plugin>__<tool>` for every pinned tool whose position is not Off (`core/tools/mcp.py`). Each call then
passes the sentinel's `rulePluginPosture` (`gateway/internal/policy/pluginrule.go`):

- **Off** refuses, whatever was offered or tapped.
- **Ask** files a card with the call's arguments; your Ask outranks the machine-wide pause. A call missing an argument the spec's
  `card_requires` names is refused before any card, so a draft's card always shows its recipient, subject and body.
- **Allow** lets that tool run without a card. Your global settings still apply: if you set all writes or all sends to ask or
  deny, the tool follows that. A tool that changes something, in a plugin that can reach a host, also counts as a send
  (`gateway/testdata/plugin-levers.json`, which `core/plugins/domain/levers.py` is pinned to). The egress rules and the checks on
  another plugin's strings still apply ([3 · Gateway](3-gateway.md)).

**The legs.** A card and a plugin's page show which legs of the "lethal trifecta" a tool has (`core/plugins/domain/legs.py`):
*private* (the plugin holds a secret or a folder), *untrusted* (a read tool of a plugin that reaches a host, since outside text comes
back) and *exfil* (any tool of a plugin that reaches a host, since any argument can leave through it). A host is a public name in
`egress` or a LAN entry in `lan`. A tool with all three legs is the one to keep at Ask.

**Where a tool starts** (`core/plugins/domain/effects.py`): a read at Allow, everything else at Ask, and every tool of a high-tier
plugin at Ask. On low and medium tiers a server's own `readOnlyHint` decides which of its unlisted tools start at Allow, and only where the checked list vouches for the server: off it, the tool is a write ("server says read-only; not checked"), and installs made before that are rewritten at start (`core/plugins/app/unvouched.py`). A server's annotations are hints: an unlabelled tool is a write, and a label never lowers a direction the checked
list set. Only you set Off. Allowing a write, send or destructive tool answers a warning first and is written only when you
confirm (`PUT /plugins/{name}/tools/{tool}`). A send to people, or an `ask_only` tool, can never be put at Allow.

**The risk profile is data.** `config/risk-profile.json` is an ordered list of rows; the first whose `when` matches sets the tier
(`low`, `medium`, `high`), and the card names the row. After the rows, two rules sit in code (`core/plugins/domain/risk.py`): an
inferred field, or a package nobody reviewed, floors the tier at `high` (`FLOOR`). Settings › Advanced may override the tier and
the runtime per plugin, and each change is a line in the plugin's activity (`plugin_changes`, the newest 200 per plugin). The tier
sets where tools start and whether folders may be written; it never removes a position.

**Each call carries its own ticket.** An Allow, or your tap on the card, mints a plugin-call ticket bound to the tool, a
fingerprint over the exact arguments, the trace the room started under, the room's boot id, an expiry and a nonce. The broker
checks every claim before the bridge is asked (`core/rooms/domain/ticket.py`), so a tap approves exactly the call the card showed
and no other. A plugin call in a turn that started no room for that plugin is refused.

**What comes back is data.** The broker strikes secrets and filters codes and links from the answer
(`core/rooms/domain/answer.py`). The agent posts the answer's strings to the sentinel's `/turns/answer`, so the model may send a
plugin's own strings (a message id, an address) back to that plugin without a card; anything else crossing between plugins asks
(`gateway/internal/policy/plugin_answers.go`).

**Test** (`POST /plugins/{name}/tools/{tool}/test`, `core/plugins/app/tooltest.py`) runs one read at Allow with no model, from the owner's
signed-in browser only: the space-watch path (`core/tools/watchread.py`), so the sentinel decides it as a read and the broker calls the room
as for a model. A write, a send, a destructive read, Ask and Off have none, and the server refuses them before anything starts. The answer
is cut at 4,000 characters, written out by the card's character rules, and kept nowhere; the plugin's activity gets one line with the outcome. An argument is a field only when its name is an identifier, else the form is one JSON box, so no label is the plugin's words; one test runs per plugin.

### Drift

A room's tool list is checked against the pin at every start. A list that differs stops the room (`drift`,
`core/rooms/app/broker.py`), and for the rest of the turn the plugin offers nothing and tells the model to review it on the
Plugins page (`core/tools/mcp_session.py`). The broker keeps that refusal and the plugin's page shows it as its last refusal.
Accepting the new list is an Update, which files a `PLUGIN:update` card when the plugin grew.

### The LAN exception

A room may reach a host on your own network only through an entry you approve: the spec's `lan` list
(`core/workload/lan.py`), each entry `{host, address, port, scheme}`, exact, no range or wildcard, at most 8. For example
`{"host": "printer.lan", "address": "10.0.0.1", "port": 443, "scheme": "https", "tls": {"pin": "sha256:…"}}`.

- **The address** must be RFC 1918, unique-local IPv6, or `100.64.0.0/10` (mesh VPNs): never loopback, link-local (the cloud
  metadata range), multicast, unspecified, or an address of the Docker engine (refused at parse for the default ranges, and
  checked against the engine's own subnets at every start).
- **Only that room's proxy** allows it: the exact host in its ACL, the `address:port` as smokescreen's `allow_addresses`, and the
  name as the proxy's own `/etc/hosts` line, so it resolves to the pinned address and nothing else. The same address on another
  port is refused. The sentinel's and edge's dial check is not widened: `web_fetch` and search still refuse every private address.
- **Shown on the install card** in its Can lines and Hosts section (`frontend/src/surfaces/plugins/Lan.tsx`). A changed address,
  port or certificate is growth, so a new card.
- **Certificates.** Every `https` entry carries `tls.pin` (the leaf's sha256) or `tls.ca` (the one CA that issued it). For a pin,
  the broker reads the host's certificate with a one-shot of its own at every start and refuses the start unless it matches
  (`core/rooms/app/pinned.py`); the room then trusts that one certificate (`core/workload/trust.py`). Specs that name a
  verification-off switch (`NODE_TLS_REJECT_UNAUTHORIZED`, `--insecure` and the like) are refused at parse.
- **Clear text.** A plugin that holds a secret may not use `http`; `ssh` is allowed on port 22 only, from the checked list only.
- **Logged.** The broker's audit file keeps a `lan` column on every room started with an entry and a row per connection, for 90
  days. The tap also writes a line to the plugin's activity, which the agent's database can write, so it is a record for you and
  not evidence.

Checked entries that reach a home network ship placeholder addresses (`10.255.255.x`). The real ones come from a lab file outside
the repository (`OPENASSIST_LAB_FILE`, shape in `config/lab.example.json`, read by `core/lab.py`); until it names a plugin, that
plugin is shown as "Needs setup" and cannot be installed.

### Documents

The checked `documents` plugin turns a PDF, Word, PowerPoint or Excel file in a folder you pick into text: Microsoft's
`markitdown-mcp` (MIT) from PyPI, checked at its wheel's sha256 with a shipped lock. Its one tool, `convert_to_markdown`, is a read.
Its room reaches no host and holds no secret or memory, and your folders are mounted read-only at `/mnt`, so a hostile file has
nothing to steal and nowhere to send it. Scanned PDFs (OCR) are not read; that is a separate plugin, not shipped.

### Google Workspace sign-in

Mail and calendar come through the checked `google-workspace` plugin: `workspace-mcp==2.2.1` from PyPI (upstream
`taylorwilsdon/google_workspace_mcp`), with `pysocks` so its HTTP client honours the room's proxy. Its room reaches
`gmail.googleapis.com` and `www.googleapis.com`, and not `oauth2.googleapis.com`.

- **One consent.** `config/connectors/google.json` is the consent manifest the card shows verbatim: `gmail.readonly`,
  `gmail.compose`, `gmail.send` and `calendar.readonly`, with three levels you pick before
  Google's screen. The picker starts at Read, on the page and the install card.
- **Raising** goes to a named level, from the page; hostd keeps the old grant until the new one lands.
- **A partial grant is kept.** Google lets you untick scopes. A grant that holds `gmail.readonly` (the manifest's `required`) is
  connected; each tool is sealed with the scopes it needs (`core/plugins/domain/grants.py`), and a tool whose scopes the grant
  lacks is "Off · not granted" whatever you set, until the grant returns. Below the floor or wider than the card is a reconnect.
- **The room gets an access token, nothing more.** hostd keeps the refresh token in its own encrypted store and, at each room start,
  mints a one-hour access token, laid out as `/tmp/creds/{{account}}.json` with `refresh_token: null`. The refresh token and the
  OAuth client never enter a room, so when the hour ends the server fails closed; the 50-minute room cap keeps that to a revoked
  grant. A tool answer that is exactly the proxy's refusal of a refresh is read as a token no longer good, and the room is let go.
- **Positions.** Reads start at Allow; `send_gmail_message` (a send) and `draft_gmail_message` (a write) start at Ask with
  `card_requires: ["to", "subject", "body"]`. A tool's position limits what the model can ask for; the plugin's own code holds a
  token with every scope you granted (hostd refreshes with no narrower `scope`).
- **What the server can do beyond Google.** Read at 2.2.0: `draft_gmail_message` can forward a message (`forward_message_id`) and
  fetch any URL for an attachment (`attachments`), and the source also names `openidconnect.googleapis.com` and
  `accounts.google.com`. The room's host list is what stops those fetches.
- **Disconnect** forgets the credential; Google's grant is revoked only when no other consent uses the same OAuth client. Disconnect first to go down a level.

### Rules by package

**Admission (`core/plugins/`).**
- The block parse (`domain/block.py`) is closed: a plugin may not take a reserved route name (`RESERVED`: `vault`, `install`,
  `checked`, `resolve`, `registry`, `add`, `discover`); the `read` direction comes only from the checked list; `ask_only` is sealed
  into the spec, so no setting, card or "always" puts that tool at Allow (`postures.set_posture`, `effects.chosen`), and an update
  that drops it is growth. Launch fields are parsed once, by `domain/launch.py`: `mcp.json`, a one-token command, no shell.
- A package (`domain/package.py`, `tarball.py`) must hash to the typed pin and hold only files and folders; it is unpacked in
  memory. One server per package, no space beside a server, no sign-in; a space and no server is a space-only package at tier
  `low`; `{{account}}` is the checked list's alone (`app/lint.py`). Authors run the same checks offline: `openassist plugins validate`.
- A registry record (`domain/registry.py`) must be one npm package at one exact version, over stdio, needing no argument only
  the owner could give. The program is the package's own `bin` on `node`, never `main` and never `npx` (`registry_entry.py`).
- A **folder slot** (`domain/slots.py`, `core/workload/slots.py`): a declared file with `many: true` is a directory in the room,
  never itself a mount. Each folder the owner adds stands at `<path>/<name>` (one clean component; `-2`, `-3` on a clash), at most
  `MANY_MAX` (8), each at or under the slot's mode. A spec has at most one slot and no other path at, above or below it. Folders
  are added and taken back one at a time (`POST` and `DELETE /plugins/{name}/folders`); making a path a slot is growth.
- Accept acts on the console's own record of the install, never on the approvals row, which the agent's side can write; a
  restarted console withdraws the install cards it forgot (`core/security/audit.py`, `withdraw_forgotten_installs`). Remove
  forgets the typed tokens the vault keeps for that plugin and source (`Vault.forget`).
- The store writer (`adapters/policystore.py`) names the `rev` it was built from and refuses with `ConflictError` if it moved,
  under a `flock`. A tool with no position or direction makes the plugin off. On a high tier a folder is `ro` whatever is asked.
- The folder picker (`GET /folders`) is the broker's listing under a mount's rules; the console holds no host folder. The broker
  reads the store through `adapters/roomstore.py`, so rooms code imports no plugin module.
  `tests/contract/test_workload_spec_schema.py` pins the spec's enums and patterns.

**The broker (`core/rooms/`).**
- It has no port and no network. `deploy/uids.table` names its callers and `domain/grants.py` gates each route: images, folders
  and a plugin's last refusal are the console's, a call is the agent's, a room start either's. The Docker socket is mounted into
  it alone (`tests/deploy/test_rooms_service.py`), and `adapters/engine.py` is the only module that calls docker-py.
- A `RoomSpec` (`core/workload/spec.py`) is closed; its digest is canonical JSON minus image, mounts and `spec_digest`, which the
  broker chooses. `network`, `privileged` and `cap_add` exist only so that setting one is a named refusal. A host is an exact
  lowercase name: no port, wildcard or address, nothing private by name (`core/workload/egress.py`).
- Folders (`domain/mounts.py`) are refused at or under `SYSTEM_PLACES` (`/proc`, `/sys`, `/dev`, `/etc`, `/boot`, `/run`,
  `/var/run`, `/var/lock`, `/tmp`, `/root`), the engine's socket, data root and `ENGINE_STATE`, a volume, another plugin's folder,
  or a path not absolute and normalised; then a pinned busybox looks at each on the host: a link on the way is `mount_link`, an
  unclear answer `mount_unchecked`.
- `run_once` is the broker's one other door: a room of its own (the gate volume's fill, a folder look or listing, a lock or
  package fetch, a certificate probe), run to its end under `policy.check_own`, audited and removed. A package fetch is at most
  256 KiB from one host; the console checks its hash. An image with no `/bin/sh` gets the gate from a read-only
  `roomgate-<digest>` volume; every image is tagged `openassist-image:<key>`. A start that fails takes back what it made.
- At boot it takes the data directory's lock, so a second broker is refused (`adapters/datalock.py`), and removes every room the
  engine marks as its own before it answers (`app/reclaim.py`). The sweep stops rooms past their age, idle or with no session,
  removes what no live row names, and forgets rows past `RETENTION_DAYS` (90). A start past the bridge's `MAX_ROOMS` is 503 `busy`.

**A room's egress is witnessed** (`domain/crossing.py`, `adapters/follower.py`, `adapters/egressdb.py`, `app/witness.py`). One
follower thread per proxy reads smokescreen's decision and close lines from a stream opened before the room exists: a stream that
cannot open refuses the start, and one that breaks while the room lives writes a `gap` row and the broker stops the room. A line
not whole in one of the two shapes, or over `LONG_LINE` (64 KiB), is `gap:unreadable`; one over `LINE_MAX` (1 MiB) is not read.
Every log option is named (`recipe.PROXY_LOG`: json-file, 16m, two files, blocking), since a daemon default could drop lines
unseen. Rotation is told by the log's first line (`Loading egress ACL…`, which a room cannot forge): a log that no longer begins
with it is `gap:log_rotated`; a follower still behind at the stop is `gap:stream_behind`; past `ROW_CAP` (2,000) rows,
`gap:row_cap`. `egress` keeps a row per connection keyed by the proxy's id, and `room_calls` each call's window: a connection
belongs to the call whose window holds its opening (`outlived_call` when it closes after). Tests: `tests/rooms/test_crossing_read.py`,
`test_follower.py`, `test_room_egress_log.py`.

## The decisions that bind this

**A room gets exactly what its spec names, and nothing else can reach it.** The worst a bad plugin can do is misuse its own
secret, its own hosts and the folders you gave it. That is why the broker trusts nothing the console or agent computed: it
re-reads the store, re-checks folders and recomputes digests at every start.

**Every start and every call is ticketed.** A room is started on a ticket for its exact spec, and a call on a ticket for its exact
arguments. Rejected: a broker that takes any request from the agent, which would let a compromised agent start a room with
another plugin's secret or replay an approved call with new arguments.

**The bridge is its own process.** Parsing a stranger's bytes in the process that holds the Docker socket would put the host one
parser bug away. A child per room means a flooding room cannot stall another.

**Positions and tiers are data the owner controls.** The store holds Allow, Ask or Off per tool; the risk profile is a file of
rows. All three positions exist on every tier, and Off is only ever set by you. The two floors that must not be argued away
(inferred fields, unreviewed packages) are code.

**Install and update are always the owner's tap, never an agent's proposal.** Unreviewed code does run once before the card, in
the console's install room with no host, secret or folder, because the card needs the real tool list.

**How an entry gets on the checked list.** Beyond the rules in `config/plugins/checked/README.md`, a community server is read for:
an open licence (MIT, Apache-2.0 or BSD); a release in the last six months and a live issue tracker; stdio transport; a lockfile;
credentials taken from a file or the environment, with no sign-in flow of its own; send tools that can be hidden by name; no outbound
host beyond the ones it declares; no telemetry. The source is read for every host it names.

**Rejected alternatives, one line each.** `docker/mcp-gateway` as the room runtime: no hardening fields, and secrets show in
`docker inspect`. A bridge sidecar per room: it needs a shared socket into the room and doubles the containers. The bridge as a child
of the broker: it would keep the broker's uid and its Docker socket group.

**No connector of our own where a community server exists.** The Google consent serves the plugin.

## Known gaps

- Every room runs on `runc` and shares the host kernel, on every tier and every host. A high tier changes starting positions and
  folder modes, not isolation.
- Image builds for `npm` and `pypi` fetch through the engine's network, not a room proxy; the lock, the registry-host check and
  the hashes are the control. A registry or typed package resolved at install says "dependencies not reviewed".
- A package's server runs once, in the install room, before you see its card.
- The plugin row states `drift`, `needs_secret`, `updating` and `failed` are not produced yet (`core/plugins/app/pages.py`); drift
  shows only as the last refusal.
- A block asking for `memory` access is granted nothing ("not available yet").
- A package may not declare an `oauth` secret; only the checked list carries sign-ins.
- `/turns/answer` is the agent process's own report: a hijacked agent could name any string as a plugin's answer and send it back
  to that plugin without a card, and nothing more.
- The LAN exception relies on your tap for the machine's own LAN address, which the parse cannot detect. A plugin's own code can
  switch certificate checks off inside its run; the start-time read of the certificate is the check that holds. A room that pins
  a LAN certificate gets that file as its whole `SSL_CERT_FILE` (`core/workload/trust.py`), so the same plugin calling a public
  https host fails to verify it. The pinned address is allowed for the whole room (smokescreen's `allow_addresses`), not per tool.
- Recalled notes in the model's context can flow into any plugin's arguments; the private-data check that governs that is the
  gateway's ([3 · Gateway](3-gateway.md)).

## How to prove it works

```
uv run pytest tests/plugins tests/rooms tests/bridge -q        # admission, store, broker, bridge
uv run pytest tests/deploy/test_rooms_service.py tests/deploy/test_bridge_service.py tests/deploy/test_lan_exception.py -q
(cd gateway && go test ./internal/policy/ ./internal/egress/)  # posture, levers, lan, package hosts
(cd frontend && npx vitest run tests/plugin-*.test.tsx tests/plugins-*.test.tsx)
```

- The install card and accept: `tests/plugins/test_card.py`, `test_admission.py`, `test_update_grows.py`, `test_uninstall.py`;
  the store: `test_policy_store.py`; the risk profile: `test_risk.py`.
- A room's walls: `tests/rooms/test_every_start_is_ticketed.py`, `test_room_call.py`, `test_secret_files.py`, `test_egress.py`,
  `test_room_egress_log.py`, `test_mount_roots.py`, `test_runtime.py`; the bridge's flood and deadline: `tests/bridge/`.
- The LAN exception: `tests/plugins/test_lan_spec.py`, `test_lan_accept.py`; `tests/rooms/test_lan_proxy.py`, `test_lan_trust.py`,
  `test_lan_audit.py`; `gateway/internal/egress/egress_test.go` (`TestEveryAddressClassALanEntryMayNameIsStillForbidden`);
  `frontend/tests/plugin-install-lan.test.tsx`.
- Google Workspace: `tests/plugins/test_checked_consents.py`, `test_workspace_scopes.py`, `test_tool_grants.py`, `test_levels.py`.
- On a running stack: `tests/deploy/test_journey_plugin_rooms.py` and `test_journey_secret_files.py` (no secret in a room's
  environment or `docker inspect`, no room left after a turn).
