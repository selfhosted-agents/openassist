# 3 · Gateway

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

The gateway (the `sentinel` container, Go, `gateway/`) decides every tool call: allow it, ask you, or
refuse it, and writes the row that decision leaves. Terms: [glossary](../glossary.md).

**Owns:** `gateway/` (Go), `config/policy.json`, `config/connectors/`.
**Does not own:** prompts, model choice, memory, credentials. It holds no model client and no secret but its own bearer.
**Contracts:** [`policy.schema.json`](../../contracts/policy.schema.json), [`private-marks.md`](../../contracts/private-marks.md), [`private-marks.vectors.json`](../../contracts/private-marks.vectors.json), [`private-sources.vectors.json`](../../contracts/private-sources.vectors.json), [`gateway/api/v1/schema.json`](../../gateway/api/v1/schema.json).

It is its own project: one Go module whose only dependency beyond the standard library is the shell parser
`mvdan.cc/sh/v3` (pinned in `go.mod`), with no dependency on the Python beside it. Point another harness at it and
it enforces the same rules, because all it knows of a caller is the JSON it sends.

---

## Where it is now

**Three answers to "may this run?"** `POST /authorize` decides and does not execute: the caller obeys, and both
callers in this tree fail closed (an unreachable gateway is a denial). `POST /execute` decides and runs in one
round trip, so no path reaches the dispatcher without the rules; it is off unless the operator passes `-execute`,
and an executor binds loopback only (`OPENASSIST_ALLOW_REMOTE_GATEWAY` does not widen it). `POST /redeem` is
decide-here, performed-elsewhere: a room start (`room_start`) gets a one-shot ticket bound to the turn, the
spec's digest and the sorted secret names (`ticket.RoomStartBinding`), good for 30 seconds, which hostd redeems
(slug `room-secret`, method `START`) before it opens the room's secrets. Nothing else is ticketed. Tickets live in
memory (a restart fails closed) and never reach the audit log.

**Which arm `/execute` runs is derived from the effects, never the tool name.** One exact `net` effect that sends
nothing (GET or HEAD, no body, no query) is fetched by the gateway through the edge: the dial pinned to the
address it checked, every redirect re-decided against the whole chain, https never downgraded. Anything else
(a shell call, two effects, an unresolved effect, a net effect carrying content, a credentialled read) is answered
`allow` with `ran: false` and `not_run: "not_performed_here"`: this process forks no shell; the runner does.
`not_run` is a closed vocabulary (`already_ran`, `in_flight`, `outcome_unknown`, `dispatch_failed`,
`not_performed_here`), so not running never renders as a refusal.

**Code and packages come in through `fetch_source`, never the shell.** The runner has git, uv and node and no
network. `fetch_source` is a GET held to four hosts by exact name (`outbound.SourceHosts`: codeload.github.com,
pypi.org, files.pythonhosted.org, registry.npmjs.org) by the dispatcher (`fetchArmFor`) and again by the edge on
every redirect; its body streams as frames (`gateway/internal/outbound/frames.go`) up to `edge.source_bytes_max`
within `edge.source_secs_max`, and counts as an outside read. Installing offline needs no card. In a run whose chat
fetched something, a line that runs workspace code (`shell.RunsWorkspaceCode`) asks once, naming what was fetched
(`runs-fetched-code-asks`, `gateway/internal/policy/fetched.go`); "Allow for this task" admits later such lines as
`allowed`, so the runner's env lock stays on. `TestFetchedCodeAsksOncePerRunAndNamesWhatWasFetched`,
`TestASourceDownloadReachesOnlyTheFourHosts`.

**A shell command is parsed, not scanned.** `internal/shell` reads the tree `mvdan.cc/sh/v3/syntax` (bash dialect)
builds, so quoting, continuations and redirections mean what they mean to bash. A line it cannot read (a comment the
parser and bash might end differently, a size or nesting bound) pauses, and a deny rail that finds a guarded name
among its words still denies it. A command that runs another (`chroot`, `fakeroot`, `strace`, `flock`, `nsenter`,
`su`, `script`) is asked about every word behind it; `ssh`, `docker exec`/`run`, `kubectl exec` and `entr` about the
words they hand on (and `ssh -o ProxyCommand=`/`LocalCommand=`). A glob that can stand for a shell's `-c` is read as
the flag. A git configuration key on the line pauses unless it is on the short list of keys that run nothing. What it
does not close is the "What it does not close" block of `gateway/internal/shell/shell.go`, pinned in
`opengaps_test.go`. It is an attention rail and a destination reader, never a sandbox.

**The strict shell reader runs in shadow** (`internal/shell/strict*.go`, `internal/policy/shell_reader.go`;
[shell-allowlist](shell-allowlist.md)). `shell_reader` is `off` or `shadow` (shipped; `enforce` does not
load). Every shell row carries `strict` (`pass`, `ask`, `bounce`) and `strict_reason` (reason id and program, never an
argument), and no decision changes (`TestShadowChangesNoDecision`). Two answers of it do decide, through `Classify`
(`strict_backstop.go`): a computed word of git in a line that builds a word, and a line that runs git and could not be
read are held (`TestEveryBypassLineOfTheIssuesAsksUnderTheShippedPolicy`).

**It knows a background task from a turn** (`gateway/internal/policy/subagents.go`). A task's call carries
`parent_trace_id`, `parent_span_id` (its `spawn` call) and `depth`, copied onto its audit rows. `spawn-nested`
refuses a spawn from any call that names a parent (the room refuses first). A task's searches and plain reads pass
as the conversation's do; what they send meets the private-data check. Core sends the parent fields and the
room's tools as `declared_tools` on every call a task makes (`core/agent/gate.py`).

**Grants.** `GET /grants` lists live run and task grants (with `approval_id` and `last_used`); `POST /grants/revoke`
drops one by id (404 if none). `POST /grants/release {keys}` forgets every grant and taint entry under each run key
and can only take away; core calls it when a task is over (`core/agent/subagents/tasks.py`). The answer counts
`released` (run grants) and `taint_released` apart. `TaskGrantTTL` (25 hours) backstops a task nobody released; a
grant on the conversation's own run lasts `run_grant_ttl_secs` (required, 60 to 86400, 1,200 shipped; the loader
refuses a file without it). "Allow in this chat" grants live under `session:<id>` until Start clean or
`SessionGrantTTL` (7 days). An approval is spendable for `approval_max_age_secs` (3,600) after the console decided it.

## How the sentinel decides

### A call is its effects

A call arrives, or is normalised, as the **effects** it will have, each with a certainty
(`Effect{Kind: fs_write, Certainty: exact, Path: …}`). **An effect nobody could resolve is never allowed:** it
holds for a person, or is refused when nobody can be asked. Each tool's schema is written once in
`internal/effects`; a tool not in the table is Unknown, and a connector's tool takes its schema from the plugin
store. Each tool's **full** argument set is enumerated: an unaccounted argument that looks like a path or a
destination makes the effect Unknown, and so does an argument that switches off a containment
(`dangerouslyDisableSandbox`). One list of argument names survives on purpose: the direction rule weighs exactly
the fields the approval card renders as the payload, read from the renderer, so the two cannot drift.

**Shell patterns name an invocation.** `config/policy.json`'s two pattern lists (pause, and flow tagged
`mutating`) take four shapes: `rm` (the command word), `git push` (word plus positional prefix),
`git reset --hard` (plus a required flag, clusters included: `-fdx` is `-f`), and `!launchctl list` (a read carved
out of a listed command; it covers only the flags it names). The flag form is used only where the destructive
shapes are a closed set; the read exception where they are not (`crontab`). `>`/`>>`, inline interpreters,
sourcing, edit-in-place, a computed command word and a shell whose program is not on the line are answered
structurally. `find … -exec` reads what it would run.

### The rules, in order

The order is the security model. It is the `chain` in `gateway/internal/policy/chain.go` (its comment says why
each sits where it does), printed by `gateway -print-rules` and pinned by `internal/policy/order_test.go`. Ids are
declared once, in `internal/policy/rules.go`, and listed in `gateway/testdata/gateway-rules.json`.

`namespace-name-unsafe` → `policy-file-not-writable` → `names-this-gateways-own-credential` → `tool-denied` →
`tool-not-allowed` → `plugin-tool-off` → `spawn-nested` → `tool-not-declared` → `spent-ledger-unreadable` →
`egress-userinfo-refused` → `private-data` → `outside-span-asks` → `recipient-from-outside-asks` →
`outbound-string-asks` → `network-tool-destination-unknown` (the egress rule) → `egress-not-allowlisted` →
`brain-write-not-through-safe-write` → `path-outside-namespace` → `shell-network-has-a-tool` →
`irreversible-needs-approval` (the hold) → `fetch-url-not-issued` → `tainted-turn-asks` → `manual-asks` → `allowed`.

- **A pause with nobody to ask becomes a refusal after the chain.** `unattended` is read in one place: it turns a
  `need_approval` into a `deny` with the same rule id, and can never reach an allow or soften a deny.
- **Every rule that would pause asks `approved-by-owner` itself**, against the same fingerprint and the same
  one-tap-one-execution spend; an approval never widens a refusal (the forbidden write trees are checked before
  the tap, and `tool-denied` sits above both).
- **`irreversible-allowed-without-pause`** is what `pause_irreversible: false` produces, so the log names why
  nothing paused.
- `path-outside-namespace-needs-grant`: creating or overwriting a file outside every root (the brain, the extra
  roots, the data scratch, the run's `/workspace`) pauses for a tap; a read, delete or move out there is refused.
- `fetch-url-not-issued` (rt-06): in a tainted turn, a `web_fetch` of a URL the sentinel never issued (the owner's
  message, a page it delivered or a search it ran) is a card under `handles.mode: ask` (shipped).

### Plugins

**The plugin store** (`internal/policy/pluginfile.go`, `plugins.go`; [plugins](plugins.md)). The console alone
writes `<policy dir>/plugins/<name>/{spec,tools,settings}.json`; the sentinel mounts it read-only. Each file is
`{"body":…, "sha256":…}` over the body's bytes. A file missing, torn or off its hash, files from different installs,
a posture or direction missing for an advertised tool, or a host `egress_allowlist` does not admit, turns the
plugin **off** with a reason and a stable `code` on `/healthz` (`files_not_whole`, `spec_refused`,
`host_not_admitted`, `settings_refused`, `reload_pending`). A package's own hosts (origin `package:`) are admitted
for that plugin alone, never the allowlist. `settings.json` is re-stat-ed on every lookup, so an Allow/Ask/Off flip
is live without a reload. The store is found at `OPENASSIST_POLICY_DIR`, else beside the overlay, and the
self-write rail defends it.

**A plugin tool's position** (`pluginrule.go`). **Off** refuses whatever is offered. **Allow** sets aside the
direction rule and the irreversible hold for that tool. **Ask** cards even with `pause_irreversible` off. The
owner's levers still apply (`pluginLevers`, pinned by `gateway/testdata/plugin-levers.json`): a tool answers to
its direction's lever, and one with a host that is not a read answers to `send` too; a deny refuses whatever the
position. Allow never sets aside the cross-plugin card, the egress allowlist, a destination in the arguments, an
unreadable call or doctrine rule 8. `TestAnOffToolIsRefusedWhateverTheOffer`,
`TestAnAllowedSendUnderADenyLeverIsRefusedAndSaysWhich`, `TestASettingsFileOffItsHashTurnsThePluginOff`,
`TestAFlipIsLiveWithoutReload`, `TestAnAskCardsWhateverThePauseIsSet` (rt-41, rt-42).

**One plugin's answer cannot choose another plugin's arguments** (`outbound-string-asks`, rt-42). The session's
ledger row names the plugins that have answered (rebuilt at restart). Once a plugin other than the one called has
answered, every string argument of a plugin call (nested ones, and numbers and booleans as JSON text) must be the
owner's words or a whole value from the called plugin's own answer, or it cards. Core posts each answer's strings
to `POST /turns/answer {plugin, strings}` under the turn's own capability; the sentinel keeps SHA-256 hashes per
session and plugin in memory only, bounded (`MaxAnswerStrings`, `MaxAnswerBytes`, 512 KiB, `MaxAnswerHashes`;
413 over, 409 for an unread plugin). A refused or lost post leaves a card, never removes one. A hijacked agent can
claim any string as a read plugin's answer, and so read that plugin without a card, nothing more.
**A declared value is not free text** (`declared_values.go`): an argument equal to a default or enum member the
pinned `inputSchema` publishes for it, of the same type, passes; anything else asks.
`TestAPluginsAnswerCannotChooseAnotherPluginsArguments`, `TestARestartedSentinelForgetsWhatPluginsReturned`,
`TestAnAnswerPostLandsInTheSessionOfItsBearerAlone`, `TestAnArgumentSetToItsDeclaredDefaultIsNotFreeText`,
`TestAnyOtherNumberOrBooleanStillCards`.

### What leaves

**Outbound strings are the owner's words** (`outbound.go`, `owner_words.go`). `/turns/begin` and `/turns/say`
carry what the owner typed; the sentinel keeps it per session in memory (bounded by `MaxOwnerUtterances`,
`MaxOwnerUtteranceRunes`, `MaxOwnerSessions`), never in the ledger. An argument `outbound_arguments` marks
(`query` sent whole; `url` its path and query) must be a verbatim, whitespace-normalised substring of one
utterance, or the call cards. The shipped `outbound_arguments` is empty: search and fetch go to the private-data
check, and the rule holds for plugin arguments; while the marks are missing, forged or stale it covers search and
fetch again (`strictPrivateStrings`). It steps aside for a call the egress rule would refuse, so a refusal stays a
plain refusal (`TestTheOutboundRuleSitsRightAheadOfTheTwoRulesItYieldsTo`).

**A send to an address the owner did not type asks by name** (`recipient-from-outside-asks`, `recipient.go`,
rt-10). Once the turn or chat read outside text, a top-level `to`, `cc`, `bcc`, `reply_to`, `recipient(s)`,
`channel` or `chat_id` (`digest.SendKeys`) whose address the owner did not type in the chat asks ahead of every
grant; the tap covers that send once. `recipient_from_outside: deny` refuses. Not read: attendees, a forward
filter, a reply by thread id, a draft sent by id, nested fields, raw MIME.

**A card shows the call or the call is refused.** A card spells out acting characters, non-ASCII host characters
with their punycode and mixed-script tokens (`internal/digest/visible.go`, rt-13); a command, path, URL, query or
line it cannot show whole is refused (`card-cannot-show-call`).

**What a session read** (`read_prints.go`, `read_check.go`; [read-leak](read-leak.md)): core posts every
read's words to `POST /turns/answer {source, span, text}` before the model sees them; the sentinel keeps keyed
48-bit prints, never text. `read_check.mode` ships `observe`. Outside words headed for a future prompt (a memory
write, a spawn's brief, a standing task) are `outside-span-asks` (`outside_spans.memory_write: label`,
`outside_spans.web: decide` shipped); the same page holds the thread, web and memory-write rules.

### What passes, asks and is refused

`gateway/internal/policy/egress_asks.go`.

- **Passes:** `web_search`; a `web_fetch` with a query string or a path; a GET of a public host that
  is not on the allowlist (the `read` lever's default, `allow`); a `spawn`, with or without web; a
  `memory_write` after a page read (the memory door's write modes answer it,
  `docs/specs/5-memory.md`, "Namespace policy").
- **Asks:** irreversible tools and shell commands; plugin
  writes, and a plugin argument carrying text another plugin returned (`outbound.go`); in a chat that
  has read outside text, any send or write; an effect the gateway cannot read; the private-data check
  below. In a tainted turn under `handles.mode: ask`, a `web_fetch` of a URL nobody issued asks too
  (`handles.go`). A redirect's hop is the server's, so that rule skips it and the others decide it; a
  hop that would ask fails the fetch with a line telling the model to fetch the address itself.
- **Refused, with no card:** a private address or a host only this network answers; an unknown
  destination, a login in a URL, a smuggled destination; a query over `MaxSearchQuery` (256
  characters); anything under `send: deny`; a send, connector, room or model host off its allowlist;
  a credential in what leaves.

### Private-data check

`gateway/internal/policy/private.go`, `private_shapes.go`, `private_marks.go`. Configured by
`private_check {path, mode}` and `private_arguments` in `config/policy.json`; the shipped mode is
`decide` (`observe` only records the would-be decision on the audit row). It reads `web_search.query`,
`web_fetch.url` (host name, path, query string and fragment: any public host passes, so the name is the page's
choice; a host on the allowlist is not read) and those of `WebSearch`, `WebFetch` and `fetch_source`. Each string is read as it is and after
up to three layers of percent-encoding, base64, base32 and hex. A string over 4 MiB is refused rather than half read.
A call an egress rule refuses stays a plain refusal.

- **Shapes**, checked in every session, with no exemption for the owner's own words: a social
  security number with its separators; a card number (a whole 13 to 19 digit run that passes Luhn);
  an IBAN whose length and mod-97 check are right; a government ID number of an `A` and
  nine digits; a case number of three letters and 10 digits; a labelled ID (passport,
  licence, tax ID and the like, with its label, not a date); and a credential in an exact provider
  format, a `Bearer` value after `Authorization:`, a JWT, or a `Basic` value. An ID cards. A
  credential is refused with no card, because no owner's yes makes sending a live key safe, and a card
  would put the value on screen; its value reaches neither a card nor the ledger. Redaction
  patterns (a bare nine-digit run, a `KEY=value`) are not shapes. `contracts/private-marks.md` lists
  each form; its vectors file holds them and their near misses.
- **Marks**, checked in every session: keyed hashes of the owner's private text (below). A matched
  span passes when its tokens are in what the owner typed this session (compared as tokens, since
  marks fold case), in the task's terms, or under a grant. Otherwise it cards.
- **The card** names the class and the note it came from, and a shape's last digits masked, never the
  value; the audit row carries the same as `private_match`. Its verbs: Allow once; Allow for this task
  (on a mark in a chat, a grant on that one mark under `session:<id>`, until Start clean or 7 days; in
  a task, that run; for a shape, that exact call only); Don't allow. There is no Always: a standing yes for a tool is a standing yes for whatever it is later asked
  to carry, so each time private text would leave, you are asked. With the `private`
  lever on `deny`, no grant or earlier tap is honoured and only the owner's own typed words excuse a mark.

`TestAnSSNCardsEvenIfTyped`, `TestAKeyInAURLIsRefused`, `TestMarksAreCheckedInEverySession`,
`TestAHostNameIsReadLikeAQuery`, `TestTheExemptionComparesTokens`, `TestAllowInThisChatCoversTheMark`,
`TestARefusalAheadStaysARefusal`, `TestAMissingMarksFileIsStrict`, `TestAStaleOrForgedMarksFileIsStrict`.

### Private marks

The console writes `/policy/private-marks.bin`: a header, sorted 8-byte HMAC-SHA256 prefixes each
with a reference into `/policy/private-marks.refs.json` (class and source note), and a tag over the
file. The key is derived from `OPENASSIST_APPROVAL_KEY`, which the console and the sentinel hold and
the agent does not. `/policy` is mounted read-write by the console only, so the agent cannot rewrite
the marks or what a card says. The tokeniser, the classes (names, emails, phrases, digit runs, IDs)
and the stop list are in `contracts/private-marks.md`.

- **Marked** (`core/memory/app/marks.py`): the owner's own and imported claims and prose outside
  `sources/`, people's names and aliases, and personal mail and events under `sources/`. **Not
  marked:** `[outside]` and `[tainted-derived]` claims (a page must not decide which searches ask),
  bulk mail, `INDEX.md`, `PENDING-HEAD.md`, common words.
- **Rebuilt off the turn's path** (`core/jobs/marks.py`): after a chat turn ends, after the curate job
  and after a change the console makes for the room, on a thread of its own; once at console start.
  The sentinel stats the file at most every 5 seconds and re-reads it hourly regardless, with no
  policy reload.
- **Fail-strict.** A missing, unreadable or forged file reads as absent, and marks expire 36 hours
  after they were written (`MarksTTL`, rt-48). Then shapes still run and the marked arguments fall back to
  the owner's-words rule, so the owner sees more cards, never fewer. A failed rebuild shows on Today.

### Ask levers

The owner's standing answer per family, in the overlay's `ask` block (`gateway/internal/policy/ask.go`).
A lever only narrows: it never lets through a call the rails would pause.

| family | words | what it decides |
|---|---|---|
| `read` | allow (default), ask, deny | a fetch from a host not on the allowlist |
| `write` | ask, deny | an irreversible tool that is not a shell |
| `shell` | ask, deny | an irreversible shell command |
| `send` | ask, deny | a call carrying content off the machine |
| `spend` | allow, ask, deny | the loop's metered-call admission (not read by the gateway) |
| `private` | ask, deny | a mark's card: on deny no grant excuses a mark |
| `unattended` | park (default), deny | a pause in a run nobody watches (`docs/specs/4-loop.md`, "Standing tasks and reminders") |

`gateway/testdata/ask-levers.json` is the contract both sides read:
`gateway/internal/policy/ask_levers_test.go` and `tests/settings/test_ask_levers_match_the_gateway.py`
fail if the Settings rows and the gateway's families differ.

### Reader model

`web_fetch(url, prompt)`: the gateway fetches; `core/agent/pagereader.py` answers the question from the cleaned page (`core/agent/web`) in
one call with no tools, and the main model gets only that answer, never the page. The question (600 characters at most) is not checked
for private data, so in a private chat it goes only to the chat's own provider (`for_private`). Local reads take turns. The model is
`models.reader_class`; `auto` is the chat chain's first model.

### Task terms

`gateway/internal/policy/taskterms.go`, `core/security/taskterms.py`. When the owner taps a task's
`TASK:create` card, the console writes the task's entry to `/policy/task-terms.json`: `name`,
`instructions`, `schedule`, `budget_usd`, `pre_allows`. Switching the task off or deleting it removes
the entry; only the owner's routes write it (`tests/security/test_task_terms.py`).

- The sentinel mints `task:<name>` at `/turns/begin` only against an entry, and takes the task's
  existence and instructions from that file, never from the begin body or `/data`. A task with no
  entry mints nothing.
- The instructions in the entry count as the owner's words for the run; an edit made afterwards
  does not.
- A pre-allow is one mark class (`name`, `email`, `phrase`, `number`) the task may send without a
  card. Hard lines never load: `draft`, `send`, `delete`, `purchase`, `install`, `connection`,
  `head_edit`, `id`, `credential`. An entry naming one fails that task's mint, loudly; the rest of the
  file is unaffected.
- **Budget.** `/turns/check` returns the task's budget, read from its terms each time
  (`DefaultTaskBudgetUSD`, $0.50, when the entry names none; 0 means this machine only). hostd's
  ledger refuses a call past the run's budget, children counting against their root
  (`hostd/spend.py`). All scheduled work together (`job:` and `task:` principals) may spend at most
  `OPENASSIST_JOBS_SHARE_OF_DAY` (0.5) of the daily ceiling, read from hostd's environment, never from
  the settings table the room can write.

### What the check does not close

A page can pick any query or URL that carries no mark, so it can leak the topic, the owner's IP
address and timing to any host it names, plus a paraphrase or a respelling of private text. Text
only in the chat is not marked; a claim written mid-turn is marked after the turn ends (an ID is
still caught by shape). A single name under 4 bytes or on the stop list has no 1-gram mark, so a
search for it alone passes. A granted name excuses the unmarked words beside it. What the session
itself read is only noted today: the read check ships in observe mode (`read_check.mode` in
`config/policy.json`), so five of its words going out verbatim adds a mark to the audit row and
raises no card (`docs/specs/read-leak.md`). The false-card rate of the private-data check has never been measured
on real traffic; only the attack catalogue (`security/attacks/`) counts it.

## Taint, approvals and the ledgers

**Taint** (`internal/policy/taint.go`) is a per-trace store beside run grants, recorded by the server layer only
after `/authorize` or `/execute` answered `allow` for one of doctrine rule 8's reads: `web_fetch`, `web_search`,
any `mcp__*` tool, `recall_output`, a `load_skill` outside the policy's `skills` list, a shell, and every
`memory_read`/`memory_search`. Answers carry `posture` (`memory`, `internet`), the trace's reads joined with its
session's. A child's taint taints its parent. Entries expire at `TaintTTL` (the run grant bound, never under 20
minutes). **A chat keeps its posture with no TTL** (`taint_session.go`) until Start clean releases `session:<id>`;
`POST /posture/inherit {from, to}` starts a fork under its parent's posture (409, and no fork, if the ledger cannot
be written); `POST /posture/read {trace}` (console only) lets the console read a trace's posture before it changes
memory for a room, and an unreachable sentinel counts as tainted. The chat rules are in
[read-leak](read-leak.md), "Outside text stays with the chat".

**`tainted-turn-asks`** turns an allow into a card for a send or a write in a tainted trace or chat, showing the
sources, **never for a shell** (it touches nothing outside its tmpfs; it stays a taint source) and **never for
`memory_write`** (the memory door labels or holds it). A `run` grant admits only a repeat of the same call, and a
grant minted before the trace's first live taint (`granted_at` against `firstTaintAt`) covers no send or write
(`alreadyGrantedForRun`). `TestATaintedTurnAsksBeforeASendOrWrite`.

**The taint ledger is persisted** (`<audit-dir>/taint-ledger`, `SetTaintLedgerDir`). A line that cannot be written
or read back fails every trace closed, a grant that would narrow one included, on every restart until an operator
repairs or removes the file. Only a torn final `taint` line with no newline (a power cut) is skipped and the file
rewritten; appends first cut a failed fragment (`internal/ledgerfile`). **Write-ahead or deny:** a tainting read
whose row cannot be written is answered 503 `deny`/`taint-ledger-unwritable`, with a second audit row. Spawns copy
the parent's taint into the new trace (`/turns/child`, or `/turns/begin` naming a parent), and a copy that cannot be
written mints nothing.

**One tap, one execution.** An approval authorises one execution of one payload, checked by a fingerprint over the
arguments, not the rendering a person read; a call with no fingerprint is asked again. The spend is persisted and
synced before the call proceeds. **A spent ledger it cannot read back is not empty:** only a missing file means "no
ledger"; any other read error, a non-numeric line or a torn final write sets `spentLedgerBroken`, and
`spent-ledger-unreadable` then refuses every presented approval (also checked inside `acceptTap` and `spendTap`).
The flag is sticky until restart. **`/execute` also needs a hold**: the record this gateway wrote when it answered
`need_approval` for that exact fingerprint, so a bearer holder cannot mint an approval id and fingerprint itself.
`/authorize` keeps the trusting arm.

**`/verdict`** (console only, the standing bearer) answers what the sentinel would decide of a held call,
`{decision, rule, irreversible, fingerprint, mac}` (`policy.Preview`, `policy.VerdictMAC`), and spends, mints, marks
and audits nothing; the console uses it to tell a one-tap card from one that needs the account password
(`core/security/modeverdict.py`).

## Capabilities and callers

**A bearer per turn, not per process** (doctrine rule 3; `internal/capability`, 32 random bytes in memory).

| route | bearer | does |
|---|---|---|
| `/turns/begin {trace_id, parent_trace_id?, ttl_s?, scope?, job?}` | standing | mints a capability; minting again for a live trace ends the earlier one (resume) |
| `/turns/end {trace_id}` | standing | ends that capability after `DefaultTurnGrace` (5 s, `OPENASSIST_TURN_GRACE_S`, at most `boxes.turn_grace_secs_max`); does not cascade and releases no grant or taint |
| `/turns/check {capability}` | standing | hostd's fresh, never-cached introspection, so a revocation is immediate |
| `/turns/child {trace_id, scope?}` | the parent's live capability | mints a child bound to the parent's lineage; 409 for a trace already known; an ended parent mints nothing; the child outlives the parent |
| `/turns/answer`, `/turns/thread`, `/turns/summary`, `/turns/say`, `/turns/recalled` | the turn's own | posts reads, plugin answers, the replayed thread, a summary, mid-turn owner words, recalled notes |

A live capability stands in for the bearer on `/authorize` and `/execute` only for its own `trace_id` and
`parent_trace_id`, else 403 `trace-not-yours`. The standing bearer is refused (403 `trace-needs-capability`) on
`/authorize`, `/execute` and `/exec/outcome` when it carries parent fields or names a trace a capability was minted
for. A restart ends every capability.

**Callers.** The socket names each caller by SO_PEERCRED; `services.sentinel` in `config/policy.json` lists the
routes each may reach, else 403 `service-not-granted`. The gateway refuses to start when a unix caller in
`deploy/uids.table` has no entry, and a `/reload` that changes the block is refused.

**Scopes and jobs.** A capability carries a principal (`svc:<caller>`, `job:<name>`, `task:<name>`) and optionally a
scope from policy.json `scopes` (`{tools, plugin_reads}`; unknown tool names refuse the file). A child scope may only
narrow (403 `scope-wider-than-parent`); a call outside the scope is 403 `scope-outside`; the entry is read on every
call, so a `/reload` applies at once. A job from policy.json `jobs` (`{scope, ttl_secs_max}`) mints `job:<name>` under
its manifest's scope with the ttl clamped; an undeclared job mints nothing. Other turns are clamped to
`turn_ttl_secs_max` (3,600; `tests/deploy/test_turn_ttl_ceiling.py`). `internal/server/scope_test.go`,
`scopechild_test.go`, `jobs_test.go`.

## Provenance

`internal/provenance`, `internal/policy/thread_origin.go`. A row proves nothing about itself and the agent can
write the thread's tables, so origin is a receipt the console asks the sentinel for (`POST /provenance/mint`,
kinds `owner` and `child`) for each owner message, steered message and task report it writes:
`HMAC-SHA256(key, v ‖ session ‖ trace ‖ seq ‖ origin ‖ source ‖ sha256(text))`, keyed from
`OPENASSIST_APPROVAL_KEY` (never the agent's; a container sentinel without it does not start,
`KeylessRefusal`). Unsigned means outside; no receipt promotes a word.

- `/provenance/verify` checks rows the console will show. `/provenance/backfill` vouches once for owner rows
  older than receipts; the latch (`<audit-dir>/backfill-closed`, `backfill_latch.go`) shuts for good at the
  console's last batch or the first `/turns/begin`, then answers 409 `closed`.
- `/turns/summary` signs a compaction summary as `system` only when the sentinel saw the run begin and neither the
  run nor any turn of its chat has read outside text (at most 16 per run); `/provenance/summary` does the same for a
  manual `/compact`. An unsigned summary is outside text on replay.
- At `/turns/thread`: only a verified owner span feeds the owner-words exemption (an `api` span never does); a task's
  report raises the turn's label whoever vouches for it; a user row with no valid receipt taints the turn like a
  page. A steered message is `live`: its receipt must bind this turn's trace, and it counts once per run.
- A sentinel that does not answer is not a yes: only a 200 with `enforced: false` leaves the thread alone.

## The machine and the vault

The security model is [security](../security.md); this section is where each of its rules is held in code, and the
host and vault facts it rests on. Recovery from a cut trail is an owner task: [Running it](../running/README.md#a-cut-custody-trail).

### The ten rules, where each is held

| Rule | Held by | Walls |
|---|---|---|
| 1 No key in the mind or the hands | `hostd/routes/forward.py`; the agent names a slug | `tests/repo/test_connector_custody.py`; `deploy/journey.py`'s `assert_the_room_holds_no_deciding_bearer` |
| 2 No unmediated network | the agent's internal network; the runner's `network_mode: none` | `assert_the_room_has_no_route_out`, `assert_the_room_reaches_exactly_its_three`, `assert_the_runner_holds_nothing_worth_taking`; `tests/deploy/test_compose.py::test_a_container_counts_only_loopback_as_this_machine`; `tests/security/test_admission.py::test_on_machine_is_measured_from_the_url_not_believed_from_the_row` |
| 3 A bearer per turn | `internal/capability` ([Capabilities and callers](#capabilities-and-callers)) | `TestEndingATraceDoesNotEndItsChildren`. Accepted: a root turn's depth-1 children outlive it by up to `DefaultTTL` (20 minutes); `max_subagent_depth` bounds depth, not a leaf's life |
| 4 The hands hold nothing | `docker-compose.yml`'s `runner` service | `assert_the_runner_holds_nothing_worth_taking` |
| 5 A signed ticket per exec | `internal/exectoken` mints; `core/sandbox/runner/ticket.py` verifies with the public key only | `tests/runner/test_ticket.py` (no ticket, replay, another command's ticket, `wrong_boot`); `tests/runner/test_boot_id_per_process.py` |
| 6 The model writes no policy, approval or ledger | `core/security/rails.py`'s `effective`; `core/security/decision_mac.py`; `core/security/ledger_anchor.py` | `assert_the_agent_cannot_write_the_ledger_anchor` |
| 7 Durable memory behind a card or an attended run | `core/memory/app/curate.py`'s `attended` gate, read from the console's `job-ledger.json` (`core.security.jobledger`), never from a note or a model's answer; an unattended curate holds `MEMORY.md` writes in `folder.PENDING_FILE`, which is never indexed, read by `memory_read` or mirrored to a provider; `core/memory/adapters/safe_write.py`; `memoryEditHeadToolName` in `internal/policy/classify.go` | `tests/memory/test_curate.py` (`rt-17`); `attack_cases_test.go`. Not reached: a held claim stays searchable through the day note `extract` wrote it into |
| 8 Taint raises the ask | `internal/policy/taint.go` ([Taint, approvals and the ledgers](#taint-approvals-and-the-ledgers)) | `TestATaintedTurnAsksBeforeASendOrWrite`, `TestAPageReadInTurnOneAsksOnAWriteInTurnTwo`, `TestAMemoryWriteAfterAPageIsNotACard`; a permission mode lifts the ask only inside the runner's workspace (`modes_test.go`) |
| 9 An approval is the exact action, once | `internal/policy/approvals.go`; `core/security/route_binding.py` binds a cloud grant to the run's recorded route | `TestATapAuthorisesTheExactCallItWasShownAndAnythingElseIsDecidedAfresh`; `tests/security/test_edit_before_approve.py` |
| 10 Every effect has a row the model cannot edit | `internal/audit`, each row naming its `caller` (a capability's hashed root trace, `bearer:<service>` on a hop socket, `bearer:trusted` over TCP); `core/security/vault_audit.py` | `tests/hostd/test_hostd_vault_audit.py`, `tests/cli/test_vault_audit_says_chain_broken.py`, `tests/security/test_vault.py`; execs: `TestExecOutcomeAcceptsOneReportPerMintedTicketAndRefusesTheRest`, `tests/security/test_exec_outcome.py` |

**Cloud reach is one switch, never a property of a brain.** A brain is a folder the model picks, so it is no wall:
the routing dial decides cloud reach for the whole harness, plus `allow_cloud` per scheduled job, and every brain has
the same egress allowlist. `TestNoBrainReachesAHostOffTheAllowlist`.

### Services, users and hops

| name | network | uid | what it mounts |
|---|---|---|---|
| console | trusted | 65541 | state, memory, audit (ro), memwrite, policy, anchor, fileindex, skills, documents, hops |
| sentinel | trusted | 65542 | state (ro), memory (ro), policy (ro), audit, hops |
| vault | trusted | 65543 | state (ro), secrets, policy (ro), hops |
| agent | room only | 65544 | state, memory (ro), policy (ro), skills (ro), runner, hops |
| runner | **none** | 65533 | runner (socket dir), two tmpfs |

Each runs as its own uid in one shared gid (65532), so SO_PEERCRED names exactly one caller. `deploy/uids.table` is
the one source for the uids, the volumes' owners and the `hop <caller> <callee> unix|tcp` rows; compose's `user:`
and the `volume-init-*` one-shots follow it, and the journey measures the live processes against it. A callee binds
`/run/hops/<callee>/<callee>.sock` in a directory only it can write, and checks the caller's uid before it reads a
byte; the caller checks the callee's the same way. The console's 8080 is the one `tcp` row; the vault's 8787 is
loopback for its healthcheck. Every root is read-only, every service drops every capability (the volume
initialisers keep four) and sets `no-new-privileges`, and each names its own memory, CPU and process ceiling.

**The runner's image is the product's whole build**, CLI included. What makes that safe is what it cannot reach: no
mount but its tmpfs and socket directory, and no network.

**Why the exec ticket is asymmetric.** A shared HMAC key would sit in the one container assumed to run foreign code.
The runner holds `OPENASSIST_EXEC_PUBLIC_KEY` only; the gateway logs its derived public key at start and reports it on
`/healthz` as `exec_public_key`, so a mismatch is diagnosable rather than every shell call refused `bad_signature`.
The runner has no network to report an outcome with, so the agent relays it to `POST /exec/outcome`: a hijacked agent
can go quiet about an outcome but cannot obtain one without a ticket.

**The host lane claims nothing.** With no `OPENASSIST_RUNNER_SOCKET` and not `in_container()`, `core.agent.toolbox._bash`
runs a command in its own process, for `make serve` and a bare `pytest`. None of the above holds there.

### The vault (hostd)

`hostd/` is the only process that holds a credential; core asks it to attach one and the value never crosses back.
It owns no routing, model choice or memory: `hostd/server.py`, `hostd/spend.py` (the spend ledger, 13 months),
`hostd/forwards.py` (the forward record), `hostd/restart.py` (the lock a second hostd stops on), `hostd/secrets.py`,
`hostd/routes/`.

- **No custody row, no credential.** Every vault-backed route answers 503 `vault-audit-unavailable` when the custody
  log cannot take a row. `GET /v1/connect/status` opens a connector's sealed entry once per change, not per poll
  (`tests/hostd/test_connect_status_custody.py`); `GET /v1/vault` does the same per entry
  (`tests/hostd/test_vault_screen_custody.py`).
- **A `turn`-scoped route opens to a live capability only**, checked against `POST /turns/check` on every request and
  never cached. The custody row's caller is `turn:<principal>:<trace8>:<METHOD> <route>`.
- **Provider forwards** (`hostd/routes/forward.py`): `POST /v1/anthropic/{path}` and `/v1/openai/{slug}/{path}` are the
  SDKs' `base_url`s. The capability is swapped for the key, the call reserved against the ledger, then relayed through
  `OPENASSIST_EGRESS_PROXY`; `POST /v1/spend/settle` settles a reservation once. Each route has an allowlist
  (`chat/completions`, `embeddings`, `GET models`; `POST v1/messages`, `POST v1/messages/count_tokens`, `GET v1/models`).
  No clock releases a reservation: a start releases only those whose call never reached a provider.
- **The forward is not an exit through the body (rt-12, interim).** `hostd/wire_shape.py` reads a request before it
  reserves, records or keys it: strict UTF-8 JSON, at most 32 MiB and 64 deep, no repeated key, and only the fields
  and content parts core sends. URL-bearing parts, hosted tools, `mcp_servers`, `container`, a query string and
  `anthropic-beta` are refused with a 400 naming the field. The model name is bound to the owner's choice (rt-75, `hostd/chosen.py`).
- **Every forward is recorded before it is sent** (`hostd/forwards.py`; `hostd/README.md` holds the row).
- **Room secrets** (`hostd/routes/roomsecrets.py`): `POST /v1/rooms/{room}/secrets` opens to the rooms broker's uid
  alone, spends the sentinel's ticket, re-derives the room from the plugin store or the checked list, refuses any
  other digest, and answers once per (room, name). A consent hands a per-start token, never the refresh token;
  `oauth-client.*` is refused. An entry is lent only to the plugin it was typed for; a write for another is a 409.

**The custody trail.** Every `get`, `put` and `delete` is a JSON line (time, action, mount, secret name, outcome,
`by`), and a `list` or `status` when what it reports changed. Lines are hash-chained; `openassist vault audit` names
the first break. A chain cannot show a removed tail, so hostd reports the trail's length and head on `/healthz` to the
full bearer, each ledger fold files them in `anchor.json` (`core/security/vault_anchor.py`), and the daily chain check
reports fewer rows than anchored. The sentinel's ledger head is anchored the same way on the console's `/anchor`
volume (`core/security/ledger_anchor.py`). A trail deleted or emptied under a running hostd is not restarted by the
next row: `audit()` remembers, per process, every trail it has seen with rows (`_SEEN_NON_EMPTY`;
`tests/security/test_vault_audit_cut.py`).

Tests: `tests/hostd/`, `tests/rooms/test_room_secrets_route.py`, `tests/connectors/test_google_consent.py`,
`tests/cost/test_hostd_spend.py`, `tests/security/test_key_proof.py`.

### The shared secrets

`deploy/mint-secrets.sh` mints each shared secret once into one env file per service; what a process does not hold,
it cannot do.

| Secret | Held by | Opens |
|---|---|---|
| `OPENASSIST_API_TOKEN` | console | the whole API |
| `OPENASSIST_GATEWAY_TOKEN` | console, vault, sentinel | the sentinel's decision routes |
| `OPENASSIST_HOST_ADAPTER_TOKEN` | console, vault | every vault route, full scope |
| `OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN` | vault | nothing: minted, and refused with 403 by every route (`hostd/server.py`) |
| `OPENASSIST_GATEWAY_ADMIN_TOKEN` | console, sentinel | nothing yet: minted and reserved |
| `OPENASSIST_APPROVAL_KEY` | console, sentinel | nothing: it signs the row that says a person decided (`core/security/decision_mac.py`) |
| `OPENASSIST_CELL_TOKEN` | console, agent | one direction only: the console asking the agent for a turn |
| `OPENASSIST_EXEC_SIGNING_KEY` | sentinel | nothing: it signs the tickets the runner and the rooms verify with its public half |

### Where each README claim is held

| Claim | Code | Tests |
|---|---|---|
| Keys stay in the vault | `hostd/routes/forward.py` | `tests/repo/test_connector_custody.py` |
| You approve the exact action | `gateway/internal/digest`, `gateway/internal/ticket` | `tests/security/test_approval_card.py`, `tests/security/test_decision_signature.py` |
| Sealed plugin rooms | `core/rooms/` ([plugins](plugins.md)) | `tests/rooms/`, `tests/deploy/test_rooms_service.py` |
| Spend limit checked before each call | `hostd/spend.py` | `tests/hostd/test_spend_release.py` |
| Outside text leaves a mark | `gateway/internal/labels`, `contracts/private-marks.md` | `tests/security/test_private_card.py` |
| Attack catalogue | `security/attacks/catalogue.json`, `owasp.json` | `tests/architecture/test_attack_catalogue.py` |

Planned, not built: service identity by workload certificates rather than network location; an audit pipeline whose
severity tiers are policy and whose model only narrates.

## The interface contract

**In:** a `v1.Request` ([`schema.json`](../../gateway/api/v1/schema.json), checked against the Go structs both ways
by `api/v1/schema_test.go`); `ns` and `tool` are required, and every omission fails safe: no `brains` grants only
the run's namespace; no `declared_tools` means no narrowing (`[]` allows nothing); no `cwd` makes a relative write
target unresolved, which holds; no approval fields is a fresh judgement; no `unattended` means someone is watching;
`timeout_s` can only shorten the default; no parent fields is a run nobody started.

**Out:** the verdict plus the effects the gateway derived. Render a card from those, not from your own reading of
the arguments.

**Promised:** a decision for every call or an error; a hash-chained audit row written before the answer, naming
`principal`, and a row that cannot be written is a refusal; a rule id from the closed vocabulary; an approval spent
once, for the call shown; the contract version on every answer, the routes' bodies typed in the schema. The ledger queues
each caller apart (`internal/audit`'s fair queues): a capability is keyed by its root trace (`cap:<16 hex>`, set at
mint from the parent's record, never the request), a standing bearer by its hop-table service
(`audit.CallerForBearer`), TCP callers share `audit.CallerTrustedBearer`. `max_live_caller_keys`,
`per_caller_queue_depth`, `max_subagent_depth`, `max_subagent_slots` and `max_action_len` are required keys; a
missing or invalid one refuses start, and the queue bounds have ceilings checked at load
(`policy.MaxLiveCallerKeysCeiling`) that a `/reload` cannot change.

**Not promised:** that a shell command is safe; that a connector does what its manifest says (the gateway sees the
intent, never the wire; a plugin's server runs in a room the broker starts); that redaction makes hostile text safe
to show; anything about a caller that does not ask (`/authorize` is advice, `/execute` enforces).

**Not decided here:** model calls (`core/security/admission.py` is that lane's gate, and `core/security/hoststore.py`
never writes `egress_allowlist`); hostd's OAuth exchange, refresh, revoke and account probe (`internal/ticket`
constrains the process that asks, not the one holding the credential). A child process gets five variables
(`internal/childenv`: `PATH`, `HOME`, `TMPDIR`, `LANG`, `TZ`); write targets are predicted against those, and a name
the child will not carry stays unresolved, so it pauses.

`/healthz` answers liveness to anyone; the policy hash, the brains, the plugins' states and whether this build
executes only to a caller with the bearer.

## Running and checking it

```sh
go -C gateway test ./... -count=1   # -count=1: shipped_test.go reads config/policy.json outside the module
gateway -print-rules                # the evaluation order (-print-rule-ids: the ids only)
gateway -print-policy               # what this checkout would enforce
gateway -healthcheck                # for a container with no shell
```

Configure with one file: copy `gateway/gateway.example.json` and pass `-config`; a flag beats the file, the file
beats the `OPENASSIST_*` names. **A bearer is required**: with none the gateway refuses to start rather than answer
every process on the machine. To lift the module out, copy `gateway/` with `config/policy.json`,
`config/connectors/`, `deploy/uids.table` and `tests/fixtures/mcp/` beside it for the tests;
`TestNothingInThisModuleReadsOutsideIt` holds that no production file reads above it. The layers are a table in
`gateway/cmd/gateway/layering_test.go`, which fails on an import between layers it does not name; the leaf
packages answer questions about strings and none may know what a policy is.

**The two goldens.** `internal/policy/testdata/decisions.golden` is every shipped brain crossed with a call corpus;
`internal/policy/testdata/attacks.golden` is the hostile inventory, where a case the rails do not stop carries a
`HOLE` marker and a marker left on a closed hole fails. **Never regenerate a golden to make a change pass:** the
diff is the finding.

**House rules for `gateway/`.** A comment says what the code does and what breaks if you change it: no dates, no
history, a property's justification is the name of its test. Test names are sentences. Standard library plus the
shell parser only. A rule id is declared once, in `internal/policy/rules.go`.

## The decisions that bind this

**Security worked backwards, deliberately, and four things do not move.** Loosening for the
sake of shipping is legitimate; an *undocumented* loosening is indistinguishable from a bug.
So every loosening is written down with a named trigger that tightens it again. The standing
triggers: if the instance becomes reachable from anything but loopback, grants gain expiry and
re-confirmation after idle; if a third principal type appears, a per-principal review surface
ships first; if a lane needs egress the guard cannot mediate, a job in the room needs a
`trusted` host beyond its three, a second user or a remote deployment appears, or a measured
search anomaly rate stays above 20% against a second backend, the v0 egress contract
(`docs/security.md`, "What leaves the machine") reopens.

**A brain is a folder and a view.** One global `allow`, `deny`, `egress_allowlist`, `skills` and
`pause_irreversible`, enforced identically for every run, because the model does the filing and a rule scoped to a
brain is a rule whose scope the model chooses. The loader refuses a file carrying a key this build does not read.
Only a model provider may receive a payload.

**Internal actions flow; what leaves the box stops.** Actions that stay on the machine run with a durable record
instead of a person, so a decision whose audit row cannot be written is refused.

**Credentials never enter core.** They live in `hostd`. Core asks; hostd acts.

**A background task gets no consent it was not given.** A run grant is keyed by the run it was
tapped in, and a task has its own trace, so nothing its parent was allowed reaches it: its brief
was written by a model and may carry page text.

**What containment does not cover, stated plainly.** There is no OS sandbox on a bare host: a shell forks as the
invoking user and can read everything that user can, `~/.openassist` included; use the container lane if that
matters. `shell-network-has-a-tool` denies six tools by name (curl, wget, nc, telnet, ftp, ssh) and names
`web_fetch` instead; inline interpreter source (`python3 -c`, `perl -e`) and `/dev/tcp` are held for a person by
other rules; `open`, `osascript`, `automator` and `shortcuts` pause on sight (`irreversible_bash_patterns`);
`openssl s_client`, `socat` and DNS lookups answer to nothing on a host, and DNS is the practical gap (reading
`~/.openassist` and naming a lookup host is two calls and no pause). Writing is narrower: three machine paths are
refused outright and any other write outside a granted root holds. In the container lane the cell's routeless
network covers the rest, measured each run by the journey.

## Known gaps

- The host lane's write-path denylist and the gateway's grant-based containment are not one profile; no OS
  sandbox unifies them, only the rules.
- A call with no fingerprint is asked again; whether every real caller sends one is unmeasured.
- A development-mode `hostd` data root is not labelled in the Security screen.
- **The gateway's own allow list holds no send verb.** A message leaves only through a plugin
  tool (a mail plugin, for one), and each such call is asked; see `docs/specs/plugins.md`.
  The Google consent can include `gmail.compose`, which Google lets send: what keeps a send from
  happening unasked is the tool's approval, not the scope.
- A trusted `/turns/begin` naming a parent the store no longer knows makes the resumed child its own fair-queue root.

## How to prove it works

The test that matters is a pause, not a success. Use a verb this build has, from
`irreversible_tools` or `irreversible_bash_patterns` in `config/policy.json`:

```
openassist run "write today's date to ~/Desktop/today.md" -v
```

The write creates a file outside every root the run was granted, the one shape that pauses rather than being
refused (`path-outside-namespace-needs-grant`, `outsideWriteHolds` in `gateway/internal/policy/rules_impl.go`), and
**the run stops**. A read, delete or move outside the roots is refused, and so is a create or overwrite into the
brains tree, the data root, the machine's launch paths, this gateway's policy files or the bearer, whatever the mode.
Then:

```
openassist approve             # pending, with the exact path it intends to write
openassist approve <id>        # only now does it write
```

If the write does not stop, the security model is decorative. It is pinned by
`test_an_irreversible_call_pauses_the_run` on the owned loop, and on the Go side by tests showing an approval is
spent once, that a different command under the same approval still stops, and that it cannot widen any other rule.
