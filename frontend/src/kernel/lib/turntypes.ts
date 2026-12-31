/* The vocabulary a chat turn is made of. It lives here rather than in a view because a
 * component that imports a view cannot be reused by a second view (the ask panel is a second
 * host of the same machinery).
 *
 * THE WIRE PAYLOAD TYPES LIVE IN `contract/wire.ts` and are re-exported here: they are what
 * core actually sends, and a mobile client or a future messaging gateway needs exactly those
 * and none of what stays below, which is the PRESENTATION half — how this UI folds a stream
 * of frames into something to render.
 */
import type {
  AcceptedFrame, PermissionMode, Cost, DeltaFrame, DoneFrame, ErrorFrame, Refusal, ResumedFrame, RoutedFrame,
  SpanFrame, CompactingFrame, FinishingFrame, SteerTakenFrame, SteeredFrame, StoppedFacts, SubagentFrame, TaskRun, TaskSpecView, ToolProgressFrame, TraceStep, WaitingFrame,
} from "../../contract/wire";
export type {
  AcceptedFrame, Cost, DeltaFrame, DoneFrame, ErrorFrame, Refusal, ResumedFrame, RoutedFrame,
  SpanFrame, CompactingFrame, FinishingFrame, SteerTakenFrame, SteeredFrame, StoppedFacts, SubagentFrame, TaskRun, TaskSpecView, TraceStep, WaitingFrame,
};

/** A MESSAGE THE OWNER SENT WHILE THE AGENT WORKED, drawn inside the running turn as an ordinary bubble with one quiet line under it that is true:
 *  `sending` until the door answers, `sent` once it holds the message (both "Waiting for the agent's next step"), `read` when the loop took it ("Seen by the agent")
 *  (`steer_taken`), `failed` when the door could not be reached. `trusted` is false when the sentinel did not confirm the words as the owner's, which the
 *  line says. There is no queue behind it: the server is the only authority on what a run has taken. */
export type Steer = {
  /** The id the client gave the message, which makes a retry one message (`client_msg_id`); a message another tab sent carries `m<message id>`. */
  id: string;
  text: string;
  state: "sending" | "sent" | "read" | "failed";
  messageId?: number;
  trusted?: boolean;
};

/** WHERE THE LOOP READ THE OWNER'S MESSAGES, in the order the server stores it: the messages read there, named by their thread rows. `text` is empty: an answer the run had given
 *  goes on in the turn's own `output` (`fold`), and a row an older run wrote in front of a message (`core/sessions/thread.py`, `append_before`) is read back from the thread. */
export type Said = { text: string; messageIds: number[];
  /** What the run had said WHILE it worked before it read these messages (`Turn.earlier`, plus the words on screen when it read them between two tool calls): kept on screen, never taken away. */
  earlier?: string[];
  /** How many of the turn's `steps` had come when it read them: the calls before are drawn above the messages, as the run made them first, and the
   *  running answer under them draws only the calls after. */
  steps?: number };

export type Message = {
  id: number; seq: number; role: string; content: string;
  created_ms?: number; trace_id?: string | null; status?: string | null;
  /** What the turn reasoned, served from the `thinking` table. Present on a reloaded
   *  conversation: the rows are durable, so the folds survive a reload. */
  thinking?: string[];
  /** What the turn DID, served from `events` in `span_frame`'s own shape and ordered by
   *  the timestamp every one of those rows carries. Present on a conversation you have
   *  come back to, like `thinking` above. Composed into lines by `traceLineForSpan`, the
   *  function a live turn uses, so a step does not reword itself when you walk away and
   *  return.
   *
   *  `input_summary` is carried here too (migration 075): a reopened turn says as much as
   *  the turn watched live. A span older than the migration carries `summary_unkept`
   *  instead, because "nobody was keeping this" and "this call carried nothing" are
   *  different facts, and a blank clause is the wrong way to say either. */
  work?: SpanFrame[];
  /** The run's own wall time (`runs.ended_ts - runs.started_ts`), served on the stored
   *  message so a reloaded badge reads it rather than re-adding the spans. Null when the
   *  run never settled — the badge falls back to the span sum then. */
  took_ms?: number | null;
  /** What the run did, in the ledger's words, as the live `done` frame's `did`. */
  did?: string[];
  /** WHY a `refused` turn was refused, as facts (`core/runs/refusal.py`): present on that one row, so a reloaded refusal is drawn as the live one. */
  refusal?: Refusal | null;
  /** On a failed answer, the words it had already written when it stopped (`core/runs/kept`), with `content` holding only why it stopped. Absent when it had written none. */
  kept?: string;
  /** The message this one follows. What makes a conversation a tree rather than a
   *  list, and therefore what a branch picker is a picker of. */
  parent_id?: number | null;
  /** The message this one was written to REPLACE — an edit or a regenerate. Null on an
   *  ordinary turn, which is almost all of them. */
  replaces_id?: number | null;
  /** `"subagent"` on a row the server wrote for a background task — its report, or its
   *  approval card — whose `trace_id` is that task's own; `"compaction"` on a row a manual
   *  `POST .../compact` wrote. Null on every ordinary turn. */
  kind?: string | null;
  /** On a `kind: "compaction"` row alone: the id of the last message its summary covers.
   *  Absent on every other row. */
  compaction_boundary_id?: number | null;
  /** Where a message the owner sent while a run went stands, on the server (`core/sessions/thread.py`): `sent` (the run has not read it), `read`, or `not_delivered` (the
   *  run ended without reading it and nothing carried on with it, so the owner can send it again). Absent on every other row. */
  steer?: "sent" | "read" | "not_delivered";
  /** `"unverified"` on a message of the owner's that nothing vouches for: the sentinel holds no receipt that fits it (`core/security/provenance.py`), so the assistant reads it as outside
   *  text. Only a user row that fails is marked; a normal row, and every row where no check is possible, carries nothing. */
  origin?: "unverified";
  /** What a Stop did, on the row of a run that was stopped: so a reload, a second tab and a phone say what the tab that pressed Stop did. */
  stopped?: StoppedFacts;
  /** The step limit this answer's turn reached (`core/runs/capped.py`): it said what is left, and the thread offers Continue. */
  capped?: number;
  /** The images the owner sent with this question, without their bytes (`GET /sessions/{id}/images/{id}` serves them). */
  images?: { id: number; media_type: string }[];
};

export type SessionDetail = {
  id?: string; title?: string; messages?: Message[]; cost?: Cost;
  /** When the conversation was last spoken in, which the head's time line words. */
  updated_ms?: number;
  /** The conversation's mode: Ask, Plan or Act (migration 108). */
  mode?: PermissionMode;
  /** The model the conversation is pinned to, `<provider>/<model>`; null is Auto (migration 118). */
  model?: string | null;
  /** Pinned (epoch ms) or null, the space it is filed under, and the folder (migrations 057, 125, 126). */
  pinned_at?: number | null;
  space?: string | null;
  folder_id?: number | null;
  forked_from?: string | null;
  /** The open goal the owner made of it, or null: the thread menu offers to finish a goal it is on and to make one it is not. */
  goal?: { id: string; title: string } | null;
  /** The `seq` of the newest message the model no longer sees, when the owner started the conversation clean; the thread draws a line after it. */
  clean_after?: number | null;
  /** EVERY message including abandoned branches, sent only when there ARE any.
   *  `messages` is the branch you are looking at; without this a client has no way to
   *  know a second one exists, and every conversation would render "1 of 1". */
  tree?: Message[];
  /** Which tip the conversation is looking at. Durable, so a reload shows the branch you
   *  chose rather than the most recent one. */
  head_id?: number | null;
  /** WHAT IT IS DOING RIGHT NOW, and what to subscribe to in order to watch — absent when
   *  at rest, which is nearly always. The trace is the half that matters: a run outlives the
   *  request that started it, so a tab that did not start one has no other way to find its
   *  stream. `GET /runs/{trace}/stream` replays what was missed. */
  live?: {
    state: LiveState;
    trace_id: string;
    /** WHICH pause, when it is one — the raw `messages.status` (`needs_approval`,
     *  `needs_spec`, `needs_key`, `needs_you`). The server does not word it; the screen
     *  does, for the same reason the run-state vocabulary is server-side and its labels are
     *  not. Absent while a run is going. */
    why?: string;
    /** How many messages the owner sent this run that it has not read yet (`core/runs/inflight.py`): the same count on a reload, a second tab and a phone. */
    pending?: number;
    /** The question this run was started for (its own row; null for a run none is recorded for): how a tab whose request never answered knows the run is its own. */
    asked_id?: number | null;
  };
};

/** What a conversation IS RIGHT NOW, when it is anything. Absent means at rest, which is
 *  nearly every row nearly always — a key on every row would be "nothing is happening"
 *  repeated for the few rows it is news about.
 *
 *  Derived on the server (`core/runs/inflight.py`) from what the run's calls recorded
 *  (`events.on_machine`), the way `span_frame` derives `local`. `running` is a turn no call has
 *  said anything about yet: it is neither Local nor Cloud until one does. */
export type LiveState = "local" | "cloud" | "running" | "paused";

/** A background task one of a conversation's turns started: a run whose parent is one of its runs (`core/sessions/rail.children`). `waiting` is a
 *  task parked on a card of the owner's. A list row carries the ones going or just over; `GET /sessions/{id}/children` carries them all. */
export type Task = {
  trace_id: string; title: string; status: string; parent_trace_id: string | null; waiting: boolean;
  started: number | null; ended: number | null; model: string | null; cost: number;
};

export type SessionRow = {
  id: string; title?: string; messages?: number; updated_ms?: number;
  mode?: PermissionMode;
  live?: LiveState | null;
  /** Which folder it was filed into, or absent for unfiled (migration 057). Read by the
   *  move menu, which offers every folder EXCEPT the one it is already in. */
  folder_id?: number | null;
  /** Whose conversation this is, as far as anything can prove — `owner` only once it has
   *  been CLAIMED (migration 068). Every door writes `unverified`, so this is `owner` on a
   *  row exactly when somebody said so, which is what the row menu's claim verb is for and
   *  why it hides itself once the answer is `owner`. */
  attribution?: "owner" | "smoke" | "test_poke" | "unverified";
  /** When the owner pinned it, epoch ms (migration 125), or null. */
  pinned_at?: number | null;
  /** The space it is filed under (migration 126), or null: a label, widening nothing it reads. */
  space?: string | null;
  /** The conversation it was forked from, and the message its history stops at (migration 127). */
  forked_from?: string | null;
  forked_at_message?: number | null;
  /** The last line of its last settled answer, in plain words, or null. */
  snippet?: string | null;
  /** The words a search (`GET /sessions?q=`) found in its newest message, quoted around the match, in plain words; null or absent when nothing was searched or only its title matched. */
  match?: string | null;
  /** The background tasks it started that are going, waiting or just over, drawn under it in the Chats pane. */
  tasks?: Task[];
  /** The nights of the standing tasks made in it that are going, have a card waiting or ended within a day, drawn under it beside its tasks. */
  task_runs?: TaskRun[];
  /** The topic the nightly job (or the owner) filed it under, or null while it waits to be sorted. */
  topic?: { id: string; name: string } | null;
};

/** THE SHARED SHAPE, not a narrower copy of it. A narrower copy drifts out of structural
 *  compatibility with the real `pending_approvals()` row the `done` frame's `approvals`
 *  array carries, and the fix is then a cast the compiler cannot check — one that cannot
 *  catch the next field a consumer needs. Re-exporting the wire type means there is only
 *  ever one `Approval` for a decide-in-place card to disagree with itself about. */
import type { Approval } from "../../contract/wire";
export type { Approval };

/** One line of the live trace: what routed, what was called, what it cost.
 *
 *  `source` is what the line is colour-coded by: local model, cloud model and tool
 *  call each get their own hue, so a growing trace reads at a glance. It is a field rather
 *  than a guess at render time because whether a span was local is a routing fact the server
 *  already knows. */
export type TraceLine = {
  /** The span this line was composed from — the Steps expander reads the call itself (its
   *  exact parameters, its model, its provider) rather than the one-line summary. Absent on
   *  the lines that are not spans (routing, queued, resumed). */
  span?: SpanFrame;
  label: string; detail: string; bad?: boolean;
  /** HOW LONG THIS STEP TOOK, as its own field rather than a clause inside `detail`: the
   *  design draws it in a column of its own because it is the one number a reader scans a
   *  trace FOR, and buried at the end of a middle-truncated detail string it is present and
   *  unreadable. */
  took?: string;
  /** The same duration as a number, for anything that adds durations up rather than printing
   *  one — carried beside the string rather than parsed back out of it, because a formatted
   *  figure is a lossy encoding of the number it came from. */
  tookMs?: number;
  /** When this span ENDED, in epoch ms — `events.ts`, stamped as the row is written. Carried
   *  so a reader can reconstruct the interval a span occupied (`atMs - tookMs` to `atMs`),
   *  which is what tells overlapping work from sequential work. */
  atMs?: number;
  /** WHICH STEP THIS IS, counted server-side against the same rows the cap is enforced
   *  against. Absent on anything that is not a tool call. */
  step?: number;
  /** The span's own id and its parent's, when this line came from one. A routing DECISION
   *  has neither — it is not a span — and lands at the top level, which is where a decision
   *  made before anything ran belongs. */
  id?: string;
  parent?: string | null;
  /** The technical form of `detail`, shown on hover — rule ids, never rendered inline. */
  title?: string;
  source?: "local" | "cloud" | "tool" | "thinking";
  /** This step is the plane thinking ABOUT the turn, not the turn's own work. Beside `source`
   *  rather than folded into it: `source` is where the work ran, this is whose ledger it
   *  lands on, and a row that dropped the first could no longer say the machinery stayed on
   *  this machine. */
  overhead?: boolean;
  /** What the machine was doing, in the owner's words (`metered.PURPOSE_WORDS`). */
  says?: string;
  /** This line records a DECISION, not something that ran.
   *
   *  The `routed` frame emits several lines before a single token is spent — where the
   *  question was sent and whether the reasoning comes back encrypted — and they are worth reading. But
   *  they are not work, and counting them as work would make the working line say "3 steps"
   *  about a turn that had taken none. */
  decided?: boolean;
};

export type Turn = {
  key: number;
  /** When this turn was started, by this tab's clock. The thread is one timeline of server
   *  rows and local turns; without a timestamp a local turn could only be rendered after
   *  every server row, and an answer written elsewhere would sit above one already on
   *  screen. */
  startedMs: number;
  /** Which conversation this turn belongs to. A turn that started before the URL caught up
   *  — sending with no session creates one — must not vanish when the route changes. */
  session: string;
  prompt: string;
  /** The images sent with `prompt`, as this tab sent them (a data URL, or the id of one the chat keeps, from an edit): drawn on the question
   *  until the stored thread has it. */
  images?: (string | number)[];
  output: string;
  /** WHAT THE RUN SAID WHILE IT WORKED, before the block `output` is growing now: each earlier answer-lane block, in order. A new block used to REPLACE `output`, so the
   *  words the owner was reading vanished under them; they stay here, in the notes line above the answer (`Thread.tsx`, `Narration`). Not stored as an answer (the thread keeps
   *  them as the trace's thinking spans), so a reload shows them in the trace only. */
  earlier?: string[];
  /** The answer lane has written since a tool call last began or ended: the working line says the answer is being written, not the name of a tool the
   *  run has finished with (`TurnParts.WorkingLine`). */
  writing?: boolean;
  /** The run was handed its background tasks' reports after it had answered (`reports_taken`, `answered`), and writes the answer again: the next answer block
   *  takes `output`'s place instead of pushing it into `earlier`, so two versions are never on screen at once. */
  rewrite?: boolean;
  /** The loop read a message sent while it wrote its answer (`steer_taken`, `answered`): the next answer block continues `output` after a blank line, so the
   *  thread holds one answer as the server stores it. */
  fold?: boolean;
  /** The answer on screen is that rewrite: a quiet line under it says it was updated with the tasks' results (`ContinueLine.UpdatedLine`). */
  updated?: boolean;
  /** The tool a call is under way in, from its `tool_started` to its span (or the start taken back): the working line names it while it runs. */
  toolUnder?: string;
  /** What that call is doing, as the server words it (`ToolStartedFrame.doing`): the Steps line names it, as the mark does. Cleared with `toolUnder`. */
  doingUnder?: string;
  /** That call's last lines while it runs (`tool_progress`), until its span lands, the start is taken back or another call begins (`LiveTail`). */
  toolTail?: ToolProgressFrame;
  trace: TraceLine[];
  /** `reconnecting` is its own state and not a flavour of `failed`: a dropped stream is not
   *  a failed run. The run is on its own thread and carries on regardless of who is
   *  watching, so the honest label is that WE lost the connection, not that IT failed. The
   *  distinction is what stops the owner re-asking a question that is already being answered.
   *
   *  `paused` is its own state and not a flavour of `failed` either. A `done` frame with
   *  `status: needs_approval`/`needs_spec` closes the leg that reached it, but the RUN is
   *  not over — it is parked on a card. Painting that red and offering Retry would tell the
   *  owner a run had broken when it was only waiting on them, and Retry would start a SECOND
   *  run under the first's own card. `resume()` (`useChatTurn.ts`) is what carries a paused
   *  turn to its second leg, in place. */
  state: "running" | "reconnecting" | "paused" | "done" | "stopped" | "failed";
  approvals: Approval[];
  /** What the owner sent while this turn worked, in order, each with whether the run has read it yet. */
  steers?: Steer[];
  /** The ids of the messages the loop has read, kept apart from `steers` because the frame that says so can arrive before the one that names the bubble. */
  steersRead?: number[];
  /** Each time the loop read messages: the answer it had given (if any) and which messages, drawn in this order before `output`, which is what it says after the last. A message
   *  in none of these has not been read, and is drawn after `output`. */
  said?: Said[];
  /** Set by the `done` of a run that was stopped with a message waiting: the run that carries on with it, which the tab follows. The ending is then a quiet
   *  line (`stopped.interrupted`) and not a "stopped" sentence, since the owner's flow did not stop. */
  continues?: { traceId: string; messageId: number; text: string };
  /** A Stop landed while this approved call was executing: the run is letting it finish, and says so until it returns. */
  finishing?: string;
  /** The loop is writing a checkpoint of the conversation, so the first word is late: set by the `compacting` frame, cleared by its end. */
  compacting?: boolean;
  /** When this tab heard the checkpoint begin, and whether its summariser runs on this machine (`CompactingFrame.on_machine`): what `CompactingNote` says while it runs. */
  compactingSince?: number;
  compactingLocal?: boolean;
  /** Its budget ran out and older steps were trimmed without the model instead (`CompactingFrame.trimmed`): said under the turn until it ends. */
  compactTrimmed?: boolean;
  /** What the stop cut, off the stopped run's `done` (`stopfacts`); a reloaded thread row carries the same (`Message.stopped`). */
  stopped?: StoppedFacts;
  /** Stop was pressed on this running turn: it shows the words at the press (`frozen`, `turnsink.asShown`) while later deltas still land on `output`. `heard`
   *  once the server took the cancel, when the turn reads Stopped while the model call closes behind it; gone again if the server refused it. */
  stop?: "asked" | "heard";
  /** The answer and its earlier blocks as they stood when Stop was pressed. */
  frozen?: { output: string; earlier?: string[] };
  /** The step limit the turn reached, off its `done` (`Message.capped` on a reload). */
  capped?: number;
  /** The X-Ray footer's facts, captured from the routed and done frames: which engine
   *  answered, under which posture, and where the full trace lives. */
  model?: string;
  ns?: string;
  /** True when the `routed` frame pinned this turn to this machine (`local_only`: the gate refuses any endpoint off it). Otherwise unset, and where it ran is
   *  what its calls recorded (`ranHere`) — never the model's name, which is not a lane. */
  local?: boolean;
  /** The provider the route asks first, off the `routed` frame's `adapter`: a pin's, else the chain's head, which the chain passes over when it cannot answer. What the working
   *  line says of the wait before any call has said where it ran (`TurnParts.WorkingLine`), never where the turn ran. */
  asks?: string;
  traceId?: string;
  /** The id of the stored row for THIS turn's question, from the `accepted` frame.
   *  Without it a live turn and its own server row are two identities for one message,
   *  and anything keyed on the id — an open edit composer, a branch position — dies the
   *  moment the two sources trade places. */
  messageId?: number;
  /** The stored question this turn REPLACES (an accepted or edited plan, an edit, a regenerate), off the send that made it. A plan revived
   *  after a reload is that question's held row, and a turn that replaces it is the owner's answer to the plan: the card steps aside the
   *  moment it is sent, not when the thread is next read (`merge.ts`). */
  replacesId?: number;
  /** The id of the stored row for THIS turn's answer, from the `done` frame. Absent
   *  while the turn is still running, because the row does not exist until it settles. */
  answerId?: number;
  /** The background tasks this turn started, one per `subagent` frame with the latest word
   *  on each (`chatframes.ts`). Absent on the ordinary turn, which starts none. */
  subagents?: SubagentFrame[];
  /** What the model reasoned before it answered, in arrival order. Rendered collapsed: it is
   *  the work, not the answer. */
  thinking?: string[];
  /** The slug of the report this turn was filed as, if any, off the `done` frame. */
  report?: string;
  /** The disclosure, off the done frame: what this turn did, in the server's words. */
  did?: string[];
  /** WHY A FAILED TURN FAILED — `model_unavailable`, `crash`, `refused`, `room_unreachable` or `restarting`,
   *  off the `done`/`error` frame's own `reason` — beside `output`, which already carries the
   *  one-line sentence. Absent on every turn that did not end in one of those five ways. */
  reason?: string;
  /** The facts behind a `refused` ending (`Refusal`), off the `done` frame. */
  refusal?: Refusal;
  /** The words a failed turn had already written when it stopped, off the `done` frame (`output` is then only why it stopped). */
  kept?: string;
  /** Set only when this turn stopped to show its plan. The three fields travel
   *  together — the card needs all of them and none is meaningful alone. */
  spec?: TaskSpecView;
  specPrompt?: string;
  askedId?: number;
  /** The mode this turn was sent under, so its running line and its plan card say which
   *  one without asking the page. Absent on a turn read back from the server. */
  mode?: PermissionMode;
  status?: string;
  /** Summed from the span frames: THIS TURN's spend, not the conversation's total.
   *
   *  `spent` rather than `cost` because `cost` on this same type is the CONVERSATION's
   *  `Cost` object, and two fields one letter apart meaning different scopes is how a
   *  turn's own figure comes to be rendered as the whole thread's. */
  spent: number;
  cost?: Cost;
  /** The `block` whose words `output` is currently growing by, from the delta frames.
   *
   *  It is the only way this client can tell "more of the sentence you are reading" from "a
   *  new model call starting". An agent loop narrates, calls a tool, then narrates again; the
   *  two narrations are different blocks and joining them reads as one confused sentence.
   *  `done` carries the authoritative `output`; a `done` turn refuses further deltas. */
  streamBlock?: string;
  /** The block the last streamed THINKING chunk belonged to, for the same reason and against
   *  the last entry of `thinking` rather than against `output`. */
  thinkBlock?: string;
  /** What the control plane is doing right now, in the server's words, from a non-answer
   *  delta's `says`: a turn is not quiet, it is reading your question. */
  busyWith?: string;
  /** A RATE LIMIT BEING WAITED OUT, from the `waiting` frame: "waiting 30 s for <model> —
   *  rate-limited". Set by that frame and cleared by whichever frame comes next, so it is on
   *  screen for exactly the silence it explains. */
  waitingFor?: string;
  /** THE DENOMINATORS, off the `routed` frame. Absent until routing lands, which is the
   *  honest shape: before the router has decided there is no ceiling to be under. */
  caps?: { tokens?: number; toolCalls?: number; wallS?: number };
  /** The run row's own start, after routing: seconds after the send under load. The working line's clock reads it only where it is earlier than `startedMs`, a run
   *  this tab took up after a reload (`TurnParts.startedAt`). */
  serverStartedMs?: number;
  /** The run's own wall time, off the `done` frame — what the badge shows once the turn
   *  settles, instead of the span sum. Absent until `done` lands. */
  tookMs?: number;
  /** The last step number the server assigned, so "step N" is the same N the cap counts.
   *  Zero-ish rather than absent on a turn that has called no tool: nothing has run.
   *  Named apart from `steps` below — that one is the trace, this one is a bare ordinal. */
  stepCount?: number;
  /** THE ONE VOCABULARY FOR LIVE AND STORED: this turn's trace, built
   *  incrementally by `kernel/lib/tracesteps.ts` from the same frames the wire already
   *  carries. Seeded with the prompt step at turn start, so it is never empty while the
   *  turn exists. `Timeline.tsx` is the one renderer of this array. */
  steps: TraceStep[];
  /** A `lost` frame arrived, or this turn's own stream was cut and reattached: the ring
   *  was replayed either from a point this reducer cannot safely rebuild from without
   *  risking a duplicate step, or was not replayed into `steps` at all. Set so the
   *  finished turn refetches `GET /api/v1/runs/{trace_id}/trace` rather than rendering a
   *  trace it knows is incomplete. */
  stepsGap?: boolean;
  /** What this turn has used, summed from its own spans. The conversation's totals live on
   *  `cost` and answer a different question. */
  tokensIn?: number;
  tokensOut?: number;
  cacheRead?: number;
};

export const EMPTY_THREAD: SessionDetail = { messages: [], cost: {} };
