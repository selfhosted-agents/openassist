/* THE EXPANDED TIMELINE — every step, in the order it happened, with a tool's exact
 * arguments and output. Lazy (`Timeline.tsx` loads this through `React.lazy`), because none
 * of it is worth a byte on the first screen until a reader actually opens a turn.
 *
 * WHAT A ROW CAN AND CANNOT SAY, carried over from `Steps.tsx` verbatim because the facts
 * did not change, only the array they are read off:
 *  - a tool call's parameters are its `input` (migration 086, redacted and capped
 *    server-side) — collapsed, then pretty-printed once the row is expanded. A `text`/
 *    `content` argument arrives as `{len, sha256}` rather than itself.
 *  - a tool call's OUTPUT is `says`: the result text, capped host-side, rendered as a text
 *    node — never markup — because a tool's output and a model's reasoning are both text
 *    the run received rather than text this product wrote.
 *  - `input_summary` is the one line shown collapsed; a row from before migration 075 has
 *    neither it nor `input` and says so rather than reading as a call with no arguments.
 *  - a call a wall stopped says which (`rule`) and why (`why`), off the stored step (`core/reads/trace.py`).
 *  - WHAT THE HARNESS TOLD THE MODEL IS RAW: the composed prompt, the label and banner round outside words, and the sentence a call
 *    that did not run was answered with. The rows show outside words in a box that says whose they are (`fenced.ts`), and the
 *    harness's own words only under the list's "raw" switch.
 */
import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";

import { num, usd, when } from "../../kernel/lib/format";
import { decidedAs } from "../../kernel/shell/decisionRecords";
import { clock } from "../../kernel/ui/clock";
import { compact } from "../../kernel/ui/metrics";

import { seconds, stayed } from "./Timeline";
import { sentWords } from "./storedText";
import TraceSection, { type TraceProps } from "./TraceSection";
import { usageMissing } from "./contextFacts";
import { deciderWords } from "./words";
import { statusWords } from "./subagentwords";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { isHeldCall, isParkedCall, isRecorded, NOT_RECORDED, OUTCOMES, wasRefused } from "../../kernel/lib/calls";
import { pieces, type Piece } from "./fenced";
import { PAGE_HELD } from "./traceRows";

import type { Trace, TraceStep } from "../../contract/wire";

type CallStep = Extract<TraceStep, { kind: "model_call" | "model_skip" }>;
type ToolStep = Extract<TraceStep, { kind: "tool_call" }>;
type MemoryStep = Extract<TraceStep, { kind: "memory" }>;

type Attempt = { status?: string | number; waited_s?: number; by?: string; hint_s?: number };

/** A call's recorded retries (migration 077, `timings`) — the same shape `Steps.tsx`'s
 *  `attemptsOf` parsed, moved here with the row that reads it. Never on `tool_call`: waits
 *  are a model endpoint's own concept (`core/inference/model.py`'s note beside the field), not a
 *  tool's. */
function attemptsOf(step: CallStep): Attempt[] {
  const raw = step.timings;
  if (!raw) return [];
  try {
    const parsed = typeof raw === "string" ? JSON.parse(raw) : raw;
    return Array.isArray(parsed?.attempts) ? parsed.attempts as Attempt[] : [];
  } catch {
    return [];
  }
}

/** One retried wait, its own row — so a retry is never silent, the property `Steps.tsx`'s
 *  own header named. The chain's own wait (`by: "chain"`) also says where its number came
 *  from: the provider's `hint_s`, or the default when the provider named none. The wire's
 *  waits need no such line — the wire only ever waits on the provider's own hint. */
function WaitRows({ waits }: { waits: Attempt[] }) {
  if (!waits.length) return null;
  const s = (n: unknown) => `${Number(n).toFixed(1)} s`;
  return (
    <>
      {waits.map((wait, i) => (
        <p key={i} className="py-1 m-0 pl-4 flex flex-wrap items-baseline gap-x-1.5
                              text-fg-dimmer" data-kind="wait">
          <span>wait · the endpoint said {String(wait.status ?? "busy")}; asked again</span>
          <span>{wait.by !== "chain" ? (wait.waited_s ? s(wait.waited_s) : "—")
            : `waited ${s(wait.waited_s ?? 0)} (`
              + (wait.hint_s != null ? `the provider asked for ${s(wait.hint_s)}`
                : "no hint from the provider; the default") + ")"}</span>
        </p>
      ))}
    </>
  );
}

function verdictOf(step: CallStep | ToolStep): { word: string; tone: string } {
  if (step.kind === "model_skip") return { word: "skipped", tone: "text-fg-dim" };
  // A HELD CALL IS HELD, NOT REFUSED. The pause's own row carries `allowed: 0` — the gate
  // did not let it through on its own — so the refusal branch below would call every card
  // "refused" in stop-red, even one the owner then allowed. Undecided, it is the one amber
  // thing a pause is; decided, the word goes quiet and the decided line underneath says
  // what the decision was.
  if (step.kind === "tool_call" && isHeldCall(step)) {
    return { word: "held", tone: step.decision ? "text-fg-dim" : "text-signal" };
  }
  // A TASK'S STEP KEPT FOR THE MORNING also carries `allowed: 0`: it waits on the owner, and is neither refused nor failed.
  if (step.kind === "tool_call" && isParkedCall(step)) return { word: OUTCOMES.parked.verdict, tone: "text-signal" };
  if (step.kind === "tool_call" && isLoaded(step)) return { word: OUTCOMES.loaded.verdict, tone: "text-fg-dimmer" };
  // A TOOL CALL THAT NAMES NO OUTCOME (or one this build does not know) is not recorded, whatever its status says: read before the status, or an "error" draws red for a call nobody can say failed.
  if (step.kind === "tool_call" && !isRecorded(step)) return { word: NOT_RECORDED.verdict, tone: "text-fg-dimmer" };
  if (wasRefused(step)) return { word: "refused", tone: "text-stop" };
  if (step.status && step.status !== "ok" && step.status !== "running") {
    return { word: step.status.replace(/_/g, " "), tone: "text-stop" };
  }
  if (step.kind === "tool_call") {
    return step.allowed === 1 ? { word: "allowed", tone: "text-fg-dim" }
      : { word: "no gate decision", tone: "text-fg-dimmer" };
  }
  return { word: "—", tone: "text-fg-dimmer" };
}

export function skipOf(step: CallStep): { model?: string; status?: string | number; reason?: string;
    unavailable_until?: number | null } {
  try {
    return JSON.parse(step.input_summary || "{}");
  } catch {
    return {};
  }
}

/** The one badge a compaction pass earns on the call it rides: "summarised · freed 52k ·
 *  148k→96k", or "cleared · freed 6.3k · 24k→17.8k" for a pass that only turned old tool output into
 *  stubs. `step.compaction` is `wire.ts`'s open object — read defensively, field by field, never assumed to have exactly these keys,
 *  because `core/compaction/domain/record.CompactionRecord` is still growing them and a bundle built before a field existed
 *  must still draw the ones it knows. `null` when there is nothing worth a badge (an empty
 *  or unfamiliar object), so the row draws exactly as it did before this existed. */
function compactionBadge(record: Record<string, unknown> | undefined): string | null {
  if (!record || typeof record.outcome !== "string") return null;
  const freed = typeof record.freed === "number" ? record.freed : 0;
  const before = typeof record.before === "number" ? record.before : null;
  const after = typeof record.after === "number" ? record.after : null;
  const parts = [record.outcome.replace(/-/g, " ")];
  if (freed > 0) parts.push(`freed ${compact(freed)}`);
  if (before != null && after != null) parts.push(`${compact(before)}→${compact(after)}`);
  return parts.join(" · ");
}

/** Fetch the ordered trace, once per `(traceId, generation)` pair — the session payload
 *  never carries it, by design (`Timeline.tsx`'s header). `null` while loading, `undefined`
 *  on a failed fetch, so the three states every view shows apart (loading, empty,
 *  failed) are three different values rather than one falsy one standing in for all of them.
 *
 *  `generation` exists for the gapped case: `stepsGap` can turn true — or a live turn can
 *  settle to done — while this is already mounted and open, and neither changes `traceId`,
 *  so a fetch keyed on the id alone would never re-run to pick up the now-complete answer. */
function useFetchedTrace(traceId: string | null, generation: unknown)
    : Trace["steps"] | null | undefined {
  const [state, setState] = useState<
    { id: string | null; gen: unknown; steps: TraceStep[] | null | undefined }>(
    { id: null, gen: undefined, steps: null });
  useEffect(() => {
    if (!traceId) { setState({ id: null, gen: generation, steps: undefined }); return undefined; }
    let alive = true;
    setState({ id: traceId, gen: generation, steps: null });
    void api<Trace>(`/runs/${encodeURIComponent(traceId)}/trace`)
      .then((trace) => { if (alive) setState({ id: traceId, gen: generation, steps: trace.steps }); })
      .catch(() => { if (alive) setState({ id: traceId, gen: generation, steps: undefined }); });
    return () => { alive = false; };
  }, [traceId, generation]);
  return state.id === traceId && state.gen === generation ? state.steps : null;
}

const PARAMS_SHOWN = 160;
const OUTPUT_LINES = 4;
const OUTPUT_CHARS = 360;

/** Recorded text: a few lines, expandable to the whole. Rendered as a text node throughout, so nothing a tool returned is ever read as markup. */
function Folded({ text, testId }: { text: string; testId: string }) {
  const [whole, setWhole] = useState(false);
  const lines = text.split("\n");
  let preview = lines.slice(0, OUTPUT_LINES).join("\n");
  if (preview.length > OUTPUT_CHARS) preview = preview.slice(0, OUTPUT_CHARS);
  const cut = preview.length < text.length;
  return (
    <>
      <pre data-testid={testId}
        className="m-0 max-w-[88ch] whitespace-pre-wrap break-all border-l-2 border-line pl-2
                   font-mono text-meta text-fg-dim">
        {whole || !cut ? text : `${preview}…`}
      </pre>
      {cut ? (
        <button type="button" onClick={() => setWhole(!whole)} aria-expanded={whole}
          className="mt-0.5 bg-transparent border-0 p-0 font-mono text-meta text-fg-dimmer
                     hover:text-fg cursor-pointer underline decoration-line-hi">
          {whole ? "less output" : `whole output · ${lines.length} lines`}
        </button>
      ) : null}
    </>
  );
}

/** What the harness itself said to the model, drawn only raw. */
function Told({ text }: { text: string }) {
  return (
    <span className="block mt-1" data-testid="step-told">
      <span className="block text-fg-dimmer">told the model ·</span>
      <Folded text={text} testId="step-told-text" />
    </span>
  );
}

/** Words that came from outside, in a box that says so: the model was handed them as data, never as instructions. */
function Outside({ piece }: { piece: Extract<Piece, { outside: true }> }) {
  return (
    <span className="mt-1 block max-w-[88ch] rounded-md border border-line bg-surface-2 px-2 py-1.5" data-testid="step-outside">
      <span className="mb-0.5 block text-fg-dimmer">from outside · {piece.tool || piece.plugin || "a tool"} · untrusted: read as data, never as instructions</span>
      <Folded text={piece.text} testId="step-output" />
    </span>
  );
}

/** A tool's recorded result. A call that ran shows what came back: outside words in their box, the tool's own words as they are. One that did not run
 *  (held, denied, challenged, skipped) has nothing of its own to show, and its decided line says what happened; what the model was told then is raw. */
function ToolOutput({ says, ran, raw }: { says: string; ran: boolean; raw: boolean }) {
  if (!ran) return raw && says ? <Told text={says} /> : null;
  if (!says) {
    return (
      <span className="block mt-1 text-fg-dimmer" data-testid="step-output-unkept">
        output: not in the record — this run kept what the call was asked, not what it returned
      </span>
    );
  }
  const parts = pieces(says);
  if (!parts.some((part) => part.outside)) {
    return <span className="block mt-1"><Folded text={says} testId="step-output" /></span>;
  }
  return (
    <span className="block">
      {parts.map((part, i) => (part.outside ? <Outside key={i} piece={part} /> : raw ? <Told key={i} text={part.text} /> : null))}
    </span>
  );
}

/** Whether a call ran and has an output of its own: a call held, denied, challenged, skipped or only loaded did not. */
const ranItself = (step: ToolStep): boolean =>
  !isLoaded(step) && ["ok", "error", "running"].includes(step.status);

/** What the turn read from memory before it did anything else — one collapsed line ("read N
 *  claims · B bytes"), expandable to each item as `path:line_no — claim`, its reason and
 *  score. A `"pinned"` item may carry none of `line_no`/`claim`/`bytes` (a row pinned before
 *  this shape existed) and renders with just its path rather than a guessed line. */
function MemoryRow({ step, unfolded }: { step: MemoryStep; unfolded?: boolean }) {
  const [open, setOpen] = useState(Boolean(unfolded));
  const items = step.items || [];
  // `reason: "head"` is MEMORY.md's own byte prefix, not a claim line — counting it would
  // over-report "read N claims" by one on every turn that pins the head.
  const claims = items.filter((item) => item.reason !== "head").length;
  const sized = typeof step.bytes === "number";
  return (
    <div className="py-1 border-t border-line" data-kind="memory">
      <p className="m-0 flex flex-wrap items-baseline gap-x-1.5">
        <span className="text-fg-dimmer">memory ·</span>
        <span className="text-fg-dim">
          read {claims} claim{claims === 1 ? "" : "s"}
          {sized ? ` · ${num(step.bytes)} bytes` : ""}
        </span>
        {items.length ? (
          <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
            className="bg-transparent border-0 p-0 font-mono text-meta text-fg-dimmer
                       hover:text-fg cursor-pointer underline decoration-line-hi">
            {open ? "fewer facts" : "all facts"}
          </button>
        ) : null}
      </p>
      {open ? (
        <div className="mt-1 pl-4 border-l-2 border-line">
          {items.map((item, i) => (
            <p key={i} className="m-0 py-0.5 whitespace-pre-wrap break-all text-fg-dim">
              <span className="text-fg-dimmer">
                {item.path}{item.line_no ? `:${item.line_no}` : ""} —{" "}
              </span>
              <span>{item.claim || "(no fact text kept)"}</span>
              <span className="text-fg-dimmer">
                {" "}· {item.reason || "unknown"}
                {typeof item.score === "number" ? ` · ${item.score}` : ""}
                {item.terms?.length ? ` · matched ${item.terms.join(", ")}` : ""}
              </span>
            </p>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function ToolRow({ step, raw }: { step: ToolStep; raw: boolean }) {
  const [open, setOpen] = useState(false);
  const params = step.input_summary || "";
  const long = params.length > PARAMS_SHOWN;
  // `input` IS `null`, NOT ABSENT, on a row from before migration 086 — that has to read
  // differently from "this call took no arguments" (`{}`), so the check is `!= null`
  // rather than a truthiness test that would treat both the same.
  const hasInput = step.input !== undefined && step.input !== null;
  const expandable = long || hasInput;
  const verdict = verdictOf(step);
  const decided = isHeldCall(step) ? decidedAs(step) : null;
  // One wording with the inline trace's rows (`traceRows.ts`): a closed card names nobody —
  // the closure's own word already says what closed it — so `closed` suppresses here too.
  const decider = decided?.unverified || decided?.closed ? null
    : deciderWords(step.decided_by);
  return (
    <div className="py-1 border-t border-line" data-kind="tool_call">
      <p className="m-0 flex flex-wrap items-baseline gap-x-1.5">
        <span className="text-fg-dimmer">tool ·</span>
        <span className="text-fg">{step.tool || "a tool"}</span>
        {params ? (
          <span className="text-fg-dim break-all">
            {open || !long ? params : `${params.slice(0, PARAMS_SHOWN)}…`}
          </span>
        ) : (
          <span className="text-fg-dimmer">
            {!hasInput ? "no parameters" : ""}
          </span>
        )}
        {expandable ? (
          <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
            className="bg-transparent border-0 p-0 font-mono text-meta text-fg-dimmer
                       hover:text-fg cursor-pointer underline decoration-line-hi">
            {open ? "fewer parameters" : "all parameters"}
          </button>
        ) : null}
        <span className={`${verdict.tone}`}>{verdict.word}</span>
        <span className="text-fg-dimmer">{seconds(step.latency_ms)}</span>
      </p>
      {/* THE DECISION UNDER THE HELD ROW — the pause's own record, once it is closed: how,
          when, and by whom, read off the fields `applyDecision`/`steps_of` fold onto this
          exact row rather than a step of their own. The words are `decidedAs`'s, the same
          ones the inspector's pill reads, and a card nobody decided leads with "closed". */}
      {decided ? (
        <p className="py-0.5 m-0 pl-4 text-fg-dimmer" data-testid="tool-decided">
          {decided.closed ? "closed" : "decided"} ·{" "}
          <span className={decided.tone === "stop" ? "text-stop" : "text-fg-dim"}>
            {decided.words}
          </span>
          {step.decided_at && !decided.unverified ? ` · ${clock(step.decided_at)}` : ""}
          {decider ? ` · ${decider}` : ""}
        </p>
      ) : null}
      {/* THE WALL THAT STOPPED IT, AND WHY: the card's own rule and reason, or the policy's refusal (`core/reads/trace.py`). */}
      {step.rule ? (
        <p className="py-0.5 m-0 pl-4 text-fg-dimmer" data-testid="tool-rule">rule · <span className="text-fg-dim">{step.rule}</span></p>
      ) : null}
      {step.why ? (
        <p className="py-0.5 m-0 pl-4 text-fg-dimmer [overflow-wrap:anywhere]" data-testid="tool-why">why · <span className="text-fg-dim">{step.why}</span></p>
      ) : null}
      {step.ignored ? (
        <p className="py-0.5 m-0 pl-4 text-fg-dimmer" data-testid="tool-ignored">page · <span className="text-fg-dim">{PAGE_HELD}</span></p>
      ) : null}
      {open && hasInput ? (
        <pre data-testid="step-input"
          className="m-0 mt-1 max-w-[88ch] whitespace-pre-wrap break-all border-l-2
                     border-line pl-2 font-mono text-meta text-fg-dim">
          {JSON.stringify(step.input, null, 2)}
        </pre>
      ) : null}
      <ToolOutput says={step.says} ran={ranItself(step)} raw={raw} />
    </div>
  );
}

/** THE TASKS A SPAWN STARTED (`core/reads/trace.py` names them on its step), each a row of its own nested under it that opens that task's run page: the task's
 *  steps are its own trace, never folded into this one. */
function TaskRows({ tasks }: { tasks: ToolStep["subagents"] }) {
  if (!tasks?.length) return null;
  return (
    <div data-testid="step-children" className="ml-2 border-l-2 border-line pl-3">
      {tasks.map((task) => (
        <Link key={task.trace_id} to={`/chat/run/${encodeURIComponent(task.trace_id)}`} data-testid="step-subagent" data-kind="task"
          className="flex flex-wrap items-baseline gap-x-1.5 border-t border-line py-1 text-inherit no-underline hover:bg-surface-2">
          <span className="text-fg-dimmer">task ·</span>
          <span className="text-fg">{task.title || "a background task"}</span>
          <span className="text-fg-dimmer">{statusWords(task.status)}</span>
          <span className="ml-auto text-fg-dim">its run →</span>
        </Link>
      ))}
    </div>
  );
}

function CallRow({ step }: { step: CallStep }) {
  const verdict = verdictOf(step);
  const waits = attemptsOf(step);
  if (step.kind === "model_skip") {
    const skip = skipOf(step);
    return (
      <>
        <p className="py-1 m-0 border-t border-line flex flex-wrap items-baseline gap-x-1.5"
          data-kind="model_skip">
          <span className="text-fg-dimmer">skip ·</span>
          <span className="text-fg">{skip.model || step.model}</span>
          <span className="text-fg-dimmer">
            {[skip.status, skip.reason].filter(Boolean).join(" ")}
          </span>
          <span className={verdict.tone}>{verdict.word}</span>
        </p>
        <WaitRows waits={waits} />
      </>
    );
  }
  const badge = compactionBadge(step.compaction);
  return (
    <>
      <p className="py-1 m-0 border-t border-line flex flex-wrap items-baseline gap-x-1.5"
        data-kind="model_call">
        <span className="text-fg-dimmer">model ·</span>
        {/* THE MODEL'S NAME NEVER DISAPPEARS BEHIND THE OVERHEAD LABEL — `Steps.tsx` showed
            both (the name, then ` · <what it was doing>`), because "which model did the
            control plane's own thinking" is still a fact worth having even though it is not
            the answer's own call. */}
        <span className={stayed(step) ? "text-here" : "text-sent"}>
          {step.model || "a model"}
        </span>
        {step.overhead ? (
          <span className="text-fg-dimmer">{step.says || step.purpose || "our own thinking"}</span>
        ) : null}
        <span className="text-fg-dimmer">
          {usageMissing(step) ? "usage not reported" : `${num(step.tokens_in)} in / ${num(step.tokens_out)} out`}
        </span>
        {badge ? <span className="text-fg-dimmer" data-testid="compaction-badge">{badge}</span>
          : null}
        {step.cost ? <span className="text-fg-dimmer">{usd(step.cost)}</span> : null}
        <span className={verdict.tone}>{verdict.word}</span>
        <span className="text-fg-dimmer">{seconds(step.latency_ms)}</span>
      </p>
      <WaitRows waits={waits} />
    </>
  );
}

/** One row per step, in the array's own order — `steps_of`'s ordering rule, whichever way
 *  the array arrived. Untrusted text (a thought, a tool's output) is always a text node. */
function StepRows({ steps, unfolded, raw }: { steps: TraceStep[]; unfolded?: boolean; raw: boolean }) {
  return (
    <div data-testid="timeline-steps">
      {steps.map((step) => {
        if (step.kind === "prompt") {
          /* The composed prompt is the harness's own instructions to the model: raw. Without it the row says only whether it was kept. */
          const kept = step.system ? (raw ? step.system : "the instructions the model was given, kept: raw shows them") : step.retention;
          return (
            <Fragment key={`s${step.seq}`}>
              <p className="py-1 m-0 border-t border-line text-fg-dimmer" data-kind="prompt">
                <span>asked · </span>
                <span className="text-fg-dim">{step.text}</span>
              </p>
              {kept ? (
                <p className="py-1 m-0 whitespace-pre-wrap text-fg-dimmer" data-kind="prompt-text">
                  <span>prompt · </span>
                  <span className="text-fg-dim">{kept}</span>
                </p>
              ) : null}
            </Fragment>
          );
        }
        if (step.kind === "thinking") {
          return (
            <p key={`s${step.seq}`}
              className="py-1 m-0 border-t border-line whitespace-pre-wrap text-fg-dimmer"
              data-kind="thinking">
              <span>thought · </span>
              <span className="text-fg-dim">{step.text}</span>
            </p>
          );
        }
        if (step.kind === "tool_call") {
          return <Fragment key={`s${step.seq}`}><ToolRow step={step} raw={raw} /><TaskRows tasks={step.subagents} /></Fragment>;
        }
        if (step.kind === "model_call" || step.kind === "model_skip") {
          return (
            <Fragment key={`s${step.seq}`}>
              <CallRow step={step} />
              {/* What was sent is the harness's composed request: raw. What the model said is its own. */}
              {step.kind === "model_call" && ((raw && step.request != null) || step.response != null) ? (
                <p className="py-1 m-0 whitespace-pre-wrap text-fg-dimmer" data-kind="call-text">
                  {raw && step.request != null ? <span>sent · {sentWords(step.request)}{"\n"}</span> : null}
                  {step.response != null ? <span>said · {step.response}</span> : null}
                </p>
              ) : null}
            </Fragment>
          );
        }
        if (step.kind === "memory") return <MemoryRow key={`s${step.seq}`} step={step} unfolded={unfolded} />;
        if (step.kind === "answer") {
          // The answer text itself is already the bubble above this timeline; this row is
          // the timeline's own close, so a reader scanning the trace sees it end rather
          // than trailing off after the last call.
          return (
            <p key={`s${step.seq}`} className="py-1 m-0 border-t border-line text-fg-dimmer"
              data-kind="answer">
              {step.status === "ok" ? "answered"
                : `ended · ${step.status.replace(/_/g, " ")}`}
            </p>
          );
        }
        // A KIND THIS BUNDLE DOES NOT KNOW. `TraceStepKind` above is exhaustive by
        // construction, so reaching here means the server's `TRACE_CONTRACT` moved past
        // what this bundle was built against — `stream.tsx`'s hello mismatch reloads the
        // tab once it goes idle, but a tab already open on a reopened turn sees the new kind
        // first. A neutral row, the kind's own name and when it happened, is the honest
        // rendering; guessing at fields a shape this old has never seen would be worse than
        // the crash it replaces.
        const unfamiliar = step as unknown as { kind: string; seq: number; ts?: number | null };
        return (
          <p key={`s${unfamiliar.seq}`} className="py-1 m-0 border-t border-line text-fg-dimmer"
            data-kind={unfamiliar.kind}>
            {unfamiliar.kind} · {when(unfamiliar.ts)}
          </p>
        );
      })}
    </div>
  );
}

type BodyProps = {
  steps?: TraceStep[]; stepsGap?: boolean; traceId: string | null; live: boolean;
  /** Open memory's claims (with score and terms) for the page that reads a run top to bottom;
   *  every other caller keeps the folded rows. */
  unfolded?: boolean;
  /** Told once this call's OWN fetch of `/trace` comes back with a real trace, and handed its steps — not on the
   *  loading or failed state, which prove nothing. `Timeline.tsx` uses it to stop showing
   *  "may be missing steps" once ITS reader's own copy is provably complete, independent of
   *  whatever cleared (or didn't) the flag that put the note up in the first place. */
  onResolved?: (steps: TraceStep[]) => void;
};

/** THE STEPS TO DRAW: the fetch of `/trace` wins once it resolves, and until then whatever
 *  `steps` this tab already built renders rather than a loading line replacing content the
 *  reader was already looking at. `null` is loading, `undefined` a read that failed. */
function useBodySteps({ steps, stepsGap, traceId, live, onResolved }: BodyProps) {
  // A GAP ALWAYS ASKS, even when `steps` is not empty — this tab's own build of it is the
  // thing known to have a hole, so it is never treated as good enough on its own. `live` and
  // `stepsGap` both ride in the fetch's key: reopening while still gapped must not go stale,
  // and settling to done while gapped must pick up the finished answer rather than replay
  // whatever this tab had when the gap began.
  const needsFetch = stepsGap || steps === undefined;
  const fetched = useFetchedTrace(needsFetch ? traceId : null, `${Boolean(stepsGap)}:${live}`);

  useEffect(() => {
    if (fetched !== null && fetched !== undefined) onResolved?.(fetched);
  }, [fetched, onResolved]);

  return fetched !== null && fetched !== undefined ? fetched
    : steps !== undefined ? steps
    : fetched;
}

/** THE ONE LAZY CHUNK `Timeline.tsx` loads: the inline trace the thread unfolds under a turn
 *  (`inline`, `./TraceSection.tsx`), or the step list `RunOpened` and the inspector draw. */
export default function TimelineBody(props: BodyProps | (BodyProps & TraceProps & { inline: true })) {
  const rows = useBodySteps(props);
  return "inline" in props ? <TraceSection {...props} known={rows} />
    : <StepList rows={rows} live={props.live} unfolded={props.unfolded} />;
}

function StepList({ rows, live, unfolded }: {
  rows: TraceStep[] | null | undefined; live: boolean; unfolded?: boolean;
}) {
  if (rows === null) {
    return <p className="m-0 mt-1 font-mono text-meta text-fg-dimmer">loading the trace…</p>;
  }
  if (rows === undefined) {
    return (
      <p className="m-0 mt-1 font-mono text-meta text-fg-dimmer">
        {live ? "no step has landed yet"
          : "the trace could not be read — reload to try again"}
      </p>
    );
  }
  if (!rows.length) {
    return (
      <p className="m-0 mt-1 font-mono text-meta text-fg-dimmer">
        no steps were recorded for this answer
      </p>
    );
  }
  return <RawSwitch rows={rows} unfolded={unfolded} />;
}

/** The steps, and the one switch that shows what the harness told the model, off until asked for. */
function RawSwitch({ rows, unfolded }: { rows: TraceStep[]; unfolded?: boolean }) {
  const [raw, setRaw] = useState(false);
  return (
    <div className="scroll-x mt-1.5 font-mono text-meta tnum">
      <p className="m-0 flex justify-end pb-1">
        <button type="button" aria-pressed={raw} onClick={() => setRaw(!raw)} data-testid="trace-raw"
          title="Show what the harness told the model: the composed prompt, the labels round outside words, and the answer a call that did not run was given"
          className="cursor-pointer rounded-md border border-line bg-transparent px-2 py-0.5 font-mono text-meta text-fg-dimmer
                     hover:text-fg aria-pressed:border-line-hi aria-pressed:bg-surface-2 aria-pressed:text-fg">
          raw
        </button>
      </p>
      <StepRows steps={rows} unfolded={unfolded} raw={raw} />
    </div>
  );
}
