/* "THIS TURN", for the mark's panel (`docs/specs/feel.md`, "The three-layer tap"): the run that set the mark's state; with none, this tab's last finished turn for ten minutes; then
 * none, and the panel opens on its groups. */
import type { MarkView } from "./markstate";
import type { Turn } from "./turntypes";

/** How long a finished turn is still "this turn". */
export const RECENT_MS = 10 * 60_000;

/** The run, by trace id, and the turn this tab holds for it when it has frames for it (a run it has none for is read from its trace). */
export type ThisTurn = { trace: string; turn?: Turn };

export function thisTurn(view: MarkView, turns: readonly Turn[], now: number): ThisTurn | null {
  if (view.by) return { trace: view.by, turn: turns.find((t) => t.traceId === view.by) };
  const last = [...turns].reverse().find((t) => t.traceId && t.state !== "running" && now - (t.startedMs + (t.tookMs ?? 0)) < RECENT_MS);
  return last?.traceId ? { trace: last.traceId, turn: last } : null;
}
