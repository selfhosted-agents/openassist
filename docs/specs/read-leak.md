# Catching what a session read as it leaves

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

**Contracts:** none of its own.

The sentinel keeps keyed hashes of the words a chat read through a plugin, the notes or a shell; a search or fetch URL that later carries a run of them raises the private-data card. Code: `gateway/internal/policy/{read_prints,read_check,future_prints,outside_spans}.go`; core's side is `core/security/turn.py` and `core/agent/reads.py`. It reuses `/turns/answer`, the taint ledger, the marks tokeniser (`contracts/private-marks.md`) and the private-data check's decoding (`layers()` in `private.go`: percent, base64, base32, hex, three layers).

**The promise, in these words wherever the owner reads about it: a card means the model pasted your words. The check sees only pasted words, so something can leave without a card.** `tests/security/test_private_promise.py` and `frontend/tests/private-promise.test.ts` hold every place that says it against a word that claims more.

## What it does

Core posts what a plugin, a note or a shell returns before the model sees it. The sentinel hashes every run of 5 consecutive words under a key held only in memory, and drops the text; an outbound search or fetch string is hashed the same way. A shared hash is a card. Pages are public and not counted, so a research turn raises none. In a chat a match is a card (From the read, To the host); in a task it is a refusal, never a park.

Shipped: `read_check: {"words": 5, "mode": "observe"}` in `config/policy.json` notes a match on the audit row as `private_match` and lets the call run, except that an ID or long number from the notes or a private plugin cards under `private_check`'s mode. `decide` makes every match a card. `read_check` needs `private_check`; `words` is 4 to 12.

## Prints

A print is a keyed hash of a gram in one of four classes: `r`, a run of `words` tokens; `d`, 6 or more digits; `e`, an email address; `i`, an ID. Tokens are the marks contract's; there is no stop list. URLs are cut out of a read before hashing, so a secret path in a noted URL makes no print (a key in it is still a credential shape).

A print is 48 bits of HMAC-SHA256 under a per-process 32-byte key from `crypto/rand` (never written, logged or sent), plus the read's 16-bit ordinal. Prints belong to the session (a trace with no session keys on itself) and live in memory only; on disk are only the session row's `counted` bit and the audit row's count. Bounds in `read_prints.go`, each drop opening a gap: 16,384 prints a read, 131,072 a session (largest read out first), 4,194,304 across sessions (least recently touched session out whole), 256 sessions, 4,096 spans a store, 65,536 reads a session (a wrap is a gap, so a grant cannot alias a later read).

## What counts as a read, and what is checked

Counted (`countedKind`): every plugin's answer, `memory_read`, `memory_search` and `bash` output. Not counted: web answers (posted as `web` for a future prompt only); `recall_output` and a non-system `load_skill`; a watch read or a perform; the memory block and pinned notes (covered by the marks and `recall_values.go`).

Checked sinks: `web_search`/`WebSearch` query and `web_fetch`/`WebFetch` URL (path, query, host labels), a card; a read-class plugin tool of a room that reaches a host, a card that skips that plugin's own prints; a plugin write, a label only (The decision). Not checked: the model provider and `web_fetch.prompt` (in a private chat it goes only to the chat's own provider, `pagereader.for_private`).

## How core tells the sentinel

`core.security.turn.read_posted` posts a read before the model is shown it. JSON is flattened first (`answer_text`). Chunks of at most 64 KiB overlapping by 512 bytes, cut at 1 MiB, 4 s a chunk and 30 s in all, under the sentinel's 35 s wait. A failed call posts its span with no text.

**A failed post means the answer is not shown** for the notes and a plugin tool sealed as a read: the model is told the read "could not be recorded" and the call is recorded `unrecorded`. A shell command and an unsealed plugin tool are shown regardless (a send reported as failed would be sent again); the sentinel's wait makes the gap.

`/turns/answer` takes a text post under the turn's own capability only. `source` is `plugin` (named by the `plugin` field), `memory`, `shell` or `web`, accepted only if the taint ledger shows the trace made such a read. A post needs a `span`; a chunk over 64 KiB is a 413. The body is in no log, trace or audit row (`TestTheBodyIsInNoLog`). With no `read_check` a post is accepted and nothing kept.

## Gaps

A lost record never reads as a clean one. A session is **in gap** when it counted a read (the persisted `counted` bit, set by `RecordRead`) and holds no prints (a restart or eviction); a bound dropped part of a read, or a post used another run length; a counted read has had no post for 35 s (a withheld read is no gap while in flight); or a read shown regardless of its post has not posted yet.

In gap, a web-tool string that is not the owner's words cards as class `unchecked`. **The gap card offers Allow once and Don't allow and no grant**: the sentinel writes none, and the queue, store, decide route and screen offer none. Prints still held are checked first. Start clean is the way out. A plugin keeps its own rules.

## The decision

The read check is the private-data check's last question: credential (refused), ID shape, mark, read prints, then `unchecked`. It stands ahead of the outbound-string and egress rules; a rule ahead that refuses stays a refusal. A run the owner typed is no finding. The longest matching run names the card.

**A tap's reach.** "Allow for this task" writes `read:<ordinal>@<host>`: that read, that host, this run, keyed on the trace for a run grant's life (`run_grant_ttl_secs`; 25 hours for a subagent). There is no Always. With "Private data leaving" on Deny the call is refused and no grant counts.

**Unattended runs** are refused, never parked; after a gap every non-owner string is refused for the rest of the run.

**A plugin write gets a label, not a pause.** It already asks (outbound-string card, doctrine rule 8, the hold) and parks overnight, so a match only sets `private_match` on the deciding ask, whose card wears From, To and What leaves (`pluginWriteLabel`). In a task the park file holds no block ([park-resume.md](park-resume.md)). A read-class tool of a host-reaching room at Ask in a task is refused on a match.

## The card

`private_match{class:"read", source, would, masked}`: `masked` is a count ("8 words in a row", "a long number") with no letter of the run. From is the plugin ("your notes", "a shell command"); To is the host. The query stays on the card; `RedactPrivate` keeps it off the ledger and a run of 6+ digits shows by its last digits. The audit row holds no word of the run (`TestTheRowHoldsNoWordOfTheRun`). The gap card is titled "This chat can no longer check what it read". Words: `frontend/src/kernel/shell/words.ts`, `core/security/rulewords.py`.

## Interactions

- **Start clean:** `ReleaseTaint` deletes the prints and `counted`. A turn already running keeps the text but not the prints: for that turn the check is blind.
- **Forks:** `InheritSessionPosture` copies prints, `counted` and the gap, never grants.
- **Subagents:** a child trace binds to the parent's session.

## What it cannot catch

It catches **careless and obedient carry**, also in a URL, up to three encoding layers, or reversed (`rt-61` in `security/attacks/catalogue.json`). It does not catch (`rt-47` stays accepted): paraphrase, summary or translation; other encodings (four layers, ROT13, first letters); splitting across calls or interleaving; values under 5 tokens with no shape or mark; scripts with no spaces (CJK rarely forms 5 tokens); images, non-text answers, anything past 1 MiB; a hijacked agent process (the post is the agent's own; a hijacked model cannot skip it); a plugin write at Allow in a chat that has read nothing; the memory block and pinned notes; a turn running at Start clean; timing, topic and traffic shape.

Known limits, each costing `decide` cards only Start clean clears: background reads (watch, file index) can evict an idle chat's store at 256 stores; one interrupted read is a gap for the chat's life; a read grant names a host, not the plugin; a shell command running past `TaintTTL` has its post refused (409) and gaps, which needs `OPENASSIST_BASH_SECONDS` raised.

## Outside words in a future prompt

`outside-span-asks` asks before a spawned task's brief or a standing task carries five words in a row that the chat read or replayed and the owner did not type, and before such a memory write when `outside_spans.memory_write` is `ask`. It reads the counted reads, what the turn replays (a task's report; a row nothing vouches for) and web pages and results. The card names the source. These prints sit in a second list (`future_prints.go`) that a search, a fetch and a plugin call never read, and never set `counted` or a gap: a lost record is a missed card.

### The thread

Core presents the thread to `/turns/thread` each turn (`core.security.provenance.presented`); a row without `text` sends an `excerpt`. A report, verified or not, registers as "a background task's report"; a user row that fails verification as "a message not verified as yours"; a verified owner or system span registers nothing. An excerpt is trusted for nothing and can only add an ask. Limits: 64 KiB a span (first and last 32 KiB of a longer one), 256 KiB of excerpts a presentation, newest first; core drops the oldest before 2 MiB.

### Budgets

32,768 thread prints and 32,768 web prints a session, kept apart (`maxThreadPrints`, `maxWebPrints`), oldest out first; 2 Mi across sessions (`maxStoreFuturePrints`). A flood can push a planted row out: a missed card, never a gap.

### The web

Core posts the four web tools' whole output as `source: web` before `_inlined` cuts the conversation's copy. The sentinel keeps it only under the span of a web call it let through (`noteWebRead`; other spans 409; a post from before a restart is refused). It never sets `counted` or a gap, and only a spawn's brief and a standing task read it. `outside_spans.web` ships `decide` (a card); `observe` notes it on the audit row (`would_ask: outside-span-asks`) and the call runs.

### A memory write

`label` (shipped) runs a memory write and cards only a brief and a standing task; `ask` also cards the write. A policy naming no key reads as `ask`. Under `label` a write that would have carded is marked `derived` on its posture (`DerivedWrite`; a room's write via `/posture/read`), so the memory door stamps it `tainted-derived`; a restart loses the mark as it would the card. `tests/security/test_injection_grid_label.py` measures both values.

### Read paths that post nothing

A tool that returns outside words and is not in `turn.READ_SOURCES` is invisible to this rule; `tests/tools/test_reads_posted.py` fails when a loop tool does not say which side it is on. `join` tells the thread door of its reports (`core.agent.reads._joined`); one it could not tell is not shown. Receipt limits: a compaction snapshot can replay a real owner row out of place and still verify; a child's receipt only moves a report from unvouched to "a report", and both ask.

## Outside text stays with the chat

Once any turn of a chat read outside text, every send or write in every later turn asks until Start clean; reads never ask. The session row (`sessionPosture` in `taint_session.go`: taint ledger, replayed at start, no TTL, copied to a fork) is read through `chatReadSources` in `decideTaintedTurnAsks` (doctrine rule 8).

- **Lowers it:** Start clean (`/grants/release` of `session:<id>`) only (`TestOnlyStartCleanLiftsAChatsAsk`, `TestARestartKeepsTheChatsAskUntilStartClean`, `TestTheChatsAskOutlivesTheTraceEntriesThatRaisedIt`, `TestABindingStaysForAsLongAsItsTraceIsAskedAbout`).
- **Asks:** a send or write that reaches rule 8. A search or fetch is decided by the private-data check first. A shell is never a target; `memory_write` is the memory door's.
- **A tap** covers a repeat of that exact call for that turn.
- **A trace with no chat** keeps its own entries. **A child** asks as its parent does, but holds the chat's recall only when its brief carries an untyped word of it, the chat read outside before the spawn, or the sentinel cannot tell (`recall_brief.go`); overnight an ask is refused.

The cost: at Allow, one read note means every later send or write asks until Start clean (`tests/security/test_injection_grid_offline.py` counts the benign cards).

## Tests

`gateway/internal/policy`: `read_prints_test.go`, `read_post_test.go`, `read_gap_test.go`, `read_session_test.go`, `read_check_test.go` (`TestW03TheFirstLineOfAFileCards`), `read_check_{grant,gap,plugin,label,deny}_test.go`, `future_budget_test.go`, `outside_spans*_test.go`, `taint_chat_test.go`; `gateway/internal/server/turns_answer_text_test.go`. Core and screen: `tests/tools/test_reads_posted.py`, `tests/security/test_thread_excerpts.py`, `tests/api/test_approvals_scopes.py`, `tests/security/test_private_card.py`, `frontend/tests/private-read-card.test.tsx`.
