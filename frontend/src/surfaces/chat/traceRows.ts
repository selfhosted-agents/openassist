/* THE INLINE TRACE'S ROWS, derived from the steps a turn already holds. Pure: steps in, rows
 * out, nothing fetched. Lazy with the section that draws them (`TraceSection.tsx`), because
 * none of it is worth a byte before a reader unfolds a trace.
 *
 * A ROW SAYS ONLY WHAT THE READ CARRIES. A tool's egress, a rule's name, a critic's verdict
 * and the sizes of the prompt's sections are not on `GET /runs/{id}/trace`, so a row with no
 * such field leaves it out: `where` is `null` for a tool that ran in no box, `rule` is
 * absent until a card that names one is known, and nothing here is typed in to fill a gap.
 */
import { maskedLike } from "../../kernel/lib/boxmask";
import { num, usd } from "../../kernel/lib/format";
import { isParked } from "../../kernel/lib/parked";
import { pluginOf } from "../../kernel/lib/pluginName";
import { decidedAs } from "../../kernel/shell/decisionRecords";
import { criticWords } from "../../kernel/shell/words";

import { stayed } from "./Timeline";
import { usageMissing } from "./contextFacts";
import { neverLeft } from "./receiptFacts";
import { deciderWords } from "./words";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { isFailure, isHeldCall, isParkedCall, isRecorded, isRefusal, NOT_RECORDED, OUTCOMES, wasRefused } from "../../kernel/lib/calls";

import type { Approval, TraceStep } from "../../contract/wire";
import { sideCallLabel, sideCallSetting } from "../../kernel/lib/sidecalls";
import type { TraceDial, TraceFilter, TraceRow } from "../../kernel/lib/traceshape";

/** Where a call ran, or `null` when the call recorded nothing about it (an older stored row, a call with no client behind it): an unplaced call is drawn in neither colour,
 *  as `receiptFacts` names it under neither Left nor Stayed. The provider's name says nothing of where it ran. */
function placed(step: { local?: boolean; kind?: string; timings?: unknown }): "here" | "sent" | null {
  if (step.local == null) return null;
  return stayed(step) ? "here" : neverLeft(step) ? null : "sent";
}

type CallStep = Extract<TraceStep, { kind: "model_call" | "model_skip" }>;
type ToolStep = Extract<TraceStep, { kind: "tool_call" }>;

const timed = (s: TraceStep): s is CallStep | ToolStep =>
  (s.kind === "model_call" || s.kind === "model_skip" || s.kind === "tool_call") && !!s.ts;

/** What a trace row says of a page that held instructions for an assistant (`ignored`), beside the one line under the answer. */
export const PAGE_HELD = "it held instructions for an assistant; the page reader kept them from the chat model, and they were not followed";

/** A failure's reason in words ("model unavailable"), from the step's own `reason`. */
const words = (reason: string): string => reason.replace(/_/g, " ");

function toolVerdict(step: ToolStep): Pick<TraceRow, "verdict" | "stop" | "needs"> {
  if (isHeldCall(step)) {
    const decided = decidedAs(step);
    if (!decided) return { verdict: OUTCOMES.held.verdict, stop: false, needs: true };
    const by = decided.unverified || decided.closed ? null : deciderWords(step.decided_by);
    return { verdict: `${decided.words}${by ? ` by ${by}` : ""}`, stop: decided.tone === "stop",
             needs: false };
  }
  // A CALL THAT ONLY LOADED ITS TOOL ran nothing and was decided by nobody: neither a failure nor a wait.
  if (isLoaded(step)) return { verdict: OUTCOMES.loaded.verdict, stop: false, needs: false };
  if (isRefusal(step)) return { verdict: OUTCOMES.refused.verdict, stop: true, needs: false };
  // A TASK'S STEP THE SENTINEL KEPT FOR THE MORNING waits on the owner: it is not a failure, so it is not drawn as one.
  if (isParkedCall(step)) return { verdict: OUTCOMES.parked.verdict, stop: false, needs: true };
  if (isFailure(step) || step.outcome === "skipped") {
    const why = step.reason ? ` · ${words(step.reason)}` : "";
    return { verdict: `${words(step.status)}${why}`, stop: true, needs: true };
  }
  if (!isRecorded(step)) return { verdict: NOT_RECORDED.verdict, stop: false, needs: false };
  return { verdict: step.allowed === 1 ? OUTCOMES.ran.verdict : "no gate decision", stop: false,
           needs: false };
}

function argsOf(step: ToolStep): string | undefined {
  if (step.input !== undefined && step.input !== null) {
    return typeof step.input === "string" ? step.input : JSON.stringify(step.input, null, 2);
  }
  return step.input_summary || undefined;
}

export function callOut(step: CallStep): string {
  if (usageMissing(step)) return "usage not reported";
  const bits = [`${num(step.tokens_in)} in / ${num(step.tokens_out)} out`];
  if (step.cache_read) bits.push(`${num(step.cache_read)} cached`);
  if (step.cost) bits.push(usd(step.cost));
  return bits.join(" · ");
}

export type Derived = { rows: TraceRow[]; totalMs: number };

/** The rows for `steps` under `dial`. `approvals` are the cards this tab knows, matched to a
 *  held call by its span: the one place a rule and a reason for the hold are carried. */
export function traceRows(steps: TraceStep[], dial: TraceDial,
                          approvals: readonly Approval[] = []): Derived {
  const clocked = steps.filter(timed);
  const origin = clocked.length
    ? Math.min(...clocked.map((s) => s.ts - (s.latency_ms || 0))) : 0;
  const totalMs = clocked.length ? Math.max(...clocked.map((s) => s.ts)) - origin : 0;
  const at = (s: CallStep | ToolStep) => Math.max(0, s.ts - (s.latency_ms || 0) - origin);
  const settled = steps.some((s) => s.kind === "answer");
  const everything = dial === "everything";
  const rows: TraceRow[] = [];
  let memoryDone = false;
  let promptDone = false;
  const memory = steps.find((s) => s.kind === "memory");
  const prompt = steps.find((s) => s.kind === "prompt");
  /* THE COMPOSED PROMPT, as the page's prompt rows draw it: the words while the owner keeps
     them, else why not. Absent from a read that says neither. */
  const putPrompt = () => {
    if (promptDone || !everything || !prompt || prompt.kind !== "prompt") return;
    if (!prompt.system && !prompt.retention) return;
    promptDone = true;
    rows.push({
      key: `s${prompt.seq}`, kind: "prompt", name: "prompt · composed", line: "prompt",
      sub: true, held: false, child: false, where: "here", stop: false, needs: false,
      verdict: prompt.system ? "kept"
        : /^retention off/.test(prompt.retention ?? "") ? `kept · ${prompt.retention}`
          : prompt.retention ?? "—",
      atMs: 0, durMs: 0, tokens: null, step: prompt, out: prompt.system ?? prompt.retention,
    });
  };
  const putMemory = () => {
    if (memoryDone || !everything || !memory || memory.kind !== "memory") return;
    memoryDone = true;
    const claims = memory.items.filter((i) => i.reason !== "head").length;
    rows.push({
      key: `s${memory.seq}`, kind: "prompt", name: "prompt · memory block", line: "prompt",
      sub: true, held: false, child: false, where: "here", verdict: "in the prompt",
      stop: false, needs: false, atMs: 0, durMs: 0, tokens: null, step: memory,
      out: `read ${claims} claim${claims === 1 ? "" : "s"}`
        + (memory.bytes != null ? ` · ${num(memory.bytes)} bytes` : ""),
    });
  };
  steps.forEach((step, i) => {
    if (step.kind === "model_call" || step.kind === "model_skip") {
      const skip = step.kind === "model_skip";
      const next = steps.slice(i + 1).find((s) => s.kind !== "thinking" && s.kind !== "memory"
        && !(s.kind === "model_call" && s.status === "resumed"));
      const side = sideCallLabel(step);
      const role = skip ? "skipped" : next?.kind === "tool_call" ? "plan" : settled ? "answer" : "";
      /* EVERYTHING THE CALL READ AND WROTE: `tokens_in` is only the part not from the cache, so the cached part is added back, as the blocks under the trace count it. */
      const tokens = step.tokens_in + (step.cache_read || 0) + step.tokens_out;
      const bad = wasRefused(step) || (!!step.status && !["ok", "running", "resumed"]
        .includes(step.status) && !skip);
      rows.push({
        key: `s${step.seq}`, kind: "chat", line: "chat", sub: false, held: false, child: false,
        /* A SIDE CALL LEADS WITH ITS JOB ("safety check · qwen2.5:7b"), so it never reads as the chat model's step. */
        name: side ? `${side} · ${step.model || "a model"}` : `${step.model || "a model"}${role ? ` · ${role}` : ""}`,
        where: skip ? null : placed(step),
        verdict: skip ? "skipped" : bad ? (wasRefused(step) ? "refused" : words(step.status))
          : step.allowed === 1 ? "allowed" : "—",
        stop: bad, needs: bad, atMs: at(step), durMs: step.latency_ms || 0,
        tokens: tokens || null, out: skip ? undefined : callOut(step), step,
        ...(side && !skip ? { setting: sideCallSetting(step)! } : {}),
      });
      if (!step.overhead && !skip) { putPrompt(); putMemory(); }
      return;
    }
    if (step.kind === "thinking") {
      if (!everything) return;
      const parent = rows.find((r) => r.step.kind === "model_call"
        && r.step.span_id === step.parent_id);
      rows.push({
        key: `s${step.seq}`, kind: "thinking", name: "thinking", line: "thinking", sub: true,
        held: false, child: false, where: parent?.where ?? null,
        verdict: step.text ? "kept" : "—",
        stop: false, needs: false, atMs: parent?.atMs ?? 0, durMs: 0, tokens: null,
        out: step.text || undefined, step,
      });
      return;
    }
    if (step.kind === "tool_call") {
      const known = approvals.find((a) => a.span_id === step.span_id);
      const verdict = toolVerdict(step);
      /* A HELD CALL'S ROW HIDES WHAT ITS CARD'S BOX HIDES (`boxmask`): the step holds the raw arguments, the card the gateway's rendering of them. */
      const mask = known ? maskedLike(known) : (text: string) => text;
      const args = argsOf(step);
      rows.push({
        key: `s${step.seq}`, kind: "tool", line: "execute_tool", sub: false,
        name: step.input_summary ? `${step.tool || "a tool"} · ${mask(step.input_summary)}`
          : step.tool || "a tool",
        held: isHeldCall(step), child: !!step.subagents?.length,
        outside: !!step.subagents?.some((task) => task.outside),
        where: step.box ? "box" : null, ...verdict,
        atMs: at(step), durMs: step.latency_ms || 0, tokens: null, args: args && mask(args),
        out: step.says || undefined, box: step.box,
        ...(pluginOf(step.tool) ? { room: pluginOf(step.tool)! } : {}),
        ...(step.hosts?.length ? { hosts: step.hosts } : {}),
        /* THE WALL'S OWN WORDS when this tab holds no card for the call: the stored step's (`core/reads/trace.py`), as the panel shows them. */
        why: step.reason ? mask(words(step.reason)) : known?.reason ? mask(known.reason) : step.why ? mask(step.why)
          : step.ignored ? PAGE_HELD : undefined,
        rule: known?.rule || step.rule || undefined, step,
        ...(isHeldCall(step) && criticWords(known)
          ? { critic: mask(criticWords(known)!) } : {}),
      });
      return;
    }
    if (step.kind === "answer" && !["ok", "running"].includes(step.status)
        && !isParked(step.status)) {
      rows.push({
        key: `s${step.seq}`, kind: "chat", name: "the turn", line: "answer", sub: false,
        held: false, child: false, where: null, verdict: `ended · ${words(step.status)}`,
        stop: true, needs: !["stopped", "cancelled"].includes(step.status), atMs: totalMs, durMs: 0, tokens: null,
        out: step.text || undefined, step,
      });
    }
  });
  putPrompt();
  putMemory();
  return { rows, totalMs };
}

/** Whether a row survives the chip and the search box. */
export function passes(row: TraceRow, filter: TraceFilter, query: string): boolean {
  const kept = filter === "all" || (filter === "tools" && row.kind === "tool")
    || (filter === "model" && row.kind !== "tool")
    || (filter === "policy" && (!!row.rule || row.held))
    || (filter === "box" && row.where === "box");
  return kept && (!query || row.name.toLowerCase().includes(query.toLowerCase()));
}

/** A ruler step in whole seconds: the smallest from a short, readable ladder that keeps the ruler to `across` intervals, which is `across + 1` labels at most. The timeline column is
 *  10rem wide at the narrowest and a label is up to six characters of the mono face ("10 min"), so four intervals is what it holds without the labels running together. */
const LADDER = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200, 14_400, 43_200, 86_400];
/** A tick as a person reads a time: seconds under a minute, minutes under an hour, hours after, whole when the step is (the ladder is). A turn that waited
 *  on a card for eight hours is "8 h", not "28800 s", which ran into its neighbour. */
export function tickWords(ms: number): string {
  const seconds = Math.round(ms / 1000);
  if (seconds > 0 && seconds % 3600 === 0) return `${seconds / 3600} h`;
  if (seconds > 0 && seconds % 60 === 0) return `${seconds / 60} min`;
  return `${seconds} s`;
}

export function ruler(totalMs: number, across = 4): number[] {
  const seconds = LADDER.find((s) => totalMs / 1000 / s <= across) ?? LADDER[LADDER.length - 1]!;
  const ticks: number[] = [];
  for (let t = 0; t <= totalMs; t += seconds * 1000) ticks.push(t);
  return ticks;
}
