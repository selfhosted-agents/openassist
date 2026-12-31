# 5 · Memory

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

What the assistant still knows tomorrow: a folder of markdown notes you can read, an index over them, and
the rules for who may read and write each part. Terms: [glossary](../glossary.md).

**Owns:** `core/memory/` (each module's docstring says its job; `core/memory/README.md` holds the editor's rules).
**Does not own:** what is retrieved into a turn (the loop asks; memory answers).
**Contracts:** none of its own; the namespace policy's shape is the workload spec, on [plugins](plugins.md)

---

## Where it is now

Markdown files are the source of truth; SQLite carries the index and is rebuildable from the files.

**A fact gets in three ways:** the owner says "remember" (`extract.py`); the chat model calls `memory_write`
(`adapters/looptools.py`), which refuses anything shaped like a secret at the waist; the nightly curation job
promotes what is durable from yesterday's day note and the people files (`curate.py`). A compaction pass writes
nothing to memory. A write is indexed in the same call, so the next session finds it at once; only the head of
`MEMORY.md` waits for the nightly pass. Unattended, the nightly run promotes an `[own]` claim straight into the
head or its area note (snapshot first, audited, revertible, actor `curation:unattended`); a `[tainted-derived]`,
`[outside]` or unlabeled claim waits in `PENDING-HEAD.md` with a card, and a replace or strike of a head line
stays staged. The weekly agreement line counts unattended promotions the owner later struck.

**A turn gets back a bounded block** (`retrieval.py`, through the door): the head of `MEMORY.md` (`head_bytes`),
then at most `lines_per_turn` ranked claim lines, each fenced by its file. An undo tombstones the write
(`revert.py`): a fresh conversation does not know the fact.

### The memory door

The loop reaches memory through one Protocol, `MemoryDoor` (`core/memory/door.py`; adapter `adapters/door.py`,
built by `core/memory/wiring.py`). Nothing else under the loop reads a note.

- **Push.** `digest(turn, posture)` returns `persona` (opens the system prompt), `head` (the pinned claims and
  the head: the same bytes every turn, so the prompt cache holds) and `hits` (claims matching this turn).
  `digest_bytes` cuts the hits only; persona and head are never cut.
- **Pull and write.** Six tools, whose names the sentinel's rules read: `memory_read`, `memory_search`,
  `memory_write`, `memory_edit_head`, `delete_note`, `move_note`. Each carries the posture from its own
  `/authorize` answer. `memory_search` returns claims and never `sources/`; `memory_read` can open `sources/`.
- **Posture** (what the session has read) missing or malformed reads as tainted.

The wall: no module under `core/agent` imports `core.memory.factory`, `core.memory.adapters` or
`core.memory.ports`, or opens a path under the memory root (`tests/architecture/test_memory_door.py`, the
import-linter contracts in `pyproject.toml`). `MemoryService` (`ports.py`) serves the owner's surfaces.

### Namespace policy

What a turn may read and write, by namespace, is data: `config/workloads/memory.json`, a WorkloadSpec of type
`memory-namespace-policy` (`contracts/workload-spec.schema.json`). `core/memory/app/policy.py` is its only
reader (`tests/architecture/test_memory_policy.py`).

| namespace | path | read | write |
|---|---|---|---|
| head | `MEMORY.md` | always | owner |
| people | `memory/people/` | always | held |
| areas | `memory/areas/` | always | held |
| days | `memory/` | always | always |
| persona | `PERSONA.md` | always | owner |
| sources | `sources/` | always | none (its sync writes it) |

The longest listed path that holds a note names its namespace. A path no row names is readable and not
writable; an unreadable policy file makes the door refuse what it cannot judge.

- **Read:** `always`, `clean` (only while the session has read no internet content; no shipped row uses it) or
  `none`. Every session reads all of memory: the walls are on what is written and what leaves (the gateway's
  private-data check, `3-gateway.md`), because the risk is memory leaving, not memory being read.
- **Write:** `always` (a tainted turn's line is labelled `tainted-derived`), `held` (every loop write waits in
  Held), `owner` (the owner's surfaces, the curator, or a loop call the owner approved on its card in a session
  with no internet taint; a tainted session's call is refused before any card), `none`.
- `memory_edit_head`, `delete_note` and `move_note` are irreversible in the spec, so each is a card in every
  namespace. A `memory_write` after a page read is not a card: the write modes answer it.
- A child spec may only narrow: read along `always, clean, none`, write along `always, held, owner, none`.
- The curator never promotes a `tainted-derived` claim to the head unattended.

### Access log

Every digest, read, search, write and hold through the door leaves one row: tool, namespace, path, line, a hash
of the text (never the text), bytes and posture (`adapters/access.py`). Console calls go to `memory_access` in
`openassist.db`; agent calls to `memory_reads` in `agent.db`, which the console reads and never writes. Rows
are kept `RETENTION_DAYS` (90; the sweep is `core/jobs/builtin.py`). The owner reads them at
`GET /api/v1/memory/access` (`core/memory/ownerlog.py`). A row that cannot be written is logged and the call
goes on: the log reports, it does not gate.

### Curation in-process

Curation, extraction and consolidation run in the console's process (`core/jobs/builtin.py`) on the
background role's model, through `ClientAsker` (`adapters/asker.py`): one `metered_chat` call, the answer
checked against a closed schema (`proposal.check`) before any id in it is used.

**The head is the model's to edit, behind a card.** `memory_edit_head` replaces or removes one live line of
`MEMORY.md`, or one prose line of `PERSONA.md` (`file`): the owner's words on how the assistant talks, capped at
1,500 bytes and read fresh into every turn after the identity sentence (`core/agent/context/persona.py`). The
gateway holds it as irreversible; the card shows the line before and after, and a decided card applies the edit
through the ordinary write path as `owner:approved`. Head and persona are the owner's namespaces, so a session
that read the internet, or carries no posture, is refused the approved edit too.

**A full `MEMORY.md` is consolidated, not trimmed.** When a promotion would pass `memory_md_bytes`, the curator
holds the claim (`held-for-space`), asks the utility model once to merge or supersede older lines
(`consolidated`), and if still full stops with `MEMORY.md is full — consolidate by hand`. Nothing is cut from
the top.

**Ranking knows a note's question and its age.** `claims_fts` indexes a note's `question:` line, title and
`aliases:` beside each claim (`keys`); a key counts once per note against the relevance floor. Ties go newest
`as_of` first; claims of a `fast` note unconfirmed past `fast_days` rank lower and read "last confirmed <date>".
Nothing is hidden: search still finds a stale line. A note past its `review` date, or a stale `fast` one,
becomes one `review-due` proposal in `PENDING-HEAD.md`; moving `as_of` confirms it and a strike retires it.

**A claim carries keys written at save time.** After nightly curation the jobs model (the background role's,
whatever the owner set) proposes up to three other phrasings of each new `[own]` claim (`app/keys.py`), never
for a sealed area's; a key that adds a name, a number or more than two new content words is refused. Keys go
to the note's sidecar `.keys/<note>.json` (`adapters/keyfile.py`) and a keys index of their own
(`claim_keys_fts`), searched only when no claim carries a third of the question's words and ranked after every
text hit. A sidecar is refused to every turn tool and pruned with its note. The bench fixture's sidecars were
written once (`tools/bench/fixture_keys.py`), so `make check` asks no model.

**Past chats come back as conversations; the push only points.** `memory_search` with `scope="conversations"`
groups hits by conversation with two messages either side of the best one; `memory_read("conversation:<id8>#<message>")`
pages on, refused for a sealed space's chat. A turn matching the owner's words in an earlier chat is pushed one
line, `Past chats mention this: <day> (<n> messages)`, carrying none of those words.

**The owner's corrections become proposals, never writes.** The nightly pass (`app/prefs.py`) turns only the
owner's receipted words, quoted exactly, from a conversation that read nothing from outside, into a `preference`
proposal (a chat that read outside text is never shown to the background model), at most
`agent.preference_weekly_cap` a week. Accepting one on Today adds the line under `## How to work with me` in
`PERSONA.md`, one revertible write; a note past `agent.persona_bytes` is refused, never trimmed.

**A claim has an id; the page lists claims, not files.** `claim_id` is `sha256(path NUL text NUL nth)[:16]`
(`domain/claimid.py`), written to `claims` with `kind`, `area`, `pinned` and `state` by every index pass, so a
move or edit re-ids it; head pins are numbered apart. `ListClaims` (`app/list_claims.py`) pages live claims by
view (`pinned`, `head`, `area:<slug>`, `person:<name>`, `recent`, `held`) on a `(day, path, line)` cursor at
`GET /api/v1/memory/claims`; `/memory/areas` and `/memory/people` list names with counts, and a `fast` area's
row carries its `banner`.

**Each owner act on a claim is one revertible trace** (`app/claim_actions.py`):

- `POST /api/v1/memory/claims` `{text, target: {head: true} | {area} | {person}}` writes a claim sourced
  `[own] you, memory page, <day>` (the head's last under `## Pinned`; not held); a text past `claim_chars` or
  shaped like a secret is `400`.
- `PATCH /api/v1/memory/claims/{id}` `{text, expect_sha256}` strikes the line and writes the new wording under
  it, keeping its source. `.../pin` copies it under `## Pinned` (`400 no_room` without room, as for a longer
  edit); `.../unpin` strikes that copy (`409 not_pinned`); `.../forget` strikes the line; `.../move` `{area}` or
  `{person}` appends it there and strikes it where it stood (a new area only for a slug on `memory.areas`).
- Each answers `{claim, trace_id}` (null `trace_id` when nothing was written); `404 gone` for no live claim,
  `409 changed` for a moved note, `500 index_behind` when the index does not hold the note as on disk.
  `POST /memory/changes/{trace_id}/revert` undoes the act. A strike is the delete: the line stays in its note,
  in no view, and the write stays in `/memory-writes`.

### Recall: keyword and meaning

**What ships on.** Keyword search (SQLite FTS5, `domain/fts.py`, `adapters/index.py`) always runs. Meaning
search is on by default (`models.embedder_on`, model `nomic-embed-text`: `core/inference/embeddings.py`,
`chosen()`, `DEFAULT_EMBED_MODEL`), ranked by `sqlite-vec` (pinned in `pyproject.toml`), and runs only when this
machine's Ollama (`ollama-local`) serves the model and the extension loads. Settings › Models holds the switch.

**A question is searched by words and meaning, and a weak match is no hit.** No chat model is asked before the
first token. Each claim has a vector in `claim_vectors` (`adapters/vectors.py`, `adapters/embedder.py`), made
by `core.jobs.embed` at write, at start and after curation, only by this machine's embedder through hostd's
`ollama-local` route: never a cloud model, never an `ollama-local` endpoint on another machine (core and hostd
each refuse; a vector is the owner's text in another form). The question's vector is waited for
`embed_wait_ms`. The lists merge by reciprocal rank fusion (`app/rank.py`, `RRF_K` 60), then:

- Claims in the area of the chat's space get a small bonus; an area is a lens, not a wall, unless sealed (to its
  own space, or to none), and a sealed area is shut in that space's day lines and conversation search too.
- Meaning hits count only when the best one is clearly relevant (`VEC_FLOOR`, `VEC_SPREAD`).
- At most 2 of the 8 lines may come from text of doubtful origin. `fast` claims wear with age.
- An embedder off, down or slow gives keyword alone, and Today says why. A change of model or width drops the
  old vectors once the new embedder answers (`vectors.keep_only`).
- The relevance floor (`index.search_claims`) keeps a claim only if it matches two query terms (one, for a
  one-term query) or a term in at most `floor_rare_pct` percent of live claims: "no hit" beats one common word.
- A pushed keyword claim the meaning arm did not also find must carry a third of the question's words or three
  (`rank.PUSH_SHARE`, `PUSH_WORDS`); the model's own `memory_search` is not held to it. A pushed claim with
  fewer than two of the question's words (`rank.loose`) is not handed over: one line names its note for
  `memory_read` (`app/hint.py`). A note whose title or path yields a private mark of class `i`, `d`, `e` or `n`,
  or any person note, is counted, not named.

**Time is read by rules; history is only what was replaced.** `domain/when.py` reads "last week", "in March",
"since 2025" as a window and "originally", "her old job" as a question about before a change; no model is
asked. A claim dated inside the window, or naming it, gets `rank.WINDOW_BONUS` (a lens: a wrong reading costs a
bonus, never a claim). A before-a-change question, and `memory_search` with `history`, may be answered by a
REPLACED claim (`domain/fate.py`), shown with its replacement as `(superseded <day> by: <text>)`; a claim the
owner forgot, moved or unpinned never comes back, nor one whose successor this chat may not read or is of
doubtful origin. The index keeps each strike's day and fate (`154_claim_fate.sql`); `memory_search` takes
`since` and `until`.

## Every cap is a setting

`core/memory/domain/caps.py` reads `memory.caps` from the same overlay. The defaults suit a local model; an
owner who points `models.utility` at something bigger turns them up without a release:

| key | default | what it bounds |
|---|---|---|
| `facts_per_day` | 12 | promotions per nightly pass, and facts extracted per day |
| `extract_chars` | 24000 | transcript the extractor reads |
| `head_bytes` | 2048 | the slice of `MEMORY.md` every turn gets |
| `lines_per_turn` | 8 | ranked fact lines per turn |
| `memory_md_bytes` | 32768 | live bytes before the curator consolidates |
| `digest_bytes` | 6144 | what a turn's hits are cut to once the persona and the head are counted; the persona and the head are never cut, so a digest over it has no hits |
| `keys_weight` | 2 | the bm25 weight of a note's `question`, title and `aliases` against its claim text |
| `embed_dim` | 768 | the width of the vectors kept for meaning search; 256 and 512 are cuts of what nomic gives, renormalised, and a model narrower than this keeps its own |
| `embed_wait_ms` | 300 | milliseconds a turn waits for its question's vector; past it the turn ranks by keyword alone |
| `floor_rare_pct` | 5 | the most claims, in percent of the live ones, a single query term may appear in and still carry a hit on its own |
| `registry_lines` | 8 | lines of `INDEX.md` (the generated registry of area notes and people) that ride first in the head, inside `head_bytes`; the entry of a sealed area is left out of what a chat outside that area is handed or reads (`registry.without`) |
| `registry_pct` | 50 | the most of `head_bytes`, in percent, the registry may take; `MEMORY.md` keeps the rest |
| `area_restate_pct` | 80 | the percent of the other's words each claim must say before an area note rewrites a line (numbers left out) |
| `fast_days` | 30 | days a `fast` note stands unconfirmed before its claims sink and curation asks |
| `claim_chars` | 600 | the longest claim or person name a curation plan may carry |
| `id_chars` | 12 | the longest id a curation plan may carry |
| `quote_chars` | 2000 | the longest quote a curation plan may carry |
| `ask_tokens` | 1200 | the token limit of a curation ask |
| `ask_secs` | 180 | seconds a curation ask is waited on |
| `ask_claims` | 2 | the claims of a day one curation ask lists |
| `flush_idle_minutes` | 10 | minutes a conversation is quiet (or archived) before its facts are extracted now instead of at 03:00 |
| `flush_batch` | 2 | the conversations one scheduler pass flushes |
| `flush_lookback_hours` | 24 | a conversation whose newest unread message is older is left to the nightly pass |
| `flush_retry_minutes` | 60 | minutes a conversation whose pass did not complete waits before the next |
| `import_files` | 500 | notes `memory import` accepts in one folder (and, doubled, the entries of a tar stream) |
| `import_file_bytes` | 262144 | the largest note `memory import` accepts |
| `import_tar_bytes` | 16777216 | bytes of a tar stream `memory import -` unpacks before it refuses |
| `import_conflicts_listed` | 50 | conflicts the import report lists; the rest are only counted, each is marked in its note |
| `import_held` | 50 | lines one import may hold; past it the folder is refused and needs a look |

An unknown key is dropped silently; a value that is not an int, or is at or below zero, is dropped with one
logged line. Seconds keys take whole seconds, 1 or more. These have no reader; an overlay that names them still
loads (`tests/memory/test_memory_caps.py` holds every default here to the shipped one):

| key | default |
|---|---|
| `limit_ceiling` | 100 |
| `default_limit` | 10 |
| `provider_sync_chars` | 450 |
| `provider_prefetch_secs` | 8 |
| `provider_mirror_secs` | 5 |
| `provider_drain_secs` | 5 |
| `provider_init_secs` | 8 |
| `provider_compress_secs` | 5 |
| `provider_tool_secs` | 30 |
| `provider_spill_chars` | 10000 |
| `provider_spill_keep` | 500 |

## The decisions that bind this

**Files for the model, an index for the machine.** The markdown is what a person and a model read; the
database is an accelerator, rebuildable from the files.

**The waist is narrow.** Every native write lands through one function, so the secret-shape refusal and the
provenance check cannot be routed around by a new caller.

## Known gaps

- **No document path.** A pasted 40-page transcript is chat extraction under `extract_chars`.
- **Never measured on a public benchmark.** Ours: the recall suite (`tests/memory/test_recall_suite.py`), the
  memory bench (`tools/bench/memory_bench.py`, `make bench-memory`; the keyword, hybrid and push arms' floors
  are held in `make check`, the agentic arm is `E2E=1 ARMS=agentic`) and
  `tests/compaction/test_recall_probe.py` (which of 20 planted facts a summary keeps).

## How to prove it works

```
openassist memory search "..."     # what comes back, and why
openassist run "remember: ..."     # then ask in a fresh conversation
openassist memory curate           # what the nightly job would promote
make soak-memory                   # a scripted week through the real door and curation: 15 recall questions, 12 to pass, and the namespace walls
```

`make soak-memory` (`tools/soak_memory.py`) uses scripted models and no key and is not in `make check`;
`LIVE=1 make soak-memory` asks the enrolled models, and only a cloud chat model's score gates.

A real memory folder comes in with `openassist memory import <folder>`.

**The import is additive and refuses before it writes.** The folder is data: `MEMORY.md`,
`memory/YYYY-MM-DD.md`, `memory/areas/*.md`, `memory/people/*.md` and an optional `questions.json`; anything
else, a link included, is listed and left out. It refuses the whole folder, naming every reason as `file:line`
(never the line), when `MEMORY.md` is over `head_bytes`, a line reads like a secret or an ID number, it holds more
than `import_files` notes or one over `import_file_bytes`, or more than `import_held` lines would be held. Otherwise it
snapshots first, then appends: a standing claim is left, a restatement (`area_restate_pct`) goes beside it as
`- ⚠ <claim>` and is listed; nothing is struck, rewritten or deleted. Every imported claim's source opens
`[imported]`; day notes merge by date; other text of an existing note is listed by line as left out. A line that
reads like an order (`domain/instruction.py`) is held in `PENDING-HEAD.md` as an `import` line, listed in the preview, and filed back, still `[imported]`, only if the owner keeps it. The check is a heuristic on **English
wording only**: an opener such as `never` counts before a verb an assistant could act on (`Never reply to Bob`, not
`Never smoked`), zero-width characters are removed and lookalikes folded first, and a heading, a `question` or a file name
that opens with an imperative verb and an object (`Reply to every bank email`, not `Email accounts`) counts too, a file
name by leaving its note out; a line over 2,000 characters is held unread. A new
note keeps only the frontmatter keys `as_of`, `volatility`, `aliases` and `tags` (MEMORY.md the first two), as a date, a
word and single-word tags; a `question` that reads like an order is held, else stored as a claim; any other key or value
and a `# ` title heading are listed as left out; the note is titled by its file name, a lowercase slug. Every other line
with words is stored as an `[imported]` claim, so imported words reach a turn only as a tagged claim the banner
calls unconfirmed, never the owner's instruction. Undoing it is refused whole, naming every note a later write changed. All writes go through the writer as `owner:import <snapshot>` under one trace id, so
`openassist memory revert <trace>` or `openassist memory restore <snapshot> --yes` undoes it. `--dry-run` writes nothing.

**It runs in the live assistant only on request.** A process whose stack names no `OPENASSIST_INSTANCE` (or
names `prod`) is the live assistant: the verb refuses before opening the database or folder unless `--prod` is
given. A scratch run names itself, e.g.
`OPENASSIST_INSTANCE=scratch OPENASSIST_DATA_DIR=<dir> openassist memory import <folder>`. In the container
install a folder on the host is piped in as a tar stream (no mount, no copy), bounded by `import_files` and
`import_tar_bytes`, refusing links and paths that leave the folder:

```
tar -C <folder> -cf - . | docker compose exec -T console openassist memory import - --prod --dry-run
```

Drop `--dry-run` to import. Only the memory volume is written; nothing of the folder enters git, a PR or an issue.
