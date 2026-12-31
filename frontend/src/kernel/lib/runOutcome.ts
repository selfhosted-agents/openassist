/* HOW A TASK'S RUN ENDED, IN ONE WORD, for every place that says it: Today's card, the Tasks list (the word is what a phone sees, the strip of bars being the desktop's), a task's
 * History and the run's own page. One function, so the four cannot say "Ready", "ok" and "Finished" about the same run again.
 *
 * THE WORD IS THE RECORD'S, never the model's: the occurrence's status as the clock closed it (`core/scheduler/honest.py`), the console's code for why (`core/scheduler/outcomes.py`:
 * `refused` is the safety check saying no, before the run or to every tool it tried) and how many tool calls the run made. A run that ended `ok` having called no tool is "Answered": its
 * words are all it did, and a model that writes "the system refused me" without trying anything is answering, not refused. Refused and Failed are red; Didn't finish and Waiting for you are
 * amber, as the rest of the product's amber means a step the owner can take. */
import { titleOf } from "./pluginName";

/** One bar of a task's strip: `ok`, `failed` (red), `unfinished` (amber: it ran and did not do the work), `parked` (amber: waiting on the owner) or `skipped` (faint: the clock did not run it). */
export type Bar = "ok" | "failed" | "unfinished" | "parked" | "skipped";
export type OutcomeTone = "neutral" | "stop" | "signal";
export type Outcome = { word: string; tone: OutcomeTone; bar: Bar };

/** The occurrence statuses of a run the clock has not finished: the scheduler's own `queued | running`. */
export const LIVE = new Set(["queued", "running"]);
/** The statuses an occurrence ends in when it failed (`core/scheduler/outcomes.FAILED`). */
export const BAD = new Set(["failed", "error", "dead", "refused", "budget_exceeded", "timeout"]);
/** The occurrence status for a run that finished and did not do the work (`core/scheduler/honest.UNFINISHED`). */
export const UNFINISHED = "unfinished";
/** The console's code for a run the safety check refused (`core/scheduler/outcomes.REFUSED`). */
export const REFUSED = "refused";

export const OUTCOME = {
  done: "Finished", answered: "Answered", refused: "Refused", failed: "Failed", unfinished: "Didn't finish", waiting: "Waiting for you", running: "Running", stopped: "Stopped",
} as const;

/** What the record says of one run. `tool_calls` is how many tool calls it made (a held-back tool that was only loaded is none); left out when the read does not say. `parked` is how many of
 *  its steps still wait for the owner's tap, from the sentinel's files. */
export type RunFacts = { status?: string | null; code?: string | null; tool_calls?: number | null; parked?: number };

export function runOutcome({ status, code, tool_calls: calls, parked = 0 }: RunFacts): Outcome {
  const s = String(status ?? "");
  /* A run still going whose step waits for the owner is waiting on the owner, not running. */
  if (s === "needs_approval" || (LIVE.has(s) && parked > 0)) return { word: OUTCOME.waiting, tone: "signal", bar: "parked" };
  if (LIVE.has(s)) return { word: OUTCOME.running, tone: "neutral", bar: "skipped" };
  /* REFUSED IS THE SAFETY CHECK'S NO, by the console's code: a run's own `refused` status is also the router's (the tools fill the window, the day's budget), which is a failure to send. */
  if (code === REFUSED && (BAD.has(s) || s === UNFINISHED)) return { word: OUTCOME.refused, tone: "stop", bar: "failed" };
  if (BAD.has(s)) return { word: OUTCOME.failed, tone: "stop", bar: "failed" };
  if (s === UNFINISHED) return { word: OUTCOME.unfinished, tone: "signal", bar: "unfinished" };
  if (s === "cancelled") return { word: OUTCOME.stopped, tone: "neutral", bar: "skipped" };
  if (s.startsWith("ok")) return { word: calls === 0 ? OUTCOME.answered : OUTCOME.done, tone: "neutral", bar: "ok" };
  const words = s.replace(/_/g, " ").trim();
  return { word: words ? words[0]!.toUpperCase() + words.slice(1) : "Skipped", tone: "neutral", bar: "skipped" };
}

/** The word's colour, the same class on every surface that draws it. */
export const OUTCOME_TEXT: Record<OutcomeTone, string> = { neutral: "", stop: "text-stop", signal: "text-signal" };

/** WHY THE LAST FIRING FAILED, IN THE OWNER'S WORDS, from the CODE the console worked out (`last_code`, `core/scheduler/outcomes.py`): the occurrence's status and the console's own record, never
 *  the text of the run, on every surface that says why (Today's card, the Tasks list, History). A model's sentence that mentions a sentinel or a capability is its own and is said as it is; a refusal by the safety check is not an outage and an outage is not a refusal.
 *  The run's own text is one tap deeper, on the task's page and in History, and never on a row. */
export function plainReason(code: string | null | undefined, plugin?: string | null): string | null {
  switch (code) {
    case "unreachable": return "The safety check could not be reached, so nothing ran. It tries again shortly.";
    case "refused": return "The safety check would not let it start, so nothing ran.";
    case "tools_fill_window": return `${plugin ? `${titleOf(plugin)}'s tools are` : "The tools offered are"} too much for this model to read at once, so nothing was sent.`;
    case "not_on_this_machine": return "This task may only use a model on this machine. Pick one for it in Tasks, or let it use cloud models.";
    default: return null;
  }
}
