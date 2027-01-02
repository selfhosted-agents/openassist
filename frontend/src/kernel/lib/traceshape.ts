/* THE SHAPE OF A TRACE: one span to one readable line.
 *
 * Pure — spans in, lines out, no network and no React.
 *
 * ONE VOCABULARY FOR BOTH READINGS (the chat's inline trace and the trace board): a second
 * `traceLineForSpan` would be a second vocabulary for the same events, and it would drift
 * on the first span kind somebody adds.
 */
import { wasRefused } from "./calls";
import { formatDuration, usd } from "./format";

import type { SpanFrame, TraceLine } from "./turntypes";
import type { TraceStep } from "../../contract/wire";

/** A duration, in the one spelling the whole surface uses for a step.
 *
 *  Sub-second to a tenth so a fast tool call is `0.2s` rather than a bare `0s`; minutes
 *  only above sixty, because a trace's own scale is seconds and `1m 45s` in a column of
 *  `0.4s` costs more to compare than `105.3s` does. */
const _seconds = formatDuration;

/** One ledger span, as the line a person reads. `applyFrame` builds it from a live frame; the
 *  transcript builds it from the row that frame left behind in `events`, which
 *  `core/sessions/transcript.work_by_trace` serves in this exact shape. */
export function traceLineForSpan(d: SpanFrame & { local?: boolean }): TraceLine {
  const bits: string[] = [];
  /* THE MODEL MOVES INTO THE DETAIL ON AN OVERHEAD ROW. In the label column, directly above
     the answer's own steps, `qwen2.5:7b-instruct` would read as "your question was answered
     by qwen" — when a small local model only read the question and a cloud model answered it.
     The name stays, one column to the right, because which model did the machinery is a
     fair thing to want; it is simply not the headline of that row. */
  const machine = !!d.overhead;
  if (machine && d.model) bits.push(d.model);
  if (d.input_summary) bits.push(d.input_summary);
  /* THE THIRD STATE, and it is only ever true of a rehydrated line. The summary became a
     column at migration 075; every span recorded before then holds null and nothing can
     recover it. Drawn as a plain absence, those runs would read as tool calls that carried
     no arguments — a claim about them that is false. So the store marks them and the line
     says which it is. */
  else if (d.summary_unkept) bits.push("what it was asked is not in the record");
  if (d.tokens_in || d.tokens_out) bits.push(`${d.tokens_in}→${d.tokens_out} tok`);
  if (d.cache_read) bits.push(`${d.cache_read} cached`);
  if (d.cost) bits.push(usd(d.cost));
  if (wasRefused(d)) bits.push("DENIED");
  return {
    label: machine ? (d.says || d.purpose || "our own thinking")
      : d.kind === "tool_call" ? (d.tool || "tool") : (d.model || "model"),
    detail: bits.join(" · "),
    overhead: machine || undefined,
    says: d.says,
    /* ITS OWN COLUMN, NOT A CLAUSE OF `detail`: `detail` truncates, and on the rows where the
       number matters — the long ones — it would be the first thing cut off. Seconds rather
       than the raw millisecond count because a reader comparing steps is comparing
       durations, and `165900ms` beside `600ms` takes a moment to read as "one of these is
       hundreds of times the other". */
    took: d.latency_ms ? _seconds(d.latency_ms) : undefined,
    tookMs: d.latency_ms,
    atMs: d.ts,
    step: d.step,
    bad: wasRefused(d),
    /* WHERE A MODEL CALL RAN IS SAID ONLY WHEN THE SPAN RECORDED IT: a span with no `local` is neither, and drawing it "cloud" asserts a fact nobody wrote. */
    ...(d.kind === "tool_call" ? { source: "tool" as const } : d.local === true ? { source: "local" as const } : d.local === false ? { source: "cloud" as const } : {}),
    id: d.span_id,
    parent: d.parent_id ?? null,
    span: d,
  };
}

/* THE INLINE TRACE'S ROW, as a type only (the derivation lives with the lazy section that
 * draws it, so none of its code rides the first screen). One row per span the turn recorded:
 * a model call, a tool call, and under the "everything" dial the thinking and the prompt's
 * memory block. A field the read does not carry is absent here, never filled in. */
export type TraceDial = "quiet" | "normal" | "everything";
export type TraceFilter = "all" | "tools" | "model" | "policy" | "box";
export type TraceRow = {
  key: string;
  kind: "chat" | "tool" | "prompt" | "thinking";
  name: string;
  /** The small line under the name: `chat`, `execute_tool`, `prompt`, `thinking`. */
  line: string;
  /** A row under the "everything" dial that is part of the call above it, not an event. */
  sub: boolean;
  /** A pause held this call for a tap, decided since or not. */
  held: boolean;
  child: boolean;
  /** A spawn row whose child read outside text. */
  outside?: boolean;
  /** `null` when the read does not say where it ran. */
  where: "here" | "sent" | "box" | null;
  verdict: string;
  stop: boolean;
  /** Waiting on you, or failed: the row that opens on its own. */
  needs: boolean;
  atMs: number;
  durMs: number;
  tokens: number | null;
  args?: string;
  out?: string;
  why?: string;
  rule?: string;
  /** The plugin whose sealed room ran the call, from the tool's wire name; absent for a tool the loop owns. */
  room?: string;
  /** A side call's job on the Models page (`kernel/lib/sidecalls.sideCallSetting`): where the owner changes the model it ran on. */
  setting?: { to: string; words: string };
  /** The hosts that room could reach, as the span recorded them. */
  hosts?: string[];
  box?: string;
  /** The critic's words on a held call, when it gave an opinion: advice drawn beside the
   *  verdict, never a verb. Absent for an unreviewed card, which is not a concurrence. */
  critic?: string;
  step: TraceStep;
};
