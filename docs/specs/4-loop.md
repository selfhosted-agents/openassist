# 4 · Loop

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

How a goal becomes turns and tool calls without the context exploding. Terms: [glossary](../glossary.md).

**Owns:** `core/agent/loop/` — executors, run, runbus, route_gate, relay, resume, replay, hold,
mode, plan, outcome, opstatus, toolflag, presenter, progress, frames, contextpin,
nudge, nudge_receipt, reap, bootstrap. The router is `core/inference/router.py`; context,
compaction is `core/compaction/`, intent and persona are `core/agent/context/`; dial is a `core/config/routing` settings
lever; roles is `core/config/roles.py`; cancel is `core/runs/cancel.py`.
**Does not own:** which model answers (model lane), whether a call is allowed (gateway)
**Contracts:** none of its own

---

## Where it is now

Each message starts a turn. The loop works out what is being asked, picks the model (the one chosen
for this chat, else your default list in order; `core/inference/router.py`), adds the relevant memory
(`docs/specs/5-memory.md`, "The memory door"), and lets the model call tools until it answers or
reaches a limit. It can be
paused, resumed, replayed and cancelled.

**Compaction, the inline cap and the run budget** are one engine and one rule set: `docs/specs/compaction-v2.md`. In short: past 75% of the usable window, old tool results become stubs that `recall_output` reads back, and if that frees too little the history becomes one checkpoint plus the owner's own rows and a recent tail; a tool result over its cap is shown as a preview and a ref; a run's budget is in units (a cached read weighs a tenth), with a notice at 80% and one wrap-up call at 100%.

**One running turn per session, server-side.** Two questions 0.35 seconds apart run with zero
overlap; the second publishes `queued`.

### Steering and Stop

**A message sent while a run goes joins that run at its next boundary** (`run_inbox`, migration 142). The loop reads its inbox before each model call, before each tool call of a group and after a final answer. An unstarted read-only call still runs; an unstarted write is recorded "Not run: the user sent a new message before this step" (`core/agent/messages.py`) and the sentinel is never asked. A message never cuts a model stream, and budgets count from the latest one. The race is closed in SQLite: the door inserts only while the run is `running` with its inbox open, and the loop closes the inbox only when no row is untaken.

**One verb at the door.** `POST /sessions/{id}/chat` is the only route; its first frame is `steered`, `accepted`, or `queued` with `reason` `turn_in_front` or `agent_not_responding` (nothing reads the inbox; nothing is written). An edit, regenerate, accepted plan, narrowed tool set or other model is a turn of its own and waits.

**The owner's words come from the console.** It calls `/turns/say` before the inbox row is written; the sentinel refuses the agent's capability (401), a run with a parent or another session (400) and a run with no live turn (409). Only what the console took (`_TOOK`, `core/chat.py`) counts as owner words; a forged inbox row is text for the model (rt-40). A steered message is the owner's once (`gateway/internal/policy/steer_once.go`, the newest 65,536 kept), so a copy reads as unvouched.

**Every message ends somewhere.** Unread messages at a run's end start the next run, in order; a leg that cannot hand them on (a crash, the reaper, a resumed leg) marks each `not_delivered`, and the screen offers Send again.

**One transcript.** Each message a run appends is a `run_blocks` row (migration 141) in one sequence per conversation (`core/sessions/blocks.py`); a compaction is a `snapshot`, and a replay starts at the newest one on its branch. A result with no call is dropped and a call with no result gets one.

**Stop ends the run and what it started.** A watcher (`core/runs/stopwatch.py`, every 0.25 s) cuts commands (process group) and plugin rooms within a second. An approved call already begun finishes and is recorded (`finishing`); every other plugin call is cut and named as outcome unknown. The facts (`core/runs/stopfacts.py`) ride the `done` frame and the thread row. Interrupt is Stop plus the waiting message starting the next run ("Interrupted to read your message."); Esc presses the round control. Not cut: a command that started its own session (`setsid`, daemons), the gateway's fetches and searches, the threads of a parallel read group. The conversation lock is in process only.

Tests: `tests/runs/test_inbox.py`, `tests/agent/test_steering.py`, `tests/api/test_steer_door.py`, `tests/security/test_say_midrun.py`, `gateway/internal/server/turns_say_test.go`, `tests/agent/test_stop_reaches_tools.py`, `tests/runs/test_stopwatch.py`, `tests/sessions/test_blocks.py`, `tests/agent/test_transcript.py`, `frontend/tests/steer-*.test.tsx`.

### Background tasks

**A turn can start background tasks that run beside the conversation** (`core/agent/subagents/tasks.py`).
The `spawn` tool (`task`, `title`, `effort`, `web`) is offered to a conversation's own run at depth 0
and nothing else, and returns at once with the task's trace. Its refusals name what they measured:
`spawn-nested`, `spawn-limit` (`agent.max_spawned_tasks`, 4), `spawn-stopped`, `spawn-no-route`,
`spawn-invalid`, `spawn-failed` (settled `error`, reported once). The task gets every registry tool
but those `WITHHELD` keeps (`core/agent/subagents/_shared.py`: spawning, joining, every memory write and
task-making tool). It is an ordinary run with a parent link, inserted by compare-and-swap against a
parent still going, no deeper than `max_subagent_depth`, with no history (the brief, framed by
`BRIEF_FRAME`, is all it gets), never unattended, and with its own caps (`agent.max_task_tokens`,
`max_task_tool_calls`, `max_task_wall_clock_seconds`, `max_task_wait_seconds`; `request_for`). It
takes no turn of the conversation. A turn may wait for its tasks with `join` (a time limit, never on
a person; `core/agent/subagents/join.py`); a parent also hears they ended at its next step and in one
follow-up turn (`core/agent/subagents/followup.py`).

**Slots are room-wide and taken before the work starts.** `SubagentSlots` holds a task `queued` until
one of `subagents.slots` (capped by `max_subagent_slots`) is free, reading the stop every second, and
commits by compare-and-swap on `began_ms`, so a stop that lands first wins. A leg waiting out a rate
limit narrows the room to one task (`LegWaits`). A foreground run never takes a slot; a 429 anywhere
cools that model for everyone (`model_health`).

**The door writes the thread, one row per leg end.** The room never writes `messages`. The door
follows the task's trace (`follow_in_the_room`) and `deliver_leg` appends a `kind='subagent'` row: the
report cut at `REPORT_CAP_TOKENS` (full text in the trace), or a card bubble when the task parks.
Under the cut, a report lists the pages its task actually fetched (`core/agent/subagents/sources.py`,
twelve at most), never what its model says it read. Delivery waits while a foreground turn is
between question and answer (`foreground_busy`, bounded by `DEFER_CAP_S`) and is idempotent per
`(trace, resumed_count)`. Approving a task's card resumes it detached (`resume_in_the_background`).
The next turn is told what is still going after its question, never in the fixed prompt
(`background_line`).

**A stop, a delete and a restart each reach the task.** Stopping the turn stops its tasks
(`core/runs/cancel.py`), queued ones included; deleting the conversation does too. A restarted room
reaps its old tasks `abandoned` (`core/cell/app._sweep_this_role`); a restarted door re-attaches to
every task still queued or running and delivers every undelivered leg of the last day
(`on_door_boot`). Each task's shell starts in `/workspace/runs/<short id>`, a working directory, not
a wall: runs in the room can read each other's files, which is why a task writes nothing to memory
(`docs/security.md`, "The boundaries").

**Light work has a lever of its own.** A `spawn` may ask for `effort=light`;
`core/agent/subagents/route.resolve` answers the owner's `models.background` chain when set, else the chat
chain, and stores the reason in `runs.route_why`, which a resumed leg reads back (`role_of_run`). An
agent may not set the lever (`core/settings/selfmanage.py`).

**A light task that sticks is retried once, visibly, on the chat chain**
(`core/agent/subagents/escalate.should_escalate`, `core/agent/subagents/retry.escalate_if_stuck`): not when a tool
call in its last leg was denied, not when both chains start on the same model, and never for a
stopped turn, a deleted conversation, a turn at its spawn limit, or a task that is or was already a
retry (`runs.escalated_from`, migration 093). The report says `stuck: <reason> — retrying once on
your chat models`, or `stuck: <reason>` alone.

### Session posture

The sentinel keeps a posture per chat, not only per turn: the turn-begin call carries the
`session_id`, and what any turn read (internet content, memory, which plugins answered) is recorded
under the key `session:<id>` as well as under the turn's trace (`gateway/internal/policy/taint_session.go`).
The session key has no expiry: it holds until the chat is deleted or the owner taps Start clean;
`TaintTTL` bounds only the per-trace entries. The turn-begin answer carries the posture the digest is
built under, and every `/authorize` answer carries the current one, which each memory tool call uses.
Once any turn of a chat has read outside text, every send or write in that chat asks until Start
clean. A forked chat starts under its parent's posture (`POST /posture/inherit`) and takes none of
its grants; if the sentinel does not confirm, no fork is made.

### Start clean

`POST /sessions/{id}/start-clean` (`core/api/v1/chat.py`) does two things, in this order:

1. It files a row recording the newest message in the chat; the model's history for the next turn
   begins after it (`core/sessions/clean.py`). The owner still sees every turn; the model does not.
2. It releases `session:<id>` at the sentinel's `/grants/release`, which drops the chat's posture
   and every "Allow in this chat" grant kept under that key.

If the release fails, the row is taken back and the route answers 502, so a chat is never shown as
clean while its model still holds the page text. A turn already running keeps its own reads.

### Standing tasks and reminders

A standing task the owner wrote runs as its own principal, `task:<name>`, under terms the owner
agreed on its card (`docs/specs/3-gateway.md`, "Task terms"). A task, whether written on the
New task sheet or by the assistant (`create_standing_task`, or the room's `POST /courier/task`, which
can only file a new task, switched off), is born off and files one `TASK:create` card
(`core/security/taskcard.py`). The tap switches it on and writes its terms; the card's text is
rebuilt when the tap lands and the task runs only if it is the text the owner saw.

A reminder (`Job.kind == "reminder"`, `core/jobs/scheduler/reminder.py`) runs no agent: at its hour the
clock writes one finished run whose output is the reminder's words, shown on Today. No model is
asked, no capability is minted and nothing is spent, so it files no card and is born on. Only the
owner's routes write a reminder; what the assistant files is always an agent task. The New task sheet
reads "remind me to ..." as one (`sentence.reminder`), and offers the agent task beside it.

When an unattended run reaches a call that needs a person, the owner's `unattended` lever decides:
`park` (the default) records the exact call for a morning card and the run carries on without it;
`deny` refuses it. Allow once runs that one call, with no model involved; Don't allow closes the card.
The mechanism is in `docs/specs/park-resume.md`.

Read-only tool calls run in parallel (`core/agent/parallel.py`).

## The decisions that bind this

**The loop is ours and stays ours.** No LangGraph, no LangChain: control flow you do not own
cannot be evaluated or instrumented where it matters.

**There is exactly one pipeline.** Every face into the product — web API, OpenAI-compatible
endpoint, CLI — calls the same execute path. A face cannot skip the
router, the caps or the gateway, because there is no other way through.

**Context is curated, not dumped.** The memory door is asked for a bounded digest; the loop is
not handed the memory folder.

## Known gaps

- **Proven with a capable model only in manual tests.** Claude Sonnet was run through an
  OpenAI-compatible endpoint, and an eight-task user test was run on it; the rubric and scores are not in this
  repository. Not proven: other providers and models, larger task sets, and long unattended runs.
- **Streaming with tools does not stream through that endpoint:** a turn that calls tools arrives
  as one chunk, the whole answer at once.
- The local 7B model is still the one that runs the latency lane; numbers measured there do not
  carry over to a cloud model, or the reverse.
- Stop ends a model call that is waiting on the wire (the run's watcher shuts its connections, `core/inference/cut.py`, and hostd cancels its call to the provider when the
  caller hangs up, `hostd/routes/forward.py`), but not the calls that are not the loop's own answer (the critic's, the summariser's), and a provider that already billed
  the request keeps its estimate in the ledger.
- **No real research task has run as a background task yet.** The background-task tests
  drive every wall against a stub; how many cards a real five-host research task raises, and
  how long it takes, is unmeasured.
- The step model for replay and resume is not built.
- The composed system prompt is not stored as the run's step-0 event.

## How to prove it works

```
export OPENASSIST_SANDBOX_DRIVER=host   # the dev host lane is opt-in; without it `bash` answers runner_unavailable
openassist run "..."      # one turn, end to end
openassist run "..." -v   # the same, with each event printed: routing, compaction, cost
```

Background tasks: `tests/subagents/test_subagents.py`,
`tests/subagents/test_subagent_spawn.py` and `tests/subagents/test_subagent_escalation.py` hold the lifecycle,
the route and the retry without a stack. No journey wall starts a background task; the real restart
behaviour (a door or room restarted under a held task) is not exercised on a live stack.
