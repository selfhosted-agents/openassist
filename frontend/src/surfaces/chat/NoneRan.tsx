/* THE LINE ABOVE AN ANSWER WHOSE STEPS DID NOT RUN (#138): "None of the steps ran: 5 refused, 1 failed. This answer did not come from them."
 *
 * Three chats had every tool call refused or failed and still read "I have successfully navigated to the page"; the receipt below was right and nothing near the answer said so. The line is
 * COUNTED FROM THE TURN'S OWN ROWS, with the one reading the Steps block above it uses (`kernel/lib/calls`: `outcomeOf`), so its numbers are the rows' and it never reads the model's words.
 * A call that waits (held on a card, parked for the owner) is no try: it ran, was refused and failed nowhere, so a turn that only waited gets no line, as `core/jobs/scheduler/honest.verdict`
 * counts a scheduled run. A call that ran, whatever it did, ends the matter: the line is for the turn where none did.
 *
 * ONE MORE FACT FROM THE ROWS: a message that names a page or says "open", "fetch" or "browse", and a turn in which no `web_fetch`, `web_search` or Browser call that loads or reads a page succeeded
 * (including a turn that made no call at all, where a model invented a page's heading), says "No page was opened in this turn." One line at most: when the first one is shown, it already
 * says it. Both are quiet and neutral, facts about the turn and not warnings.
 */
import type { SpanFrame, TraceStep } from "../../contract/wire";
import { callsOf, outcomeOf, WAITS, type Call } from "../../kernel/lib/calls";
import type { Message, Turn } from "../../kernel/lib/turntypes";

import { opensAPage } from "./NoToolRan";

export const NO_PAGE_OPENED = "No page was opened in this turn.";

/** Did this call run: the Steps block says "Allowed" or "Ran" of it. */
const ran = (call: Call): boolean => outcomeOf(call).word === "Allowed" || outcomeOf(call).word === "Ran";

/** How many of a turn's tried calls were refused and how many failed, when none of them ran (and at least one was refused or failed); else null. */
export function noneRan(rows: readonly (SpanFrame | TraceStep)[] | undefined): { refused: number; failed: number } | null {
  let refused = 0, failed = 0;
  for (const call of callsOf(rows)) {
    if (WAITS.includes(call.status ?? "")) continue;
    if (ran(call)) return null;                                          // one call ran: not a turn where nothing did
    const said = outcomeOf(call);
    if (said.word === "Refused") refused += 1;
    else if (said.tone === "stop") failed += 1;
  }
  return refused + failed > 0 ? { refused, failed } : null;
}

/** "None of the steps ran: 5 refused, 1 failed. This answer did not come from them." */
export function noneRanLine(rows: readonly (SpanFrame | TraceStep)[] | undefined): string | null {
  const found = noneRan(rows);
  if (!found) return null;
  const counts = [found.refused ? `${found.refused} refused` : "", found.failed ? `${found.failed} failed` : ""].filter(Boolean).join(", ");
  return `None of the steps ran: ${counts}. This answer did not come from them.`;
}

/** An address the message names (a scheme, `www.`, or a name ending in a common top-level domain), or the verbs for going to a page. A file named `notes.md` is none of them. */
const PAGE_ASKED = /\bhttps?:\/\/\S|\bwww\.\S|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|app|ai|co|edu|gov|info)\b|\b(?:open|fetch|browse|browsing)\b/i;

/** Does this message ask for a page? */
export const asksForAPage = (message: string | null | undefined): boolean => PAGE_ASKED.test(String(message ?? ""));

/** "No page was opened in this turn." when the message asks for a page and no call that loads one succeeded. */
export function noPageLine(message: string | null | undefined, rows: readonly (SpanFrame | TraceStep)[] | undefined): string | null {
  if (!asksForAPage(message)) return null;
  return callsOf(rows).some((call) => opensAPage(call.tool) && ran(call)) ? null : NO_PAGE_OPENED;
}

/** THE OWNER'S WORDS A STORED ANSWER ANSWERS: the question above it (the nearest message that is not one the run read mid-run) and the messages the run read while it worked (a message sent mid-run can be the one that names the page). */
export function askedBefore(messages: Message[], answer: Message): string {
  const above = messages.slice(0, Math.max(messages.findIndex((m) => m.id === answer.id), 0)).reverse().find((m) => m.role === "user" && m.steer !== "read");
  const read = messages.filter((m) => m.role === "user" && m.steer === "read" && m.trace_id && m.trace_id === answer.trace_id).map((m) => m.content);
  return [above?.kind === "followup" ? "" : above?.content, ...read].filter(Boolean).join("\n");
}

/** The same for a turn watched live: its prompt and the messages sent while it worked that the loop has read. */
export function askedOfTurn(turn: Pick<Turn, "prompt" | "steers">): string {
  return [turn.prompt, ...(turn.steers ?? []).filter((steer) => steer.state === "read").map((steer) => steer.text)].filter(Boolean).join("\n");
}

/** The one line, or nothing. `message` is the owner's words this answer answers. */
export function NoneRan({ message, rows }: { message?: string | null; rows: readonly (SpanFrame | TraceStep)[] | undefined }) {
  const steps = noneRanLine(rows);
  const line = steps ?? noPageLine(message, rows);
  if (line === null) return null;
  return <p data-testid={steps ? "none-ran" : "no-page"} role="note" className="m-0 mb-1.5 text-meta text-fg-dim">{line}</p>;
}
