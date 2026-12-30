/* THE LINE UNDER AN ANSWER THAT SAYS IT CHANGED SOMETHING WHEN NO TOOL RAN: "No tool ran in this turn, so nothing was changed."
 *
 * A MODEL THAT CANNOT CALL TOOLS PRINTS THE COMMAND INSTEAD (a 7B told "create hello.txt" answered with a fenced `bash` block, no card and no call): that turn reads "No tool was called in this turn,
 * so no command ran and nothing was changed." The rule is the same plain count (no call at all) and a fence that names a shell.
 *
 * A small model told "write the file again" answered "The line has been updated" with a receipt of 0 calls and an untouched file. No wall was crossed (nothing ran, so nothing
 * could be written), but the chat said a write happened. The rule is plain text and counts, never a model's judgement: the turn has NO tool call at all (not one run, held,
 * refused or parked: any row of a call means the turn did something the receipt names, bar one that only loaded its tool), and its answer claims a change, by naming a path or by saying it did a write in the
 * past tense ("I wrote", "has been saved", "successfully created"). A turn that ran a call never shows it. The line is quiet and neutral: it is a fact about the turn, not a warning.
 */
import type { SpanFrame, TraceStep } from "../../contract/wire";
import { isLoaded } from "../../kernel/lib/loadedCall";

import { useSavedToMemory } from "./MemorySaved";

export const NO_TOOL_RAN = "No tool ran in this turn, so nothing was changed.";
export const NO_TOOL_CALLED = "No tool was called in this turn, so no command ran and nothing was changed.";

/** A fenced block whose language names a shell and that holds something: a command written out as text, which nothing ran. A fence with no language is a sample, not a command. Three backticks or more, as the chat draws one (`Markdown.tsx`). */
const SHELL_FENCE = /^[ \t]*`{3,}[ \t]*(?:bash|sh|zsh|shell|console|terminal|powershell|pwsh|cmd)\b[^\n]*\n\s*[^\s`]/im;

/** Does this answer hold a fenced shell command? */
export function printsCommand(answer: string | null | undefined): boolean {
  return SHELL_FENCE.test(String(answer ?? ""));
}

/** An absolute or home path of at least two parts: "/mnt/docs/a.txt", "~/notes/today.md". One segment ("/yes") is not a path. */
const PATH = /(?:^|[\s"'`(])(?:~|\/[\w.-]+)(?:\/[\w.-]+)+/;

/** A write said as done: a past-tense verb of changing something, after "I", "I have", "has been", "was", "successfully", "now" or "just" (so "I can't write", "to update it" and "an
 *  email I'd send" do not count). */
const DONE = /\b(?:I(?:'ve| have)?|has been|have been|had been|was|were|is now|are now|successfully|now|just|already)\s+(?:\w+\s+){0,2}?(?:updated|saved|wrote|written|created|deleted|removed|sent|changed|edited|renamed|overwritten|appended)\b/i;

/** Does this answer claim to have changed something? Code fences are skipped: a path in a sample is not a claim. */
export function claimsChange(answer: string | null | undefined): boolean {
  const text = String(answer ?? "").replace(/```[\s\S]*?```/g, " ");
  return PATH.test(text) || DONE.test(text);
}

type Row = { kind?: string; status?: string | null; allowed?: number | null };

/** Should the line show: the turn's rows hold no tool call of any kind, and the answer claims a change or prints a shell command. */
export function showsNoToolRan(answer: string | null | undefined, rows: readonly (SpanFrame | TraceStep)[] | undefined): boolean {
  return !((rows ?? []) as Row[]).some((row) => row.kind === "tool_call" && !isLoaded(row)) && (claimsChange(answer) || printsCommand(answer));
}

/** Never under a reply that saved to memory: that write is not a tool call row, and "nothing was changed" under "Saved to memory" says two things at once. */
export function NoToolRan({ answer, rows, traceId }: { answer: string | null | undefined; rows: readonly (SpanFrame | TraceStep)[] | undefined; traceId?: string | null }) {
  const savedToMemory = useSavedToMemory(traceId);
  if (savedToMemory || !showsNoToolRan(answer, rows)) return null;
  return <p data-testid="no-tool-ran" role="note" className="m-0 mt-1.5 text-meta text-fg-dimmer">{printsCommand(answer) ? NO_TOOL_CALLED : NO_TOOL_RAN}</p>;
}
