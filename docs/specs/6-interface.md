# 6 · Interface

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

The window onto the other five (terms: [glossary](../glossary.md)): the web console you use in a browser, the `openassist` command line, and
the HTTP API both sit on. An interface adds no capability of its own; it shows what the loop, the gateway and
memory do, and lets you decide.

**Owns:** `frontend/` (React), `core/cli/`, `core/api/v1/`, `core/views/surfaces/`, `docs/manual/`
**Does not own:** any capability. An interface adds none.
**Contracts:** [`openapi.json`](../../contracts/openapi.json) (reference: [api](../reference/contracts/api.md)); a space's manifest is on [spaces](spaces.md)

---

## Where it is now

**Web**: Vite and React, one folder per surface under `frontend/src/surfaces/`. The rules the screens keep are
below. A paused turn shows its card in a bottom-anchored sheet
(`frontend/src/surfaces/chat/ApprovalSheet.tsx`).

**CLI**: `openassist` (`core/cli/parser.py`): `serve`, `run`, `migrate`, `env`, `hostd`, `cell`, `approve`, `resume`,
`memory`, `plugins`, `schedule`, plus the account, provider, vault and connect verbs.

**Manual**: `docs/manual/` lives on disk only; no screen serves it. It is held to a tighter standard than these files.

## The decisions that bind this

**The console has a build step: Vite and React.** FastAPI serves the built bundle; there is no second server in front of the port.
The bundle is built in the image's node stage, not committed; production never runs `npm`.

**Dependencies may be adopted, but only headless ones.** A styled component library ships its own palette into
`node_modules`, where the single-source-of-colour lint cannot read it. So the icon set is hand-drawn, and there is no
raw hex and no px font-size under `frontend/src`. Each adopted or declined front-end dependency, with its reason and
the trigger that would reopen it, is a row of `config/vendors.json`.

**A control's accessible name is a safety property.** A button that sends something and cannot be named cannot be
approved with confidence.

**The rail: one home per page.** Today · Chat · Memory · Tasks · Spaces · Plugins · Settings, with Advanced pinned at
its foot (`RAIL_SECTIONS`, `ADVANCED_SLOT` in `frontend/src/contract/index.ts`). Tasks and Spaces are left out
(`LATER_SLOTS`, `kernel/shell/doors.ts`) until there is a task or a space, or the page is opened. Installed spaces appear under Spaces
only while one is open. Models and the Vault are pages of Settings; System view (`/overview`), History, the Map and Trace
are pages of Advanced. History (`/activity`) is the one page for every log. The agents are a section of How it works
(`/security`). Approvals is not a door: its page lights Today, whose "Needs you" holds the cards and wears their count.
The phone's tab bar is Today · Chat · History (the `activity` slot) · Memory (`TAB_SLOTS`); More holds Tasks, Spaces, Plugins, Settings, Advanced and
dark mode (`MORE_SLOTS`). Nothing is drawn that is not built.

**System view is a page of Advanced** (`/overview`): the machine at work, where Today is your own day. It reads two routes:
`GET /overview/live` (`core/views/reads/overview.py`) for the map, timeline, figures and report, and
`GET /approvals?state=pending` (the same rows the Approvals queue reads, asked only while a card waits) for the exact
action of each held call.

- `GET /overview/live` carries the last hour's spans (a tool call says what the sentinel did with it; a model call says
  nothing of the kind, since the sentinel never sees one), the cards waiting, the last day's figures, and what the map
  needs (providers, plugin rooms with hosts, secret names and LAN pins, the hosts the sentinel let calls reach, the runs
  going). Each span carries its cost, the gateway's reason, `sentinel_at` and duration, whether a ticket went out, who
  performed it (the rule id) and why an allowed call was not run. `spend` is today's cost by the console's own ledger
  beside `hint_ceiling`, the console's own daily cap (hostd enforces a separate cap this does not read); `hint_ceiling`
  is 0 where nothing may be spent.
- **What crossed the walls has two witnesses**, from local midnight: the rooms broker's connection rows
  (`GET /v1/egress?since_ms=`, each on the trace and span whose window held its opening) and hostd's forward record
  (`GET /v1/forwards?since_ms=`); `egress_read` and `forwards_read` are false where a witness could not be asked. A
  tool call's `crossed` is a list, or null if unknown. A model call's `key` is hostd's row only when exactly one 2xx
  forward names it (`core/security/keyproof`). `unwitnessed` lists rooms with a stretch nobody saw, `between_calls` the
  connections no call owns, `facts.reached` what the day reached (with `reached_partial`), `wall_marks` each wall's
  newest five with the newest refusal always kept. `facts.today` counts `runs` and `refused` (sent-back calls included) from local
  midnight; `facts.today_runs` lists them, newest first, cut at `RUN_CAP`; `next_job` is the clock's next run
  (`core/views/reads/overview_walls.py`).
- The gateway's audit lines are read through a cache that parses only what is new and keeps the hour whole and the
  rest of the day as a few fields, twenty thousand lines in under 10 MB; a busier day says so (`audit_partial`,
  `tree_partial`). The page refetches on the `live` revision (`core/views/reads/overview_rev.py`) as well as `runs`,
  `events` and `approvals`, reads the hour whole again `SETTLE_MS` after the calls or rooms stop changing (what crosses
  is written after the call), has no stream of its own, and draws nothing those reads did not carry. `?trace=` replays
  a run with its readers and sub-agents.
- **On screen, four things at most:** a header line (with the needs-you chip when a card waits: one ask shows Allow
  once and Deny under its exact call; several show the oldest and a count; a long call, an email, an install or a
  private-data call opens the full card; the chip is the `compact` approval card, so a tap is held for Undo and every
  count stays at the tap through the four-second hold), the map (runs, the Sentinel and Smokescreen walls with each
  room's last five marks, hosts, Keys with the model chain), one timeline (an amber band for each real wait), and, when
  nothing is working and nothing waits, the Today line that opens the report of what crossed the walls.
- **A run parked on the owner is waiting, never working**, however old: the header counts only runs going, the map is
  quiet when none is, and a waiting run no card names is said as "n run waiting on you", so the header never reads "All
  quiet" over it. Times use the locale's hour cycle. On a phone the map stacks to the screen's width. A press opens one
  panel of plainly named fields (a bottom sheet on a phone) and never moves the playhead; only the timeline does. Every
  server string is drawn through `Shown` (`visible` inside the map's SVG). `List` shows the same calls as words
  (`SpanList`). Code: `surfaces/overview/` (`scale.ts` the folds, `model.ts` the rules, `reads.ts` the hooks).

**The screens keep to their walls.** A control ships only when its backend is real, and no sample data is shown. Where a
design would draw something a wall forbids, the wall wins:

- **W1** a room reaches no private address except one exact LAN host the owner tapped on its install card (plugins, "The LAN exception").
- **W2** backup writes to a folder the owner mounts on the host; the console has no route out.
- **W3** a private-data card shows the class and a masked value, never the raw value.
- **W4** the registry is searched by name only by the console, through the edge, in the one query shape the install job's sentinel row admits; an install resolves the exact name it was given.
- **W5** the analyst never acts; its Apply is the owner's tap on an existing route.
- **W6** saving a task files a `TASK:create` card; the task stays off until the tap.
- **W7** a fork inherits its parent's posture and no grants.
- **W8** "pre-allowed" steps are read-direction tools only, for that run, never an Off tool.
- **W9** the install card's Allow sits behind the same warning as the plugin page; the high tier starts at Ask.
- **W10** untrusted text cannot be kept to memory from a held row.
- **W11** client tokens are stored hashed, shown once, and their calls pass the sentinel.
- **W12** the proactivity dial changes what is suggested and never lifts an Ask.
- **W13** a restore runs with the stack down; the UI only stages and confirms.
- **W14** meters and a decided card's tag stay neutral; no animation the motion budget dropped comes back.

**Two words, one meaning each.** *Asked* means a call stopped on a card, whatever was then decided (a receipt's "2 asked",
History's "Asked you"). *Waiting* means a card is pending now; it is amber and shows only while it waits.

## The contract

**Turn frames, the trace, and approval cards** are the whole vocabulary a UI reads from core. A future surface (a
messaging channel, a mobile app) needs exactly these three to render a turn. A turn frame is one of `TURN_FRAMES`
(`core/agent/loop/frames.py`), streamed while a run is live:

- `ping` `{ts}` every 15 s the run is quiet, so a client tells a long silent step from a dead connection (three missed
  is the second); stored nowhere.
- `subagent` `{subagent, title, status, model, why}` on the PARENT's stream when the turn starts a task; the task's own
  frames are on its own trace.
- `tool_started` `{trace_id, span_id, tool, plugin, ts}` before the call's `span` exists; `tool_progress`
  `{trace_id, span_id, tail, lines, bytes, ts}`, a running call's last lines, redacted like its stored output, one per
  call in the ring, never shown to the model; `tool_settled` `{trace_id, span_id, ts}` takes the start back when the gate
  holds or refuses the call. None of the three is stored.
- `steered` `{trace_id, message_id, client_msg_id, trusted, text, ts}` (the POST's own first frame adds `session` and,
  on a retry, `duplicate: true`): the door took a message sent while the run went; `trusted` is whether the sentinel
  confirmed the words as the owner's. `steer_taken` `{trace_id, message_ids, skipped_calls, answered, ts}`: the loop read
  it at a step boundary, which calls it overtook (each told "Not run"), and whether the answer was already given (it
  goes on, the next words continue it, and the thread stores one answer after the message).
- `reports_taken` `{trace_id, tasks, answered, ts}`: the loop was handed its tasks' reports; with `answered` it writes
  its answer again, and a screen puts the new answer in the old one's place under a quiet line, never beneath it.
- `queued` `{trace_id, reason, note}`, the door's fallback: `turn_in_front` (a turn of its own waits) or
  `agent_not_responding` (nothing was written). A message sent mid-run otherwise joins the SAME run.
- `finishing` `{trace_id, tool, ts}`: a Stop is letting an approved call finish. `compacting` `{trace_id, done, ts}`
  (plus `on_machine`, `budget_s`, `trimmed` from a turn's own pass): a checkpoint is being written before the answer.
- `done`: a stopped run's carries `stopped` `{cut, let_finish, children, interrupted?, says}` (the same facts ride the
  run's thread row); a run stopped with a message waiting ends with `continues` `{trace_id, message_id, text}`, the run
  that carries on with every unread message in order, and `says` opens "Interrupted to read your message.". A turn that
  failed after writing words carries them as `kept`, on `done` and on the stored message; `output` and `content` are
  then only why it stopped (`core/runs/kept.py`).

A thread message the owner sent mid-run carries `steer` (`sent`, `read` or `not_delivered`); the in-flight read
carries `live.pending` and `live.asked_id`. `GET /sessions/{id}/sent/{client_msg_id}` says what became of a message by
the id its POST carried (a tab whose send was cut asks this, never the thread's words; a POST that repeats an id is
that message, never a second turn). `DELETE /sessions/{id}/steers/{message_id}` takes one back before the run reads it
(409 after). A chat POST may carry `images`, up to four `data:` URLs (PNG, JPEG, GIF or WebP, 3.75 MB each, so 5 MB once base64): refused
(422) before anything is written when the turn's first model takes none (`config/providers.json` `images`), never a steer, and
kept with the question (`core/sessions/images.py`; bytes the chat already holds are a repeat, migration 168). An item may instead be the id of an image this chat keeps: an edit sends its list, an empty one dropping the question's images, and a regenerate sends them again; the thread row lists them as `images` `[{id, media_type}]` and
`GET /sessions/{id}/images/{image_id}` serves one. A trace is the same run's steps, persisted once it has settled. An approval card is one held action,
pending or decided.

**Where each side declares it.** The TypeScript side is ring 0, `frontend/src/contract/wire.ts`: it imports nothing, so
nothing it names can become internal to one surface. The Python side has no mirror package: each shape's version sits
beside its producer (`TURN_CONTRACT` in `core/agent/loop/frames.py`, `TRACE_CONTRACT` in `core/views/reads/trace.py`,
`APPROVAL_CONTRACT` in `core/security/approvals.py`). A `core.contract` package would add the cross-package edges
`[tool.importlinter]` keeps out.

**The version rule.** One integer per shape. Adding a field never bumps it (an older reader ignores an unknown key).
Removing a field, or changing what one means, always does. The server serves only the current version; the browser
reloads once idle on a mismatch (`kernel/lib/stream.tsx`'s `hello` handler); any other consumer must refuse a number
higher than it has seen. `core/api/v1/runs.py`'s `contract_versions()` collects the three numbers and is served on
`GET /health` and on the live stream's first `hello` frame.

**Channel-neutral by design.** A frame or trace step carries data plus the sentences core already composed for a person
(`says`, `route_words`), never a hint about how to draw it. Fold state and block boundaries stay in `kernel/`.

**How the trace is ordered.** `core/views/reads/trace.py`'s `steps_of` builds `trace/2`: the prompt; then, when the run
read any, one `memory` step from `runs.memory_used` (the same list the live `routed` frame carries); then every `events`
row of the run in `id` order (emission order, not `ts`: two spans can share a millisecond); a model call's thinking
right after that call in `seq` order (unmatched thinking by its own `ts`, never dropped); the answer last, only once the
run has settled. `STEP_KINDS` names the seven kinds.

**How the two sides are held to the same account.** `deploy/wire-contract.py` drives one canonical two-leg turn through
the real event sink and writes `frontend/tests/fixtures/wire/turn-trace.json` (the live frames and the stored trace side
by side). `tests/loop/test_trace.py` fails when that file is not what the generator writes today and checks the halves
agree field for field; `frontend/tests/tracesteps.test.ts` holds the client's reducer to the same fixture.
`tests/contract/test_wire_contract.py` is the boundary: no frontend import reaches outside `frontend/`, the turn-frame
names and revision kinds agree on both sides, every emitted key is declared on its wire type, and `wire.ts`,
`contract_versions()`, `/health` and `hello` agree.

**To add a field:** add it to the Python producer, add it (optional) to the matching type in `wire.ts`, leave every
`*_CONTRACT` number alone, and run `tests/contract/test_wire_contract.py`. **To add a shape:** give it a version constant
beside its producer, add it to `contract_versions()` and to `wire.ts`'s `CONTRACT`, and add the agreement assertions to
`tests/contract/test_wire_contract.py` and the fixture generator if the shape can be part of a trace or a turn.

**How a new channel consumes it:** read `GET /health` for the `contract` numbers and refuse to start if any is higher
than it knows; follow `POST /sessions/{id}/chat` for a turn it starts or `GET /runs/{trace_id}/stream` for one in flight;
call `GET /runs/{trace_id}/trace` for a finished turn's steps. No other route is needed. A task's report arrives later as
a thread row with `kind: "subagent"` carrying the task's trace (`GET /runs/{trace_id}/subagents` gives the tree,
optionally). `POST /sessions/{id}/compact` (optional body `{instructions}`, at most 1,000 characters, the focus of the
one summary request, never stored as the owner's words) writes a thread row with `kind: "compaction"` on a real shrink
(`content` the summary, `compaction_boundary_id` the last message covered) and answers
`{compacted, before, after, trigger: "manual", message_id?, reason?}` with no turn frame. A run's own summary pass leaves
the same row after the answer, once. It refuses 409 `{"error": "busy"}` while a run of the conversation is going or
parked (`core/sessions/store.is_busy`, reading `core/runs/cancel.py`'s `UNSETTLED`/`PARKED`): a resume rewrites its pause
bubble in place, and a summary underneath could bury it. The receipt's "Context n%" reads each model call's
`timings.context_window`, or says the tokens read when `timings.context_assumed` is `true`.

**Citations, and the one read that binds them.** The loop hands the model `[Source n]` as the first line of each tool
result that worked (`core/agent/citations.py`) and stores `n` beside that call's output (migration 123); an answer marks a
claim `[n]`. A channel binds a mark through `GET /runs/{trace_id}/sources` (`core/views/reads/citations.py`):
`{trace_id, sources: [{n, span_id, plugin, tool, about, says, truncated}]}`. They are stored, not recounted from `events`,
because the audit fold rewrites rows under a span id a local server reuses. A mark not in that list is text. The number
is never read out of a tool result (a stranger's text; the loop defuses look-alikes, best effort). It is a read beside
the trace, so `TRACE_CONTRACT` does not move.

**The pause, as a turn state.** A `done` frame whose `status` is `needs_approval` or `needs_spec` PARKS the run, and
`Turn.state` reads `"paused"` for exactly those two (`chatframes.ts`'s `PARKED_STATUSES`); `needs_key`/`needs_you` park a
conversation too (`core/runs/inflight.PAUSED_STATUSES`) but have no in-thread resume. A paused turn wears the amber
`--signal`, never `--stop`, and offers no Retry, which would start a second run under a card still waiting.

**A card's face is four server lines**, `Approval.lines` (`core/security/cardlines.py`), never filled from `reason`.

**A failed tool call says why, as a value.** A `tool_call` span and its stored step carry `status: "error"` and `reason`,
one of `core/runs/record.TOOL_FAILURES` (`exception`, `timeout`, `http_error`, `not_run`, `search_refused`,
`malformed_call`), beside `says`, the sentence the model read; a call that worked has no `reason` key. Stored, it is
`tool_outputs.reason` (migration 096). A search that found nothing is `ok`. A leg that DIES publishes `done` with
`status: "error"`, a sentence in `output`, and `reason` `model_unavailable`, `crash` or `room_unreachable`, beside the raw
`error`. A stream that drops after the room took the turn is not a death: the door waits for the row the room settles
(`relay._reconcile`, `from_store: true`).

**A plugin call names the hosts its room could reach, as a value.** A `tool_call` span, its stored step and the session's
`work` line carry `hosts`: the hostnames of the spec the room that took the call was started from, `[]` for a room with
no network, and no key on a built-in tool, a call no room took, or a row older than migration 122. Stored as
`tool_outputs.hosts`, so a later update or removal does not change what a past call could reach. It is where the call
COULD have gone, not what it sent. The receipt (`surfaces/chat/receiptFacts.ts`) reads a non-empty list as "Left", `[]`
as "Stayed", a `web_fetch` or `web_search` that ran as "Left: web", and a plugin call with no `hosts` as "hosts not
recorded", never Stayed. The `work` line also carries `status`, so a reloaded turn tells a held call from a refusal.

**A `done` frame's `approvals` is the live span only, and `message_id` follows the leg.** Withdrawing what a run has moved
past (`core/security/supersede.withdraw_superseded`) happens before `approvals` is built, so it lists only the card the
run waits on (`supersede.live_span`). On a fresh turn `message_id` is the new answer row (`core/api/v1/chat.py`); on a
resume it is the pause bubble, because the answer is written into that row in place (`sessions.answer_in_place`).

**A tap that resumes a run is answered when its leg is TAKEN UP, not when the leg ends.** `POST /approvals/{id}/decide`
records the decision, starts the leg and answers 200 `{resumed: true, status: "running", trace_id, ...}` with no `output`
(a leg can outlast the browser's 20 s request). The leg's ending is the run's stream, and the leg writes its own answer
into the conversation (the relay's `finish`). A resume that cannot START is 200 `{ok: false, status: "failed", resumed:
false}`, the decision recorded and the run still paused. A leg that dies later ends the stream on `reason: "crash"` and
says so on the run row and the pause bubble. A second POST on a decided card is 409 `that approval is not pending` and
starts nothing. A client whose POST got no answer reads the card back (`GET /approvals/{id}`) and offers the verbs again
only while it is pending (`kernel/lib/decideread.ts`). A stream that ended without the new leg's `resumed` frame is
followed again once the POST answers `resumed: true` (`followResumedLeg` in `kernel/lib/runfollow.ts`); `watch()` leaves
a run `resume()` is following to it, or the run would be drawn twice.

**Deciding a card: four shapes for "the tap did not do what it asked".**

- 200 `{resumed: false, status: "withdrawn", reason, note}`, no `decision` key: the run had moved past the card.
- 200 `{decision, resumed: false, status: "running", note}`: the tap lost the race to another tap's leg already resuming.
- 409 `{"error": "expired"}`: the card was already closed, aged past `EXPIRE_AFTER_MS` or withdrawn; both write
  `decision: "expired"` (`core/security/approval_queue.expire_stale`, `supersede.withdraw_superseded`), and
  `decided_via` (`"expired"` or `"withdrawn"`) says which.
- 409 `{"error": "not_paused"}`: the run behind the card has not parked yet. Unlike the other three it decides nothing
  (checked before `approvals_store.decide()`), so the card stays live and the client retries.

An EXECUTED grant (`TASK:run`, `PROVIDER:endpoint`, `PLUGIN:install`, `PLUGIN:update`) also answers `resumed: false`, on
its own success, and is none of these; `ApprovalCard.tsx`'s `DEAD_STATUSES` lists the statuses that mean the first three.

**An install card's tap.** On a `PLUGIN:install` card the decide body may add
`postures: {tool: {posture: "allow"|"ask"|"off", confirm?: bool}}` for the tools the owner changed; on any other card, or
a deny, it is 400 `bad_postures` and decides nothing. An Allow on a tool that is not a plain read is held at its card
position unless `confirm` says the warning was seen; a tool the server never listed refuses the install. The tap answers
`status: "installed"` or `"failed"` with the sentence in `output`, and on success `connect`: one
`{name, service, scopes, url?, says?, expires_in_s?}` consent flow per `oauth` secret the vault did not hold.

**The plugin and vault routes.** No answer carries a secret value.

- `POST /plugins/{name}/connect {secret?, level? | add?}` starts the same flow and answers `{name, url, expires_in_s}`.
  `level` is an `id` of `GET /plugins/{name}`'s `services[].levels` (`400 no_such_level`); `add` is scopes of the card on
  top of what is granted (`409 not_connected|already_granted`, `400 bad_add|scopes_beyond_card`); both is
  `400 one_of_level_or_add`; neither asks for the whole card. A link asking Google for scopes other than the card's is
  withheld (`502 link_differs`, or `says` on the decide arm). The level picker is on the plugin page alone.
- A grant short of the card says `Limited: <provider> did not grant ...` in `limited.says`, unless hostd's record of what
  was asked (`asked` beside `scopes`) is exactly a level the page offered and all of it was granted: then
  `<level> only (your choice)`.
- `POST /plugins/{name}/secrets {name, value}` types a `token` secret the sealed spec declares and answers
  `{name, held: true}` (`404 no_such_plugin|no_such_secret`, `409 plugin_off|not_a_typed_secret`,
  `400 bad_secret|bad_value`, `503 hostd_unreachable`, `502 vault_answer`).
- `PUT /vault/{kind}/{name} {value}` replaces and `DELETE /vault/{kind}/{name}` forgets a `secret` or `api_key` entry,
  answering hostd's `{id, kind, service, held, version|forgotten}`.
- `GET /plugins/{name}/removal` answers `{name, blocked, goes, stays}`; `DELETE /plugins/{name}` answers
  `{removed, name, goes, stays, left}` or `409 call_running`, `503 rooms_unreachable`, `404 no_such_plugin`.

**The decision itself rides the wire twice, as the same six fields.** Stored, on the paused `tool_call` step:
`approval_id, decision, decided_at, decided_by, decided_via, scope`, joined from `approvals` by span in
`reads/trace.py::steps_of` once decided. Live, on the `resumed` frame (`frames.resumed_frame`, read back by
`replay.latest_decision` when a reopen lifts a decided pause). A deny that closes the run publishes no frame, so the decide
response carries `decided_at, decided_via, scope` and the paused call's `span_id` on every shape this tap decided, and
none of them on `withdrawn` or the 409s.

**The critic's opinion annotates and has no authority.** `core/security/critic.py` writes `critic_verdict` (`"concur"`,
`"challenge"`, `"unavailable"`, or `"unreviewed"` when `CRITIC_WALL_S` runs out) on the approval row; `wire.ts`'s
`Approval` carries it and a card draws it as the reviewer's note. A card holds for a person whatever verdict it carries.

## Today

A page the product wrote (`surfaces/today/`) from reads that exist: the date, a greeting by the hour and a one-sentence
lede; the **ask box** (`kernel/ui/AskBox.tsx`), which opens a new chat and sends the words as a typed message (router
state `{ send }`, read once by `chat/useSeededDraft.ts`; never the URL); **Needs you**, one row per waiting card
(`/approvals`) and per plugin in `needs_secret` (`/plugins`, opening `/vault`), each in the one amber; and a **quiet
line**: how many things left this machine today (allowed gateway calls since the owner's midnight whose host is off
this machine's network) and what the day cost. A row leads to a card and decides nothing. Each read is its own resource,
so a failed read says so in its place while the rest draw. Every string and number is in `words.ts` or comes from a read
(a census test over the folder).

## Background tasks

A turn can start tasks that run while the conversation carries on (`core/agent/subagents/tasks.py`). What the owner sees
is derived from the rows and the trace, not kept beside them.

- **Helper lines** (`surfaces/chat/Helpers.tsx`): a task is one quiet line under the answer that started it (name, state,
  steps, time); a tap opens its brief, transcript, approvals and Stop. Its report and cards are not chat messages: the
  parent answers once, and a card it raises is in the approval sheet. An answer rewritten after a report takes the old
  one's place under "Updated with task results".
- **Watch** (`Watch.tsx`, `WatchDetail.tsx`): opt-in under a turn that started tasks. The tree is one read,
  `GET /runs/{id}/subagents`, asked again when the `runs` or `approvals` revision moves; nothing polls. Each node is a
  button whose accessible name says its state in words, so colour is never the only signal; a node opens the task as
  asked, its thinking, each tool call and how it was decided, its model and why, its spend, and Stop
  (`POST /runs/{id}/cancel`). The status words are one table (`subagentwords.ts`).
- **Notifications** (`notify.ts`): a browser `Notification` when a task's row lands while the tab is hidden and the owner
  said yes; the server has no push channel. Permission is asked only from a click. The notice names the task and what it
  needs, never what it found, because a lock screen shows it.
- **Models** (`/models`, a page of Settings): providers and their models, and the roles from `GET /models/roles`: Chat (a
  default and backups), Background tasks (`models.background`; empty rides the chat chain, and the task's node says
  which and why), Page reader (`core/tools/rolelevers.py`), Utility, Summariser and the reviewer's model. A light task
  that sticks is retried once on the chat chain. Forgetting a provider asks in place
  (`surfaces/models/ProviderSheet.tsx`). `GET /models/resolved` is the read-only role table
  (`core/settings/roletable.py`); `GET /reviewer/shadow` is the reviewer's shadow count, which nothing acts on.
- **No web card.** A task's searches and plain reads pass as the conversation's do, and what it sends is checked for
  private data (`gateway/internal/policy/subagents.go`). Every card a task raises is labelled "Background · <title>".

## Brand, colour and motion

- **The mark is the Window**: a rounded square with one lit pane, in four states (rest, thinking, waiting in amber,
  stopped). It is the rail's mark, the favicon and app icons (`core/ui/static/brand/`), and every loading state
  (`kernel/ui/Mark.tsx`; `tests/contract/test_favicon_is_the_logo.py`). The wordmark is "OpenAssist" in the system font.
- **Icons** are one hand-drawn set in `kernel/ui/Icon.tsx`: a 24 grid, stroke 1.7, round caps, no fills, colour only from
  `currentColor`; a thing carries one solid dot, an action does not.
- **Colour means one thing each:** `--here` green only "stayed on your machine"; `--stop` only refused, failed or expired;
  amber only waiting on the owner; `--sent` only what left the machine; `--brand` blue action and running work. Meters are
  neutral.
- **Motion means something happened.** No idle or ambient motion; one easing; every duration is 0 under reduced motion.
- **The Grounds** (`surfaces/grounds/`, the Map) draws the same facts as a picture: your machine as a plate, the
  sentinel's gate in a wall, the rooms behind it, one figure per open run at its last step, amber at the gate while a card
  waits. It reads existing routes only. Empty states use the same drawing (`kernel/ui/Illustration.tsx`).

## Known gaps

- "Runs on" belongs on each Tasks job card.
- The visual baseline for UI diffing is stale.
- A surface should be able to contribute a panel, not only a whole screen.
- One UI flow test is flaky: words typed while it is working.

## How to prove it works

```
make serve        # the web surface, foreground — the proof is looking at it
```

## What holds the UI to the server

`tests/contract` holds only what crosses a language boundary: the wire (`test_wire_contract.py`), the stream's frame
vocabulary (`test_stream_frame_lockstep.py`), the route table the views call (`test_ui_contract.py`), the built bundle
against the shell that serves it (`test_frontend_bundle.py`) and the lockstep fixtures. HTTP checks on the shell and the
static mount are in `tests/api`. Look and layout are `frontend/tests` (vitest), ESLint and `tsc`; the markdown renderer's
XSS table is `frontend/tests/markdown-xss.test.tsx`. The architecture walls are ESLint rules in
`frontend/eslint.config.js`, each planted and shown to fail by `frontend/tests/eslint-walls.test.ts`: the three rings
(`contract/` imports nothing, `kernel/` never imports a surface, a surface never imports another; a type may cross), no
raw `fetch` or `EventSource` outside `kernel/lib/api.ts`, and no `setInterval`. The client-error beacon's per-page cap is
`frontend/tests/client-error-cap.test.ts`.
