/* THE TOOL CALLS OF A TURN, as the chat counts them, and the gate's word on each. The one reading of a list of spans or steps: the Steps block above an answer, the receipt, the
 * working line and the mark's panel all take their calls from `callsOf` and their verdicts from `outcomeOf`, so a call is never counted or worded two ways. */
import { formatDuration } from "./format";
import { isLoaded } from "./loadedCall";
import { KEY_REFUSED } from "./keyRefused";
import { plainWire } from "./words";

import type { CallOutcome, SpanFrame, TraceStep } from "../../contract/wire";

export type Tone = "neutral" | "signal" | "stop";

export type Call = {
  tool: string; outcome?: CallOutcome; /** Only whether the gate said a word (1) or nobody did (null): it words a ran call "Allowed" or "Ran", never what became of it. */ allowed?: number | null; about?: string; reason?: string; exit?: number; ran_ms?: number;
  /** Why a refused call did not run, in the words the model was given (`core/runs/toolrefused.why`). */
  why?: string;
  /** The span the call is, which a step of the mark's panel links to in the run's trace; and what the server says it did (`SpanFrame.doing`). */
  span?: string; doing?: string;
};

type Source = { kind?: string; tool?: string; span_id?: string; outcome?: CallOutcome; allowed?: number | null;
               input_summary?: string; reason?: string; why?: string; exit?: number; ran_ms?: number; doing?: string };

/* WHAT BECAME OF A TOOL CALL is the server's word on its row (`outcome`, `core/outcome.py`), read here and nowhere re-derived from `allowed` or `status`. A refusal is a call that did not
 * run because someone said no, the critic's send-back included; a wait is a card it stopped on or a park for the owner's morning, neither a try nor a refusal. */
const REFUSALS: readonly CallOutcome[] = ["refused", "sent_back"];
const WAITS: readonly CallOutcome[] = ["held", "parked"];
type Said = { outcome?: CallOutcome | null };
export const isRefusal = (call: Said): boolean => REFUSALS.includes(call.outcome as CallOutcome);
export const isWait = (call: Said): boolean => WAITS.includes(call.outcome as CallOutcome);
export const isHeldCall = (call: Said): boolean => call.outcome === "held";
export const isParkedCall = (call: Said): boolean => call.outcome === "parked";
/** Did the call go wrong, reaching its tool or not (`failed`, or `not_run`: its tool said it did nothing)? */
export const isFailure = (call: Said): boolean => call.outcome === "failed" || call.outcome === "not_run";
/** Did the call never reach its tool though nobody refused it: the tool said it did nothing (`not_run`), or the owner spoke first (`skipped`)? Neither went anywhere, so neither has a reach. */
export const neverStarted = (call: Said): boolean => call.outcome === "not_run" || call.outcome === "skipped";
/** Did the call reach its tool, ran or failed? */
export const wasPerformed = (call: Said): boolean => call.outcome === "ran" || call.outcome === "failed";
/** Was this step refused: a tool call by its outcome, a model call (it has none: only a tool call does) by the sentinel's own `allowed` 0. The one place `allowed` is read as a refusal. */
export const wasRefused = (row: { kind?: string; outcome?: CallOutcome | null; allowed?: number | null }): boolean => (row.kind === "tool_call" ? isRefusal(row) : row.allowed === 0);

/** THE ONE TABLE OF WORDS for an outcome: the Steps row's `word` and hue, and the trace table's `verdict` (a held call's, and a failed one's, are drawn from the card and the row's
 *  own reason). A parked step is no failure: it becomes a morning card. */
export const OUTCOMES: Record<CallOutcome, { word: string; tone: Tone; verdict: string; note?: string }> = {
  ran: { word: "Ran", tone: "neutral", verdict: "allowed" },
  failed: { word: "Failed", tone: "stop", verdict: "failed" },
  not_run: { word: "Not run", tone: "stop", verdict: "did not run" },
  refused: { word: "Refused", tone: "stop", verdict: "refused" },
  sent_back: { word: "Refused", tone: "stop", verdict: "refused" },
  held: { word: "Asked", tone: "neutral", verdict: "held for your tap" },
  parked: { word: "Parked", tone: "neutral", verdict: "parked · becomes a morning card", note: "waits for you" },
  skipped: { word: "Skipped", tone: "neutral", verdict: "skipped", note: "did not run" },
  loaded: { word: "Loaded, not run", tone: "neutral", verdict: "loaded, not run" },
};

/** What a row says when it carries no outcome, or one this build does not know (a newer server's word): neutral, and never that the call ran or was let. */
export const NOT_RECORDED = { word: "Not recorded", tone: "neutral" as Tone, verdict: "not recorded" };
/** Does the row carry an outcome this build knows? */
export const isRecorded = (call: Said): boolean => !!call.outcome && Object.prototype.hasOwnProperty.call(OUTCOMES, call.outcome);
/** The words for an outcome, or `NOT_RECORDED` for a missing or unknown one: a lookup that cannot throw, so no surface reads a call it cannot word as one that ran. */
export const wordsOf = (outcome: string | null | undefined): { word: string; tone: Tone; verdict: string; note?: string } =>
  isRecorded({ outcome: outcome as CallOutcome }) ? OUTCOMES[outcome as CallOutcome] : NOT_RECORDED;

/** A plugin's call its service refused for its key (`core/runs/notices.py`'s reason): the row says so and offers the way to a new one, as the Plugins pages do. */
const KEY_REFUSED_REASON = "credential_refused";

/** The tool as its plugin names it: `write_file`, not the wire name `mcp__filesystem__write_file`, which the owner never typed and which says the plugin twice
 *  (the row's own plugin is on the receipt line below). The grouping stays on the full name, so two plugins' `search` are two rows. */
export const bareTool = (tool: string): string => /^mcp__[^_].*?__(.+)$/.exec(tool)?.[1] ?? tool;

/** The tool calls of a list of spans or steps, in the order they ran. A CALL THAT STOPPED ON A CARD AND RAN LATER IS ONE CALL, as the receipt under the answer counts it
 *  (`receiptFacts.receiptOf`): the held row is the card it stopped on, and the later row of the same span is the call itself, so the strip never reads "Used 2 tools" over a
 *  receipt of "1 call". */
export function callsOf(rows: readonly (SpanFrame | TraceStep)[] | undefined): Call[] {
  const calls = ((rows ?? []) as Source[]).filter((row) => row.kind === "tool_call" && row.tool && !isLoaded(row));
  const last = new Map<string, number>();
  calls.forEach((row, i) => { if (row.span_id) last.set(row.span_id, i); });
  return calls.filter((row, i) => !(isHeldCall(row) && row.span_id && (last.get(row.span_id) ?? i) > i))
    .map((row) => ({ tool: row.tool ?? "", ...(row.outcome ? { outcome: row.outcome } : {}), allowed: row.allowed, about: row.input_summary, ...(row.reason ? { reason: row.reason } : {}),
      ...(row.why ? { why: row.why } : {}),
      ...(row.exit != null ? { exit: row.exit } : {}), ...(row.ran_ms != null ? { ran_ms: row.ran_ms } : {}),
      ...(row.span_id ? { span: row.span_id } : {}), ...(row.doing ? { doing: row.doing } : {}) }));
}

const NOT_RUN = "did not run";
/** The longest a refused row's reason is drawn. */
const REASON_CHARS = 90;

/** The short reason a refused call was given, in plain words: the first clause of what the model was told (`why`, else the row's own `reason` code), with no rule's id and a tool's
 *  wire name said as what it does. None when the row gave none. */
export function reasonOf(call: Pick<Call, "why" | "reason">): string | undefined {
  const said = plainWire(call.why ?? "").replace(/\s*\[[a-z][a-z0-9_.:-]*\]/g, "").trim() || (call.reason ?? "").replace(/_/g, " ");
  const first = (said.split(/\.\s|;\s|\s—\s|\n/, 1)[0] ?? "").replace(/[.:;,\s]+$/, "");
  if (!first) return undefined;
  return first.length > REASON_CHARS ? `${first.slice(0, REASON_CHARS - 1).trimEnd()}…` : first;
}

/** What became of a call, from its row and never the model's words: the tag, its hue, a short why beside it, and how long it ran when the row recorded it
 *  (an older row did not: it reads as before). */
export function outcomeOf(call: Call, waiting = false): { word: string; tone: Tone; note?: string; took?: string } {
  // A ROW THAT NAMES NO OUTCOME (or one this build does not know) SAYS NOTHING ELSE: its exit code or reason is read only once the word is, so a non-zero exit never turns it into "Failed".
  if (!isRecorded(call)) return { word: NOT_RECORDED.word, tone: NOT_RECORDED.tone };
  if (isHeldCall(call)) return waiting ? { word: "Waiting", tone: "signal" } : { word: OUTCOMES.held.word, tone: OUTCOMES.held.tone };
  if (isParkedCall(call)) return { word: OUTCOMES.parked.word, tone: OUTCOMES.parked.tone, note: OUTCOMES.parked.note };
  if (isRefusal(call)) return { word: OUTCOMES.refused.word, tone: OUTCOMES.refused.tone, note: reasonOf(call) ?? NOT_RUN };
  if (call.outcome === "skipped") return { word: OUTCOMES.skipped.word, tone: OUTCOMES.skipped.tone, note: NOT_RUN };
  if (call.outcome === "loaded") return { word: OUTCOMES.loaded.word, tone: OUTCOMES.loaded.tone };
  const took = call.ran_ms != null ? { took: formatDuration(call.ran_ms) } : {};
  if (call.exit) return { word: OUTCOMES.failed.word, tone: OUTCOMES.failed.tone, note: `exit ${call.exit}`, ...took };
  if (call.outcome === "not_run") return { word: OUTCOMES.not_run.word, tone: OUTCOMES.not_run.tone, ...(call.reason ? { note: call.reason.replace(/_/g, " ") } : {}) };
  if (call.outcome === "failed") {
    if (call.reason === KEY_REFUSED_REASON) return { word: KEY_REFUSED.tag, tone: "stop" };
    return { word: OUTCOMES.failed.word, tone: OUTCOMES.failed.tone, ...(call.reason ? { note: call.reason.replace(/_/g, " ") } : {}), ...took };
  }
  return { word: call.allowed === 1 && !took.took ? "Allowed" : OUTCOMES.ran.word, tone: OUTCOMES.ran.tone, ...took };
}
