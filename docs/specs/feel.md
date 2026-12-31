# Feel: the nightly digest and the living mark

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

Agreed before code (#78): a digest of what memory did overnight and a mark that says what is happening now.

**Owns:** the digest read and its two acts, the mark's state machine and "now" line, the three-layer tap
**Does not own:** memory writes (5 · Memory), the cards and the gate (3 · Gateway), the tray's rows (6 · Interface)
**Contracts:** none of its own.

## The problem

Memory works at night and says so nowhere you look: Today showed "4 memory changes", three taps from the lines and with
no way to say one is wrong. And you cannot glance at what the assistant is doing: the mark has four states and the chat
reads "Using tools · 2 so far · read_file".

**Not goals:** memory that keeps itself (#103: expiry, auto-replace, rollover), the morning brief (#106), push, a
character or a name.

## Decisions (2026-12-30)

1. **Digest:** a card on Today, built from the night's memory changes. At most 5 lines, each with
   Undo and "That's wrong". No card on a quiet night.
2. **Mark states:** rest, heard, thinking, working, waiting, done, noted, stopped, offline.
3. **"Now" line:** one line, from stream frames.
4. **Tap:** three layers: now, this turn's steps, the full log in Activity.
5. **Reduced motion:** each state keeps a still pose.
6. **Verbs:** each tool gets a plain-words verb from its connector spec.
7. **Words:** Connectors, Activity, Accounts.
8. **Phone:** tabs Today, Chat, Activity, Memory, More; the mark works there too.
9. **Approvals:** send tools always ask, Allow once only (#123). "Waiting" is how a pending card shows on the mark.

The choices this spec makes beyond those are marked **(here)**; all were accepted as written on 2026-12-30.

## The digest

### What a line is

The night is `slept.night` (`core/views/reads/slept.py`): the owner's local 22:00 to 07:00, the most recent one that
has begun. A line is one claim memory changed in that window. `curate` ships at 03:00 on `tz: "owner"`, so its run is
always inside it.

| Kind | Reads | Built from |
|---|---|---|
| Learned | "Learned: Theo starts at the library on Monday." | a `promoted`, `person-file` or `area-file` decision of the clock's `curate` run (`memory_decisions`); an `area-rewrite` that did not replace exactly one line; a claim an `assistant` or `system` trace added (`added` of a `GET /memory/changes` row) |
| Updated | "Updated: dentist is Thursday 14:00 (was Tuesday 10:00)." | a `struck` decision whose reason names its superseding day claim (`superseded by <day note>, claim <id>`), paired with the run's one `promoted` claim built on that id (`built on <id>` in its source); a merge: the `consolidated` decisions of one write, `was` its inputs; an `area-rewrite` that replaced one line, `was` that line, struck in the area note |
| Let go | "Let go: “quotes due Friday”." | a `struck` decision left unpaired; a `consolidated` strike alone in its write; a claim an `assistant` or `system` trace removed |
| Didn't finish | "Last night's memory pass stopped: *its sentence*." | the clock's `curate` run in the window whose status is not `ok` (`run_sentence`); no buttons, nothing to undo |

**Pairing is recorded (here).** Curate's supersede and promote lists are separate and its strike names only the day
note, so shared words cannot pair them. The supersede reason gains the day claim's id; no id, or not exactly one
promotion built on it, gives a Let go beside a Learned. A `person-file` copy is its own Learned line.

**Left out:** the owner's own writes (`by: you`), a run started by hand (`BY_HAND_SOURCE`: previewed and confirmed), a strike that follows the owner's own forget (`struck in <day note>`) or drops a repeated pin
(`REPEAT_PIN`), a trace already reverted, `dropped-*` and `echo` decisions (nothing landed), source files.

**Held lines** (`pending-head`) are not lines **(here)**: they ask for a yes, which neither button gives. A footer says
"2 changes wait for your yes", linking Memory › Suggestions, and counts the claims that page draws a Keep for. A held
supersede reads "Replace “old” with “new”?": Keep strikes the old line, Discard keeps it, and a second hold of the
claim replaces the waiting line.

**Footer (here):** "Last 7 days: 9 learned, 1 marked wrong": the Learned and Updated lines of the last seven nights,
whoever made them, and the "That's wrong" acts on any line. Drawn only when something was learned.

### Ranking and the cap

1. One line of each kind present, in the order Didn't finish, Updated, Let go, Learned: a change to what it already
   knew is riskier than a new fact.
2. Then the rest by kind, then place (`MEMORY.md`, then `people/`, then areas, then day notes), then newest first.
3. Cut at 5. `more` counts the rest; the card says "3 more in Memory › Changes".

### The quiet-night rule

No line, no card. The quiet line's "N memory changes" fact shows only on a quiet night **(here)**. A failed read shows `Failed` in the card's place, never silence.

The card shows from the night's first line until the next night begins at 22:00. A close (×) hides the lines it saw in
this browser (`localStorage`, keyed by the night's `from_ms` and the newest line's id) **(here)**: a later line reopens it.

### Undo and "That's wrong"

Both act on one claim (the per-write revert refuses all but a run's newest write) as the owner under one `trace_id`,
which `POST /memory/changes/{trace_id}/revert` undoes whole, as every claim verb is (`core/api/v1/claims.py`).

| Kind | Undo | That's wrong |
|---|---|---|
| Learned | strike the copy the night made, and what was built on it (`ForgetClaim`), reason `forgotten by the owner: undone`. The day note keeps the remark; curate never promotes it again (its `forgotten` rule) | the same strike, reason `…: wrong`, plus its origin line in the day note, matched as curate matches (`containment` ≥ `ECHO_AT`); the answer carries `remains` |
| Updated | put back every old line (each input of a merge) with its own source and strike the new copy, reason `…: undone`, in one `folder.write` | as Undo, struck `…: wrong`, with the new copy's day origin (a merge has none) |
| Let go | put the line back | put the line back; the write's actor is `owner:digest:wrong` |

**The reasons.** Both start `forgotten by the owner`, so `fate.of` reads them `GONE` (never history) and
`changes._owner_sentence` says "You removed a fact" with no new code. `agreement._reason` already sorts `wrong` into
`struck.wrong`; `undone` reads `unstated`. Agreement gains one figure: `restored`, the curator's strikes the owner put
back, split `wrong` and `undone` by actor.

**Idempotent.** The second press finds the claim in the asked state and answers 200 with `trace_id: null`, writing
nothing. "Already back" is a live line with the same normalised words in the same note.

**When the fact changed since.** If the owner or a later run edited, moved or struck the claim since the night, the
act writes nothing and answers 409 `changed`; the line then reads "Changed since: open in Memory". Each write carries `expect` (the note's sha); a lost race re-locates once, then 409. A
restore into a full `MEMORY.md` answers 409 `no_room`, as the claim verbs do.

**After an act** the line shows what happened ("Undone", "Marked wrong", "Back in memory") and, for this page's life,
"Undo that" (the trace revert). After a reload it shows its state alone; Memory › Changes keeps the act's Undo.

A line's state on read compares the claim now with how the night left it: `open` (unchanged, so a Let go is still
struck; both buttons), `undone`, `wrong` (from the strike's reason), `restored` (let go, live again), `changed`
(anything else). A changed line still counts towards the 5.

### Retention

Built **on read** by `core.views.reads.digest`: no job, no table. It reads one night of `runs`, `memory_decisions` and
`memory_writes`, and the claims index for each line's state; those rows keep 90 days (`DECISION_RETENTION_DAYS`,
`write_audit.RETENTION_DAYS`). The footer is cached by (night, `memory` revision).

### On the page

`surfaces/today/DigestCard.tsx` (new), titled "What I learned, what I let go", below Needs you and above While you
slept, one column at every width. Each line: the kind word, the claim (`Shown`), `was` when there is one, then
**Undo** and **That's wrong**, whose accessible names carry the claim ("Undo: learned Theo starts at the library…").
Every string is in `words.ts` (the census test).

## The mark

### States

| State | Enters on | Look (motion) | Still pose (reduced motion) | Leaves |
|---|---|---|---|---|
| rest | nothing below holds | pane lower right, brand blue | same | any event |
| heard | `accepted` of a turn this tab sent | pane pops once, 240 ms | pane lower right, drawn a size larger | after 600 ms, to the turn's next state |
| thinking | `routed`, `delta`, a `model_call` or `thinking` span, `waiting`, `compacting`, `queued`, `steer_taken`; a working tray row with no frames here (another tab, a task) | the pane walks, as today | pane upper left (today's still) | a tool frame, `done` |
| working | `tool_started`, `tool_progress`, `finishing` | the pane steps one quarter per tool call, still between | pane upper right | `tool_settled` or the tool `span`: back to thinking |
| waiting | `done{needs_approval\|needs_spec}`; a pending card in the needs-you provider's `/approvals` read (`needsyou.tsx`), not one held for Undo | amber, one nudge on arrival, then still | amber pane lower right | no pending card |
| done | `done{ok*}` of a turn this tab watched; a tray row moving to Done | one blink of the pane in brand blue **(here: green means only "stayed on your machine")** | frame drawn in brand | 1.2 s, to rest |
| noted | a `memory_write` tool span with `status: ok`; the `memory` revision moving when the newest `GET /memory/changes` row is not the owner's | an outline square in the upper-left pane, fading | the outline square, held | 1.6 s, to the state below it |
| stopped | `done{cancelled}`, `routed{allowed: false}`, `done` failed or `error` | the red square with a bar | same | 4 s, to rest |
| offline | `shownLink(...).state === "down"`, after its `QUIET_MS` grace (`frontend/src/kernel/lib/stream.tsx`) | dashed frame, grey pane | same | the shown link is not `down` (`live`, or `degraded` after a 429) |

`degraded` is not offline: the fallback may be delivering everything. Held plans, paused denials and connectors
waiting on a token or folder count in Needs you but have no card, so they leave the mark alone **(here)**; layer 2
lists them.

**Priority** when several hold: offline, waiting, stopped, working, thinking, heard, noted, done, rest. Several runs:
the highest state wins, and the line names the run that set it, with "+1 more".

**Dwell.** Every state shows at least 600 ms, so a 50 ms tool call is still one beat. Offline, waiting and stopped
never wait out a dwell. Under reduced motion the dwells hold; only the movement goes.

**No state outlives its source.** Thinking and working end when this tab has no turn in flight (`turnsInFlight`) and
the tray's reads list nothing working: the same `ENDED_SETTLE_MS` re-reads `Tray.tsx` does. Built-in upkeep jobs keep their tray
row and leave the mark alone **(here)**; `GET /schedule` marks
them `builtin: true`.

`kernel/lib/markstate.ts` (new) is a pure reducer: a frame or event and the clock in, a state out. `applyFrame`
(`chatframes.ts`) stays the one place frames become a turn.

### The "now" line

| State | Says | From |
|---|---|---|
| heard | "Got it" | `accepted` |
| thinking | the server's `says`, else the rate-limit wait, else "Tidying the earlier messages", else "Writing the answer", else "Thinking"; for a run with no frames here, "Working on: *title*" | `busyWith`, `waitingFor`, `compacting`, an answer `delta`; the tray row |
| working | "*verb* · 2 so far" (the count from the second call) | `doing` on `tool_started`; the calls ended, `callsOf`, as the chat counts |
| waiting | "Waiting for you: *card title*" | `askTitle` (`frontend/src/kernel/lib/askTitle.ts`) of the oldest pending card |
| done | "Done: *first line of the ask*" | the turn's prompt |
| noted | "Noted: “*claim*”" | `savedWords` (`frontend/src/surfaces/chat/MemorySaved.tsx`) |
| stopped | "Stopped", "Refused: *reason*" or "Didn't finish" | `done.status`, `routed.reason` |
| offline | "Can't reach your OpenAssist" | the link's `reason`, as its title |
| rest | nothing | |

One line, cut with an ellipsis. Tool names, card titles and claims are untrusted and drawn through `Shown`.
`kernel/lib/nowline.ts` (new) is one pure function over the turn store, the tray rows, the pending cards and the link.

**The mark decides nothing.** Waiting links to the card; no Allow or Deny is drawn in the mark, the pill or the panel
(#123).

### Verbs

| Order | Source | Example |
|---|---|---|
| 1 | a `verbs` map on the connector's checked-list entry (`config/plugins/checked/`), beside `notes` | `"search_gmail_messages": "Searching your mail"` |
| 2 | a `doing` word on each built-in in `BUILTINS` (`frontend/src/kernel/lib/builtins.ts`), beside `ask` | `web_fetch`: "Reading a web page" |
| 3 | "Using *Connector title*" (`plugin_title`) | "Using GitHub" |
| 4 | the tool's bare name, in mono | `read_file` |

**Checked list only (here).** Its words are reviewed text: a connector off the
checked list gets row 3. `block.parse_entry` checks `verbs` as it checks `notes`: a tool the block names, 3 to 40
characters of letters, digits, spaces, hyphens and apostrophes, a capital first, the first word ending "-ing", and no
reading word (Reading, Searching, Looking, Checking, Listing, Finding) for a tool not sealed to `read` (no direction counts as a write).

**Resolved on the server.** `tool_started` and every tool `span` gain an optional `doing` (rows 1 and 3), live and on
the stored trace, read from the checked list and never stored; `TURN_CONTRACT` is unchanged. The browser adds rows 2 and 4. The chat's live line uses the
same words: "Reading a web page · 2 so far".

### The three-layer tap

| Layer | Where | Shows |
|---|---|---|
| 1 · Now | the pill in the rail's foot; the phone's top bar | the mark and the now line; always drawn, rest included **(here: replaces "quiet at rest" in `Tray.tsx`)** |
| 2 · This turn | the panel the tap opens (`TrayDialog.tsx`, titled "Now") | the now line whole, and what it waits for with "Open the card"; then this turn's steps as plain sentences, each with the gate's word (Allowed, Asked you, Refused, Failed), from `callsOf`; then the existing Needs you, Working, Done groups |
| 3 · The full log | a step's tap | the run's trace page (`/chat/run/<trace_id>`, `RunOpened.tsx`) at that step (`?span=<span_id>`, new); the sentinel's exact record |

"This turn" is the run that set the mark's state; with none, this tab's last finished turn for 10 minutes; then
none, and layer 2 opens on the groups. Steps of a run with no live frames here are read from `GET /runs/{id}/trace`.

### Accessibility

- **Reduced motion:** the still poses above, from `prefers-reduced-motion` or the motion setting (`index.css`). Every state differs by pose and colour, never by motion alone.
- **Names:** the mark's accessible name is "OpenAssist: *state*, *now line*"; at rest "OpenAssist: nothing running".
- **One polite live region**, visually hidden, beside the mark. It speaks only on entering waiting, done, stopped,
  offline, and on coming back online; never a thought, a tool beat or a note. At most one message per 10 s, except
  waiting and offline. On the Chat page of the turn it is watching, only waiting and offline: the thread has its own.
- **Contrast:** the now line is `--fg-dim` or stronger, 4.5:1 on the bar and the rail; the amber and grey panes 3:1
  against the frame's surface, in both themes.
- **Touch:** the phone's button stays a 44 px box.

### On the phone

The top bar's button (`#tray-bar-mount`, `PhoneBars.tsx`) holds the 16 px mark and the now line, up to half the bar's
width. A tap opens layer 2 as the sheet above the tab bar (tabs in `TAB_SLOTS`). The layout is the breakpoint
alone; the one-code-path test holds. Offline is the same dashed mark.

## API and data

`GET /today/digest?tz=owner` (`core/api/v1/today.py`):

```json
{"night": {"from_ms": 1798581600000, "to_ms": 1798614000000, "newest": "dg_3f9a1c0e7b2d4a61"},
 "lines": [{"id": "dg_3f9a1c0e7b2d4a61", "kind": "updated", "text": "Mara's dentist is Thursday 14:00",
            "was": "Mara's dentist is Tuesday 10:00", "where": "MEMORY.md", "by": "curator",
            "run": "<trace_id>", "claim_id": "<16 hex>", "state": "open"}],
 "more": 0, "held": 2, "agreement": {"days": 7, "learned": 9, "wrong": 1}}
```

`kind` is `learned`, `updated`, `let_go` or `stopped`; `state` is `open`, `undone`, `wrong`, `restored` or
`changed`; `claim_id` (it names the note) is null for a `stopped` line. `id` hashes run, kind
and `claim_id`, stable across reads: a promotion and its `person-file` copy differ. No lines is a quiet night.

`POST /today/digest/act` `{"line": "<id>", "act": "undo" | "wrong"}`, guarded as every write is. It answers
`{"line": <the line as it now stands>, "trace_id": "<id>" | null}`; with `act: wrong`, `remains` too. 404 for a line
the night does not have, 409 `changed`.

Also: `doing` on `tool_started` and tool `span` frames; `builtin` on schedule occurrences; `verbs` on the checked-list
entry and its schema (owned by [Connectors](plugins.md)); a `why` argument on `forget_claim`; a restore verb in
`claim_actions.py`; `restored` in agreement; the day claim's id in curate's supersede reason; the provider's cards.
**No new table.**

## Adopt before build

| Part | Adopts | Not built |
|---|---|---|
| The night | `slept.night`, `NIGHT_FROM`, `NIGHT_TO` | a second window |
| Lines | `memory_changes`, `decisions_of`, `reverted_of`, `change_by` (`core/views/reads/memory.py`) | a digest table or job |
| Pairing | `built on` (`claimedit.derived_source`), `claimid` | a text matcher |
| Undo, wrong | `ForgetClaim`, `claimedit.strike`, `revert_trace`, `remains`; `containment`, `ECHO_AT` | a file revert per line |
| Reasons | `fate.of`, `agreement._reason`, `changes._owner_sentence` (`core/memory/domain/`) | new reason parsers |
| Quality | the lines themselves | a judge |
| Mark | `Mark.tsx`, the `oa-mark` styles, `ThinkingMark` | a second icon |
| Frames | `applyFrame`, `TurnStore`, `useStream`, `shownLink` | a second socket or a poll |
| Rows | `openRows`, `tallies`, `doneRows` (`frontend/src/kernel/lib/trayitems.ts`) | a second runs read |
| Steps | `callsOf` and the gate's words in `Steps.tsx` | a step list of its own |
| Words | `BUILTINS`, `askTitle`, `savedWords`, `plugin_title`, `Shown` | a vocabulary file |
| Layer 3 | `RunOpened.tsx` | a log page |

## Done when

Backend (pytest):

- [ ] `test_digest.py` in `tests/reads/`: a night of curate decisions gives each kind's line; owner writes, a by-hand
  run, a reverted trace and dropped decisions give none; a run at 21:59 is out and one at 22:00 in, in two zones; 9
  changes give 5 lines with one of each kind present and `more: 4`; a failed run gives a `stopped` line; a quiet night
  gives `lines: []`; `held` counts only the holds a Keep answers. A strike pairs only with the promotion built on its day claim
  (control: a second promotion sharing its words stays Learned); a strike with no id is a Let go; a three-line merge is
  one Updated; a promotion and its `person-file` copy get distinct ids; an untouched Let go reads `open`.
- [ ] Curate's supersede reason names the day claim's id, and `fate.of` still reads it superseded (`tests/memory/`).
- [ ] `test_digest_act.py` in `tests/api/`: each kind's Undo and wrong write what the table says; a merge's Undo puts
  back every input with its source in one write; acting on a promotion leaves its `person-file` copy; wrong strikes
  the day origin and agreement counts `wrong` 1 (control: Undo counts `unstated`); a second press writes nothing; a
  claim edited since answers 409; a restore into a full `MEMORY.md` answers 409 `no_room`; reverting the act's trace
  restores the night's state; an unguarded call is refused.
- [ ] `fate.of` reads both new reasons `GONE`; the Changes sentence is "You removed a fact".
- [ ] `block.parse_entry`: a verb for an unnamed tool, a reading verb on a send tool, and a 41-character verb are
  refused; a good one passes (`tests/plugins/`).
- [ ] A checked tool's `tool_started` and live and stored `span` carry the same `doing`; an unlisted connector's say
  "Using *Title*"; a built-in's carry none.

Frontend (vitest):

- [ ] `markstate`: the table's frame sequences give its states; a 50 ms tool call shows working for 600 ms; done,
  noted and stopped return at 1.2, 1.6 and 4 s; waiting beats working, offline beats all; degraded is not offline, and
  down to degraded leaves it; no run in flight and no working row gives rest; a built-in job, the owner's own memory
  write, a held plan or a connector waiting on a token move nothing.
- [ ] `nowline`: each state's words; the first call shows its verb alone, the third "· 2 so far"; the verb order 1 to
  4; a tool name with markup is drawn as text.
- [ ] `mark.test.tsx`: nine states, nine names and nine distinct still poses with no animation under reduced motion.
- [ ] `tray.test.tsx`: the pill draws at rest with no count; the tap shows the steps with the gate's words; a step
  links to `/chat/run/<trace>?span=`; a waiting state has a link to the card and no Allow or Deny control.
- [ ] The live region: ten tool frames speak nothing; waiting, done, stopped, offline and back online speak once each;
  on the watched chat only waiting and offline.
- [ ] Today: no card on a quiet night; at most 5 lines and the more link; each line's buttons are named with the claim;
  an act shows its outcome and "Undo that"; a 409 shows "Changed since"; a failed read shows `Failed`; the census holds.
- [ ] Contrast pairs in `theme-tokens.test.ts`, both themes.

Walks, recorded in the PR: a fresh install's first night on a phone and a desktop; Undo and That's wrong on a learned
line; the mark through each state on one real turn; offline by stopping the server.

## Out of scope

The Memory page as "What I know about you" · upkeep folded out of Tasks · connectors' example asks · the first-day
questions · push to the phone (phone phase 2) · an Upcoming list in layer 2 · a digest for any night but the last.
