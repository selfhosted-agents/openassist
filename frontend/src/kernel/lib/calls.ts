/* THE TOOL CALLS OF A TURN, as the chat counts them, and the gate's word on each. The one reading of a list of spans or steps: the Steps block above an answer, the receipt, the
 * working line and the mark's panel all take their calls from `callsOf` and their verdicts from `outcomeOf`, so a call is never counted or worded two ways. */
import { formatDuration } from "./format";
import { isLoaded } from "./loadedCall";
import { KEY_REFUSED } from "./keyRefused";
import { plainWire } from "./words";

import type { SpanFrame, TraceStep } from "../../contract/wire";

export type Tone = "neutral" | "signal" | "stop";

export type Call = {
  tool: string; status?: string | null; allowed?: number | null; about?: string; reason?: string; exit?: number; ran_ms?: number;
  /** Why a refused call did not run, in the words the model was given (`core/runs/toolrefused.why`). */
  why?: string;
  /** The span the call is, which a step of the mark's panel links to in the run's trace; and what the server says it did (`SpanFrame.doing`). */
  span?: string; doing?: string;
};

type Source = { kind?: string; tool?: string; span_id?: string; status?: string | null; allowed?: number | null;
               input_summary?: string; reason?: string; why?: string; exit?: number; ran_ms?: number; doing?: string };

/** A call's statuses that are a wait, not a try: held on a card, or parked for the owner. Both write `allowed: 0`, and neither ran, was refused or failed (`core/types.py` WAITS;
 *  `frontend/tests/refused-everywhere.test.tsx` holds the two lists to one table). */
export const WAITS: readonly string[] = ["needs_approval", "parked"];

/** THE ONE RULE FOR A REFUSED CALL, the chat's "Refused" row and Activity's Refused reading alike (`core/runs/toolrefused.is_refused` is its twin): `allowed` is 0, whatever the status,
 *  unless the status is a wait. A critic's "sent back" call is refused; a card is not. */
export const isRefused = (call: { allowed?: number | null; status?: string | null }): boolean => call.allowed === 0 && !WAITS.includes(call.status ?? "");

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
  return calls.filter((row, i) => !(row.status === "needs_approval" && row.span_id && (last.get(row.span_id) ?? i) > i))
    .map((row) => ({ tool: row.tool ?? "", status: row.status, allowed: row.allowed, about: row.input_summary, ...(row.reason ? { reason: row.reason } : {}),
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
  if (call.status === "needs_approval") {
    return waiting ? { word: "Waiting", tone: "signal" } : { word: "Asked", tone: "neutral" };
  }
  if (call.status === "parked") return { word: "Parked", tone: "neutral", note: "waits for you" };
  if (isRefused(call)) return { word: "Refused", tone: "stop", note: reasonOf(call) ?? NOT_RUN };
  if (call.status === "skipped") return { word: "Skipped", tone: "neutral", note: NOT_RUN };
  const took = call.ran_ms != null ? { took: formatDuration(call.ran_ms) } : {};
  if (call.exit) return { word: "Failed", tone: "stop", note: `exit ${call.exit}`, ...took };
  if (call.status && call.status !== "ok" && call.status !== "running") {
    if (call.reason === KEY_REFUSED_REASON) return { word: KEY_REFUSED.tag, tone: "stop" };
    return { word: "Failed", tone: "stop", ...(call.reason ? { note: call.reason.replace(/_/g, " ") } : {}), ...took };
  }
  return { word: call.allowed === 1 && !took.took ? "Allowed" : "Ran", tone: "neutral", ...took };
}
