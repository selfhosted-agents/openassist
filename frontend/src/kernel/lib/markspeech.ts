/* WHEN THE MARK SPEAKS (`docs/specs/feel.md`, "Accessibility"): one polite live region, and a rule for what goes into it. It speaks on entering waiting, done, stopped and offline, and on coming
 * back online; never a thought, a tool beat or a note. At most one message in ten seconds, except waiting and offline, which are never held back. On the chat page of the turn
 * being watched only waiting and offline speak, because the thread has its own live line. A pure function over the state last seen, so the whole rule is one table to test.
 */
import type { MarkState } from "./markstate";

/** The least time between two messages that are not waiting or offline. */
export const MIN_GAP_MS = 10_000;

const SPOKEN: ReadonlySet<MarkState> = new Set(["waiting", "done", "stopped", "offline"]);
const NEVER_HELD: ReadonlySet<MarkState> = new Set(["waiting", "offline"]);

/** The state last seen, and when a message was last spoken (0 for never). */
export type Heard = { state: MarkState; spoke: number };

/** What to say on moving to `state`: the now line (`line`), the words for coming back (`back`), or nothing, and what was seen after. */
export function speak(was: Heard, state: MarkState, now: number, onChat: boolean): { say: "line" | "back" | null; next: Heard } {
  if (state === was.state) return { say: null, next: was };
  const seen = { state, spoke: was.spoke };
  if (SPOKEN.has(state)) {
    if (!NEVER_HELD.has(state) && (onChat || now - was.spoke < MIN_GAP_MS)) return { say: null, next: seen };
    return { say: "line", next: { state, spoke: now } };
  }
  return was.state === "offline" ? { say: "back", next: { state, spoke: now } } : { say: null, next: seen };
}
