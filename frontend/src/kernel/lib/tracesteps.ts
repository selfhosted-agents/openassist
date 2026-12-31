/* THE CLIENT'S TRACE REDUCER: turn frames into `TraceStep[]`, the same shape
 * `core/reads/trace.py`'s `steps_of` builds server-side (`contract/wire.ts`'s `TraceStep`).
 * ONE VOCABULARY FOR LIVE AND STORED — `Timeline.tsx` renders this array and nothing else,
 * whichever way it arrived: built here frame by frame while a turn is being watched, or
 * fetched whole from `GET /api/v1/runs/{trace_id}/trace` for a turn being reopened.
 *
 * Pure, no React, typed only from `contract/wire`. `traceshape.ts` turns a span into a
 * readable LINE for the trace-tree screens; this turns a span into a STEP in the vocabulary
 * `core/reads/trace.py` defines, because a Timeline the owner reloads has to draw the exact
 * shape the server would hand back, never an extra kind invented for the live case.
 *
 * `delta` frames are not steps — the streaming preview stays in `Turn.output`/`thinking`.
 * `accepted` and `queued` are decisions made before anything ran, the same rule
 * `TraceLine.decided` draws for the trace lines. `routed` is ALMOST the same, except for
 * what it carries that already happened — what the context stage read from memory — which
 * is why `applyRouted` below is the one decision frame that also becomes a step.
 */
import type {
  DecideResult, DoneFrame, ErrorFrame, ResumedFrame, RoutedFrame, SpanFrame, ToolStartedFrame, TraceStep,
} from "../../contract/wire";
import { isParked } from "./parked";

/** The prompt step, added client-side at turn start. `core/reads/trace.py` reads it off
 *  `runs.raw_prompt`, a column that does not exist until the server has written the row —
 *  the client already has the words the moment they are sent, and no frame ever repeats
 *  them, so this seeds the array rather than waiting on one that will never arrive. */
export function promptStep(text: string, ts: number): TraceStep {
  return { seq: 0, kind: "prompt", ts, text };
}

/** Renumber `seq` to the array position — the same convention `steps_of`'s own last line
 *  uses (`enumerate(body)`) — so a step's `seq` is always "where it sits" and never a
 *  counter a caller has to thread through by hand. */
function reseq(steps: TraceStep[]): TraceStep[] {
  return steps.map((step, seq) => ({ ...step, seq }) as TraceStep);
}

/** A `thinking` span, filed the way `core/reads/trace.py`'s `thought()` files the row it
 *  comes from: it drops its OWN span id — a thought has none on the wire either — and takes
 *  the parent call's, plus `index`, its position among that same parent's other thoughts
 *  (unrelated to `seq`, which orders the trace as a whole). */
function thinkingStep(span: SpanFrame, steps: TraceStep[]): TraceStep {
  const parent = span.parent_id || span.span_id || "";
  const index = steps.filter((s) => s.kind === "thinking" && s.parent_id === parent).length;
  return { seq: 0, kind: "thinking", ts: span.ts ?? 0, parent_id: parent,
           text: span.text || "", index };
}

/** A `tool_call` span. `step` is the running count of tool calls so far — the same count
 *  `steps_of` keeps against the rows `max_tool_calls` is enforced against — counted here
 *  over the steps already built rather than threaded through as separate state, so this
 *  stays a pure function of what the array already holds. */
function toolCallStep(span: SpanFrame, steps: TraceStep[]): TraceStep {
  const step = steps.filter((s) => s.kind === "tool_call").length + 1;
  return {
    seq: 0, kind: "tool_call", ts: span.ts ?? 0,
    span_id: span.span_id || "", parent_id: span.parent_id ?? null,
    tool: span.tool || "", input: span.input ?? null, says: span.says || "",
    allowed: span.allowed ?? null, status: span.status || "", outcome: span.outcome ?? "ran",
    latency_ms: span.latency_ms || 0, step,
    ...(span.input_summary ? { input_summary: span.input_summary } : {}),
    // WHAT IT WAS DOING, in the connector's own verb (`core/tools/doing.py`), so the live line and the mark say the same words.
    ...(span.doing ? { doing: span.doing } : {}),
    // WHY THE CALL FAILED, the same word `steps_of` reads back off
    // `tool_outputs.reason` — absent, never null, on a call that worked, matching the
    // fixture's own discipline for every optional key on this step.
    ...(span.reason ? { reason: span.reason } : {}),
    // WHY A REFUSED CALL DID NOT RUN, in the words the model was given without the rule's id (`core/runs/toolrefused.why`): the live Refused row says what the reopened one does.
    ...(span.why ? { why: span.why } : {}),
    // THE PLATFORM'S NOTICE for a sign-in or folder failure (`core/runs/notices.py`), kept so the thread can draw it as a system notice; absent on every other call.
    ...(span.notice ? { notice: span.notice } : {}),
    // A PAGE THAT HELD INSTRUCTIONS FOR AN ASSISTANT (`core/config/fence.py`, `ignored`): the thread's one quiet line under the answer reads it.
    ...(span.ignored ? { ignored: true as const } : {}),
    // A SHELL CALL'S EXIT CODE AND HOW LONG THE TOOL RAN, off `tool_outputs.exit_code`/`ran_ms` when reopened (167): absent is unrecorded.
    ...(typeof span.exit === "number" ? { exit: span.exit } : {}),
    ...(typeof span.ran_ms === "number" ? { ran_ms: span.ran_ms } : {}),
    // WHETHER A `bash` CALL RAN BEHIND A REAL BOUNDARY, off `tool_outputs.isolated` when
    // reopened: `false` is a claim and is kept, an absent key is no claim.
    ...(typeof span.isolated === "boolean" ? { isolated: span.isolated } : {}),
    // WHICH SESSION BOX RAN IT, off `tool_outputs.box` when reopened: a string is a claim, absent is none.
    ...(typeof span.box === "string" && span.box ? { box: span.box } : {}),
    // THE HOSTS A PLUGIN CALL'S ROOM COULD REACH, off `tool_outputs.hosts` when reopened: `[]` is a room with no network and is
    // kept, an absent key is no claim.
    ...(Array.isArray(span.hosts) ? { hosts: span.hosts } : {}),
  };
}

/** A `model_call` or `model_skip` span, in the same fields `span_frame` already put on the
 *  wire — the overhead flag and its words exactly as `_call_step` composes them server-side,
 *  so a control-plane call reads the same whether the turn is live or reopened. */
function callStep(span: SpanFrame): TraceStep {
  const kind = span.kind === "model_skip" ? "model_skip" as const : "model_call" as const;
  return {
    seq: 0, kind, ts: span.ts ?? 0,
    span_id: span.span_id || "", parent_id: span.parent_id ?? null,
    provider: span.provider ?? null, model: span.model ?? null, tier: span.tier ?? null,
    tokens_in: span.tokens_in || 0, tokens_out: span.tokens_out || 0,
    cache_read: span.cache_read || 0, cost: span.cost || 0,
    allowed: span.allowed ?? null, latency_ms: span.latency_ms || 0, status: span.status || "",
    ...(span.input_summary ? { input_summary: span.input_summary } : {}),
    // WHERE IT RAN is the fact the server recorded (`span.local`), never the provider's name: `ollama-local` can be re-pointed at another host.
    ...(typeof span.local === "boolean" ? { local: span.local } : {}),
    ...(span.overhead ? { overhead: true, purpose: span.purpose, says: span.says } : {}),
    // THE PAGE READER'S CALL is the owner's work (no `overhead`) but still a side call: its purpose rides live as it does reopened (`_call_step`).
    ...(!span.overhead && span.purpose === "reader" ? { purpose: span.purpose } : {}),
    // THE RECORDED WAITS (migration 077), carried straight through — `span_frame` sets it
    // live now, off the same `event.timings` the stored reader also reads back.
    ...(span.timings ? { timings: span.timings } : {}),
    // THE PASS THAT MADE ROOM FOR THIS CALL, as the facts a receipt reads: what the receipt's "k rebuilds" counts, live as it is reopened.
    ...(span.compaction ? { compaction: span.compaction } : {}),
  };
}

/** The `routed` frame's own step — `memory`, inserted right after `prompt` exactly where
 *  `core/reads/trace.py`'s ordering rule files it, so a live turn and a reopened one agree
 *  on where it sits without either side special-casing the other. No step at all when the
 *  turn read nothing: `routed.memory` is `null`/absent/empty for the ordinary turn, and a
 *  header line reading "read 0 claims" would be worse than no line. */
export function applyRouted(steps: TraceStep[], routed: RoutedFrame): TraceStep[] {
  const items = routed.memory;
  if (!items || !items.length) return steps;
  // `null` rather than 0 when NOTHING in the list is sized (a legacy pinned item may carry
  // no `bytes` at all) — the same rule `core/reads/trace.py`'s `_memory_step` follows, so a
  // live turn and a reopened one never disagree about whether anything was sized.
  const sized = items.map((item) => item.bytes).filter((b): b is number => b != null);
  const memoryStep: TraceStep = {
    seq: 0, kind: "memory", ts: routed.started_ts ?? null, items,
    bytes: sized.length ? sized.reduce((sum, b) => sum + b, 0) : null,
    count: items.length,
  };
  // `prompt` is always steps[0] — seeded before this reducer ever runs (`promptStep`) — so
  // "right after prompt" is always index 1, live or replayed. `slice(0, 1)` rather than
  // indexing `steps[0]` directly so this stays a `TraceStep[]` even under
  // `noUncheckedIndexedAccess`.
  return reseq([...steps.slice(0, 1), memoryStep, ...steps.slice(1)]);
}

/** A `span` frame, appended as the step `core/reads/trace.py` would file the same row as. */
export function applySpan(steps: TraceStep[], span: SpanFrame): TraceStep[] {
  const next = span.kind === "thinking" ? thinkingStep(span, steps)
    : span.kind === "tool_call" ? toolCallStep(span, steps)
    : callStep(span);
  return reseq([...steps, next]);
}

/** `done`/`error` end the turn with one `answer` step — `steps_of`'s own last row. Neither
 *  frame carries a server timestamp for the moment the run settled, so `ts` is left `null`
 *  rather than stamped with this tab's own clock, which would claim a precision the client
 *  does not have (a stored answer's `ts` is `runs.ended_ts`, the server's own clock). */
export function applyDone(steps: TraceStep[], done: DoneFrame): TraceStep[] {
  return reseq([...steps, {
    seq: 0, kind: "answer", ts: null, text: done.output ?? null, status: done.status || "ok",
  }]);
}

/** An `error` frame's own answer: `text` is the room's exception, when it sent one —
 *  the same field `ErrorFrame.error` carries. Without it, a crash with a perfectly
 *  good sentence attached renders as nothing at all once the turn is reopened.
 *  `reason` has nowhere to go here: `TraceStep`'s `answer` arm has no such key, and
 *  `steps_of`'s own answer row does not either — inventing one the stored side lacks is
 *  exactly the drift this vocabulary exists to prevent. */
export function applyError(steps: TraceStep[], error: ErrorFrame): TraceStep[] {
  return reseq([...steps, {
    seq: 0, kind: "answer", ts: null, text: error.error ?? null, status: "error",
  }]);
}

/** The fields a decision carries, wherever it rides (`ResumedFrame` live, the stored
 *  `tool_call` step, `DecideResult` on a deny). */
type Decision = Pick<ResumedFrame,
  "approval_id" | "decision" | "decided_at" | "decided_by" | "decided_via" | "scope"
  | "decision_verified">;

const DECISION_KEYS = ["approval_id", "decision", "decided_at", "decided_by", "decided_via",
                       "scope", "decision_verified"] as const;

/** One key, copied only when the source actually carries it — a generic function rather than
 *  a loop indexing both sides by a widened union key, which TypeScript cannot verify stays
 *  in correspondence between the read and the write. */
function copyIfPresent<K extends keyof Decision>(from: Decision, into: Partial<Decision>, key: K): void {
  if (from[key] !== undefined) into[key] = from[key];
}

type PauseStep = Extract<TraceStep, { kind: "tool_call" }>;

function isUndecidedPause(step: TraceStep): step is PauseStep {
  return step.kind === "tool_call" && step.status === "needs_approval";
}

/** What `applyDecision` did: the steps, and `missed` — true when the decision carried
 *  something and no undecided pause in `steps` was there to take it. A tab that reloaded and
 *  picked the run up from a ring that no longer holds the pause (a restart recreated the
 *  topic at the resume) reaches exactly this, and its array cannot draw that decision: the
 *  caller marks the steps gapped (`FrameSink.markGapIf`) so the Timeline reads `/trace`. */
export type Folded = { steps: TraceStep[]; missed: boolean };

/** THE DECISION THAT ANSWERED THIS PAUSE, folded onto the step it answered rather than
 *  added as a step of its own — `core/reads/trace.py`'s own rule for the same fields on a
 *  reopened trace. The run parks on exactly one pause at a time, so "the pause
 *  it answered" is the LAST `tool_call` step still carrying the pause's own status; found by
 *  scanning backward rather than trusting it to be the array's last entry, because a
 *  `done{needs_approval}` answer step (still standing until `applyResumed` below removes it)
 *  can sit after the pause in the meantime. Only the keys the decision actually carries are
 *  written — absent, not null, on every key it left out, the same discipline every other
 *  optional field on this step already follows — and one carrying none of them (a
 *  crash-recovery resume) leaves the array untouched and misses nothing. */
export function applyDecision(steps: TraceStep[], d: Decision): Folded {
  const fields: Partial<Decision> = {};
  for (const key of DECISION_KEYS) copyIfPresent(d, fields, key);
  if (!Object.keys(fields).length) return { steps, missed: false };
  let i = steps.length - 1;
  while (i >= 0 && !isUndecidedPause(steps[i]!)) i -= 1;
  if (i < 0) return { steps, missed: true };
  const next = steps.slice();
  next[i] = { ...(steps[i] as PauseStep), ...fields };
  return { steps: next, missed: false };
}

/** A DENY'S OWN ANSWER, folded onto the pause it closed. A deny opens no second leg for this
 *  tab to follow (`useChatTurn`'s `resume(…, false)`), so no `resumed` frame ever brings its
 *  decision here: the decide route's `DecideResult` is the only account of it, and it
 *  carries the fields `_decided_fields` read back off the row it stamped. Anything that is
 *  not this tap's own deny — a withdrawn card, which the run's moving on closed and which
 *  carries no `decision` — folds nothing. */
export function applyDenied(steps: TraceStep[], out: DecideResult): TraceStep[] {
  if (out.decision !== "denied") return steps;
  return applyDecision(steps, {
    approval_id: out.id, decision: "denied", decided_at: out.decided_at ?? undefined,
    decided_via: out.decided_via, scope: out.scope,
  }).steps;
}

/** A resumed leg is running again: the pause it left behind was a `done` frame this reducer
 *  had no way to tell from a real one, so it is undone the moment the second leg starts —
 *  the same repair `chatframes.ts`'s own `resumed` branch already makes to `approvals` and
 *  `output` beside it. The decision that lifted the pause, when this reopen carries one, is
 *  folded onto the pause FIRST — `applyDecision` scans for the step by its own status, so it
 *  finds the pause whether or not the `needs_`-status answer below is still standing in
 *  front of it. */
export function applyResumed(steps: TraceStep[], frame: ResumedFrame = {}): TraceStep[] {
  const decided = applyDecision(steps, frame).steps;
  const last = decided[decided.length - 1];
  if (last && last.kind === "answer" && isParked(last.status)) {
    return decided.slice(0, -1);
  }
  return decided;
}

/** The whole reducer, over a turn's frames in order — what `chatframes.ts`'s `applyFrame`
 *  drives one call at a time as a stream arrives, and what `tests/tracesteps.test.ts` drives
 *  in one pass over a fixture. `prompt` is not read off any frame (see `promptStep` above);
 *  it is the one thing the caller already has that no frame repeats. */
export function reduce(frames: readonly (readonly [string, unknown])[], prompt: string,
                       startedTs = 0): TraceStep[] {
  let steps: TraceStep[] = [promptStep(prompt, startedTs)];
  for (const [name, payload] of frames) {
    if (name === "routed") steps = applyRouted(steps, payload as RoutedFrame);
    else if (name === "span") steps = applySpan(steps, payload as SpanFrame);
    else if (name === "done") steps = applyDone(steps, payload as DoneFrame);
    else if (name === "error") steps = applyError(steps, payload as ErrorFrame);
    else if (name === "resumed") steps = applyResumed(steps, payload as ResumedFrame);
  }
  return steps;
}

/** THE CALLS UNDER WAY, in the order they began: each `tool_started` that no `span` of its own call and no `tool_settled` has ended, read back to the last model frame
 *  (`routed`, `delta`, `waiting`), since the loop asks the model again only once its tools are done: `runbus._tool_in_flight`'s rule, keeping every call of a group
 *  of reads. Not a step: a stored trace has none, and the call's own `span` takes its place when it ends. A helper's open line draws them, so a 40 s command is on
 *  screen while it runs and not only once it returns. */
export function callsUnderWay(frames: readonly (readonly [string, unknown])[]): ToolStartedFrame[] {
  const ended = new Set<string>();
  const going: ToolStartedFrame[] = [];
  for (let i = frames.length - 1; i >= 0; i -= 1) {
    const [name, payload] = frames[i]!;
    const frame = (payload ?? {}) as { span_id?: string; kind?: string };
    if ((name === "span" && frame.kind === "tool_call") || name === "tool_settled") ended.add(frame.span_id ?? "");
    else if (name === "tool_started" && !ended.has(frame.span_id ?? "")) going.unshift(payload as ToolStartedFrame);
    else if (name === "routed" || name === "delta" || name === "waiting") break;
  }
  return going;
}
