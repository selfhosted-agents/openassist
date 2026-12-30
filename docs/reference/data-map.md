# The data map

Every place the product keeps state: the volume or directory, the file or table, its owner, contents, shape, retention
and disk cost. When a row and the tree disagree, the tree wins. `tests/architecture/test_data_map.py` fails a home the
code enumerates (compose volume, `datadir.derived` path, database, schema directory, gateway ledger, config overlay)
that has no row. Owners are services, with the uid `deploy/uids.table` gives them.

## The write rule

The agent holds no path to anything the console reads to decide something. The agent asks and the console
writes: `POST /courier/memory` (a note change, `core/api/v1/roomdoor_memory.py`), `POST /courier/report` (a run's
report) and `POST /courier/task` (a new, switched-off standing task), in `core/api/v1/roomdoor.py`, with the turn
capability as the credential.

Where the console acts on a folder the agent can write, it acts relative to a handle opened without following
links (`core/util/rootfd.py`: `read_folder`, `walk`, `open_file`, `write`, `remove`): memory snapshots, the memory
write trail, connector skill staging and the proposal and report writes, so a planted link writes and removes nothing
outside. A folder on a volume is made in its parent's shape by `core/util/shape.py`
(`tests/architecture/test_volume_folders_follow_the_shape.py`).

Three residuals stay open:

- **The database.** The state database is read-write for the agent (runs, events, approvals, the memory index), so
  a forged schema version can crash-loop the console, and an approved card's spent mark is a column the agent can
  write, so one approved call could be replayed once. No guard yet.
- **Memory snapshots** stay on `state`, so the agent can plant a whole snapshot
  (`core/memory/adapters/snapshot.py`); the handle stops only a planted link.
- **A resumed leg's** capability is re-minted by the console from the run's rows on `state`. The sentinel keeps
  capabilities in memory only (`gateway/internal/capability/capability.go`), so after its restart it can hold a
  restated scope only against a parent's.

Walls: `tests/util/test_rootfd.py`, `tests/memory/test_snapshot_links.py`, `tests/memory/test_audit_links.py`,
`tests/proposals/test_documents_volume.py` and the mount tests in `tests/deploy/test_compose.py`.

## The volumes

| volume | mounted at | owner (uid) | what lives there | kept |
|---|---|---|---|---|
| `state` | `/data` | console (65541); agent (65544) also writes | the data root: the state database, the capability and model-list caches, per-run scratch | kept. The agent writes `openassist.db` (with `-wal`, `-shm`: its runs, events and index rows) and its own `agent.db`; a row there proves nothing the console relies on (the console's record of presses and clock claims is `/policy/job-ledger.json`) |
| `memory` | `/memory` | console (65541) writes; agent (65544), sentinel read | the owner's memory folder (below); the agent asks for a change (`POST /courier/memory`) | kept; the owner curates it |
| `secrets` | `/secrets` | vault (65543), alone | the credential store, its key and salt, the spend ledger, the custody trail | kept: the only copy of the credentials |
| `audit` | `/audit` | sentinel (65542); console reads | the gateway's chain and ledgers (below) | append-only; kept |
| `memwrite` | `/memwrite` | console (65541), alone | a note's write trail: the daily JSONL, the diffs behind undo, the write locks | 90 days, the undo window |
| `policy` | `/policy` | console (65541) writes; the others read | the owner's runtime rails and the connector store (below) | overwritten in place |
| `anchor` | `/anchor` | console (65541), alone | `anchor.json`: the verified heads of the gateway chain and the vault trail, out of the agent's reach | one file, overwritten at each verification |
| `fileindex` | `/fileindex` | console (65541), alone | `fileindex.db` (below). Mounted nowhere else, so the agent can neither read the text nor edit the exclusion list | derived; kept across a reset; deleting it costs a re-scan and the owner's patterns |
| `skills` | `/skills` | console (65541) writes; agent (65544) reads | `registry/<name>`: installed skill bundles, hashed to their registry row; `staging/<job>/<name>`: a package's skills between install and the owner's tap, cleared when the card ends. A bundle an older install left on `state` is moved here once at start (marker `.legacy-skills-adopted`) | dropped by a reset with `state`; reinstalling the connector restores it, so a backup does not carry it; a few KB per skill |
| `documents` | `/documents` | console (65541), alone | `proposals/`: documents of undecided proposals, skill drafts included (`proposals/skill-learn/<name>/`); `reports/`: a long run's research report, one markdown file. The agent asks the console to write (`POST /courier/report`). A pending skill draft an older install staged on `state` is copied here once (marker `.legacy-drafts-adopted`) | dropped by a reset with `state`; a document lives while its proposal is undecided, a report until the owner removes it |
| `proxylist` | `/proxylist` | vault (65543) writes; its smokescreen reads | `owner-hosts.json`, the owner's model hosts its proxy carries | derived; rewritten on the vault's next call |
| `roomslog` | `/data/rooms` | rooms (65550), alone | `rooms.db` (below) | 90 days past a room's stop |
| `runner` | `/run/openassist` | runner (65533) | one socket | dies with the container |
| `hops` | `/run/hops` | sentinel (65542) owns the parent | one directory per callee, one socket each | dies with the container |

## The state database and its schema

| home | owner (uid) | what it holds | shape | kept / growth |
|---|---|---|---|---|
| `/data/openassist.db` | console and agent, through core | sessions and messages (the transcripts), runs, approvals, notes and their search index (`claim_vectors`: one vector per claim text and model, derived, rebuilt by `memory reindex`, 3 KB a claim at 768 dimensions), jobs, proposal records, installed spaces (`spaces`), each space's layout (`space_layouts`, one row, gone with its space), removed spaces' chat areas (`removed_space_chats`, gone with the chat), template drafts (`space_drafts`, aged out after a day), connectors set for every chat (`plugin_everywhere`), and each watch rule's last result (`space_watch_results`, overwritten each run, gone with its space or rule; a result over 64 KiB is kept as an error, a sentence over 2 KiB is cut) | SQLite; the numbered migrations in `core/db/schema` | kept; growth follows chat volume (a message row carries its text). A space holds at most 16 result rows of at most 66 KiB; its reads add 16 to 4,608 a day (16 rules, every 24 h to every 5 min), each two audit lines (kept), a rooms row (90 days) and, for a connector lent a secret, a `/secrets/vault.jsonl` line |
| `/data/agent.db` (with `-wal`, `-shm`), on `state` | the agent alone writes; the console only reads | `memory_reads`: one row per digest, read, search or refusal of the room's memory door (run, tool, posture, note paths, a hash of the text, never the text) | SQLite; one table made by its one writer (`core/memory/adapters/access.py`), not by migrations | the room sweeps rows over 90 days; about a dozen rows a turn; read by `GET /memory/access` |
| `/data/update/before-update.db`, on `state` | the console's uid alone, in a one-shot container `./install.sh update` runs with the stack stopped (`core/db/update.py`); the directory is 0700 and the file 0600, so the agent, which shares the volume, cannot read it | a copy of `openassist.db` taken just before an update starts the new version; put back, with every approval spent since kept spent, when that version is not healthy | SQLite (SQLite's backup call, one file, no `-wal`); `install.sh` holds its sha256 and a restore refuses a copy that differs | replaced by the next update; one copy, the size of `openassist.db` |
| `core/db/schema` | the image | the migrations `openassist.db` is built and upgraded from | numbered SQL files | ships with the code |

## The file index (`/fileindex`)

| home | owner (uid) | what it holds | shape | kept / growth |
|---|---|---|---|---|
| `/fileindex/fileindex.db` (with `-wal`, `-shm`) | console (65541), alone: its API and its scheduler child (`core/jobs/fileindex.py`) | per folder given to the Files connector (`folders`), its files (`files`: name, kind, state, a hash of what was read), the text of text files in FTS5 (`docs`, at most 120 KiB a file, a line naming a secret left out), and `exclusions`, the owner's never-index patterns | SQLite with FTS5; `SCHEMA` in `PRAGMA user_version`, and a new number drops every table but `exclusions` | derived (invariant 7). One row per folder and file; a file's text is replaced on re-read (a day after the last), a listing redone after six hours. A file gone from its listing, or a folder taken from the connector, leaves at the next listing; rows of a connector no installed space indexes stay until the file is deleted |

## The memory folder (`/memory`)

The files are the memory; any index over them is derived.

| home | what it holds | kept / growth |
|---|---|---|
| `MEMORY.md`, `PERSONA.md` | the curated long-term memory; the owner's prose about who the assistant is | kept; owner-written |
| `PENDING-HEAD.md` | head changes (and person-page writes) an unattended run held for the owner, one line each; never in the memory index (the file index's patterns, `core/fileindex/domain/exclude.py`, are another list) | until the owner keeps or strikes the line |
| `memory/YYYY-MM-DD.md` | the daily notes, one file per day | kept |
| `memory/people/`, `memory/areas/` | one page per person; one note per area of life | kept |
| `sources/` | notes an account synced in: other people's words | while the connection is |
| `/data/memory-snapshots` | whole-tree snapshots taken before a restore or a risky write, one directory each | the memory folder's size each; at most `agent.max_memory_snapshots`, oldest pruned |
| `/memwrite/memwrite-YYYY-MM-DD.jsonl`, `/memwrite/memwrite/`, `/memwrite/locks/` | the write trail (one line per note write), the diffs undo replays, the write locks | 90 days (`core/memory/adapters/write_audit.py` `RETENTION_DAYS`): the daily `call-text-prune` job deletes older days, after which a write cannot be undone |

## The policy volume (`/policy`)

The console writes these; sentinel, vault, agent and rooms read them. None grows with use.

| home | what it holds |
|---|---|
| `policy-overlay.json` | the rails the owner changed (endpoints, MCP servers, extra roots and scopes) over the image's `config/policy.json` |
| `provider-endpoints.json`, `mcp-servers.json` | granted provider URLs; MCP servers the owner added |
| `routing.json` | the model routing the owner changed |
| `authored-tasks.json` | the standing tasks the scheduler runs unattended; the agent asks for a new, switched-off one through `POST /courier/task` |
| `job-ledger.json` | the console's record of Run-now presses (single use) and of clock occurrences, three days back (`job_runs` on `state` proves neither) |
| `client-tokens.json` | OpenAI-compatible client tokens as sha256 and last four characters, and which are revoked |
| `task-terms.json` | the terms the owner agreed for each standing task, which the sentinel mints `task:<name>` against |
| `schedule-overrides.json` | the owner's changes to `config/schedule.json`: which jobs run and when |
| `plugins/<name>/{spec,tools,settings}.json` | the connector store: sealed spec, tools as the server sent them, the owner's postures and folders; each file carries its hash |
| `workloads/<name>.json`, `workloads/derived/`, `workloads/pending/` | accepted specs (the connector pins), their derivations, and a spec held for a waiting card |

## The rooms broker's log (`/data/rooms`)

| home | what it holds | shape | kept / growth |
|---|---|---|---|
| `rooms.db` | a row per room (start and stop), per image built (and whether it has a shell), the last refusal per connector, per connection through a room's smokescreen (`egress`: host, decision and why, bytes, times; a `gap` row where the proxy was not visible) and per call into a room (`room_calls`: trace, span, tool, window) | SQLite, the broker's alone | forgotten 90 days after stop (`RETENTION_DAYS`); at most 2000 connection rows a room |

## The gateway's ledgers (`/audit`)

All the sentinel's (65542); the console mounts the volume read-only. A broken or missing ledger reads as refusal,
never as a fresh start.

| home | what it holds | shape | kept / growth |
|---|---|---|---|
| `gateway-YYYYMMDD.jsonl` | the audit chain: every decision, one file per UTC day | JSONL, hash-chained; the verified head is copied to `anchor.json` | append-only; kept: the custody record |
| `holds` | approvals held for the owner's tap | JSONL ledger | while the hold lives |
| `held/` | one JSON file per held approval, what its card is drawn from | JSON per span | while held |
| `spent-approvals` | the one-tap-one-act deny-list | JSONL ledger, loaded once per process | append-only |
| `taint-ledger` | which traces and sessions read untrusted content, and what | JSONL ledger, replayed at start | entries expire with the taint lifetime; one `tainted` row per trace and a session's posture row never expire (they keep a summary receipt from a run or chat that read outside text, until Start clean) |
| `handles-ledger` | URL handles issued to traces | JSONL ledger | die with their trace |
| `parked/<id>.json` | the exact call a task's run reached an Ask for overnight, for the owner's morning tap; the agent cannot mount it, the console reads it only | JSON per call, at most 30 open (`policy.MaxParksOpen`) | 72 hours (`policy.ParkLifetime`) or until its tap ran the call once |
| `executions` | dispatched calls, so a call never runs twice and one in flight at a crash is never retried | JSONL ledger under an exclusive lock | finished calls forgotten after seven days (`DefaultRetention`) |
| `bridge_token` | retired; the gateway deletes it on sight | one small file | removed at start |

## The credential store (`/secrets`)

The vault service's (65543) home, and the only copy of the credentials.

| home | what it holds | shape | kept / growth |
|---|---|---|---|
| `/secrets/vault/<mount>/<path>.json` | one secret per file, a mount per kind: provider keys, account tokens, the owner's account, a room's secrets | JSON with an AES-GCM envelope in `data` | kept; small |
| `/secrets/.vault-key` | the master key, a sibling of the store so a copy of the store does not carry it | one small file | kept |
| `/secrets/.vault-salt` | the passphrase salt, for a passphrase-sealed instance | one small file | kept |
| `/secrets/vault.jsonl` | the custody trail: every put, get and delete | JSONL, hash-chained | append-only |
| `/secrets/proxy-hosts.json` | model hosts the owner saved with the password (`hostd/proxylist.py`) | JSON | one row per provider |
| `/secrets/spend.db` | the spend ledger (each spend against its ceiling) and the forward record (one row per model call hostd put a key on, no secret; `hostd/forwards.py`) | SQLite, beside the vault directory | spend 13 months (`hostd/spend.py` `RETENTION_DAYS`), forwards 90 days; `/secrets/spend.lock` keeps a second hostd off; pruned at start and at most daily; a start releases only a reservation whose call never reached a provider, and a sent call keeps its estimate until settled |

## Caches, queues and the owner's files on `/data`

| home | what it holds | kept |
|---|---|---|
| `/data/skills/` | only the host default and the legacy source the adopt pass copies from (`PluginSkills.adopt`) | until the pass has run |
| `/data/proposals/`, `/data/reports/` | an older install's proposal documents and reports (a host instance still keeps both here). An old proposal document is read where its row names it, for display only; old reports are not read | while the proposal is undecided; old reports until the owner deletes them |
| `/data/scratch/` | one working directory per run | the run's life |
| `/data/capabilities-{role}.json`, `/data/provider-models.json` | the last capability probe per role; each provider's model list | caches; deleting one costs a re-probe |
| `/data/gateway_token` | a host instance's gateway bearer, mode 0600, minted when absent (compose injects it) | kept |
| `/data/gateway.json` | the `-config` a host instance writes for its gateway | overwritten at each start |
| `/data/api_token` | the legacy API bearer file the vault migration reads once and deletes | gone once the vault holds it |
| `/data/gateway-cache` | built gateway binaries per source revision; host instance only | a cache |

A host instance (`make serve`, no containers) keeps the same homes under one data root: derived names resolve
under `OPENASSIST_DATA_DIR` (default `./data`), the memory folder beside it, and the vault, audit, memwrite and
policy directories default to the same root's children.
