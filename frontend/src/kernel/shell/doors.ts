/* WHICH DOORS THE RAIL LEAVES OUT: a slot of `LATER_SLOTS` (Tasks, Spaces) is no door until the owner has one or has opened its page. The one place for that rule: the rail
 * draws `railDoors` less these. The phone needs no rule, since its bar has no tab for either, and More, Settings and ⌘K always offer both.
 *
 * NOTHING IS READ FOR IT: the spaces are the shell's own list (`useSpaces`) and the tasks are a number on the stream's `counts` frame, the owner's tasks and never the shipped jobs.
 * An answer still on its way draws no door, so none is drawn and then taken away; a read that FAILED draws it, since "you have none" was never said.
 *
 * A door once wanted is kept in this browser (`oa.doors.v1`, as `panePrefs.ts` keeps the widths), so it is there from the first frame of the next load and does not leave with the
 * last task. Another browser shows it as soon as there is a task or a space. */
import { useEffect, useSyncExternalStore } from "react";

import { LATER_SLOTS, type SlotId } from "../../contract";
import type { Spaces } from "../lib/spaces";
import { useStream } from "../lib/stream";

export const DOORS_KEY = "oa.doors.v1";

function read(): readonly SlotId[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(DOORS_KEY) || "[]");
    return Array.isArray(raw) ? LATER_SLOTS.filter((slot) => raw.includes(slot)) : [];
  } catch {
    return [];
  }
}

let current: readonly SlotId[] | null = null;
const listeners = new Set<() => void>();

/** The doors this browser keeps, read once and then held in memory. */
function openedDoors(): readonly SlotId[] {
  current ??= read();
  return current;
}

function keepDoor(slot: SlotId): void {
  if (openedDoors().includes(slot)) return;
  current = [...openedDoors(), slot];
  try { localStorage.setItem(DOORS_KEY, JSON.stringify(current)); } catch { /* a browser that keeps nothing keeps the door until the page is left */ }
  for (const listener of listeners) listener();
}

/** Forget what this tab read, so the next read asks the browser again (a test's reload). */
export function rereadOpenedDoors(): void {
  current = null;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** What is known of the owner's own tasks or spaces. `waiting` is not an answer, and `failed` is not "none". */
type Has = "some" | "none" | "waiting" | "failed";

const hasSpaces = ({ rows, error }: Spaces): Has => (rows?.length ? "some" : error ? "failed" : rows ? "none" : "waiting");

function useHasTasks(): Has {
  const { counts, link } = useStream();
  if (counts.tasks !== undefined) return counts.tasks > 0 ? "some" : "none";
  /* A frame that came without the number is a store the server could not read; no frame at all is a failure only once the stream is in trouble. */
  return counts.approvals !== undefined || link.state === "degraded" || link.state === "down" ? "failed" : "waiting";
}

/** The slots the rail does not draw now. `lit` is the slot of the page being read: its door is always drawn, and being there is what opening it means. */
export function useHiddenDoors(lit: SlotId | undefined, spaces: Spaces): readonly SlotId[] {
  const opened = useSyncExternalStore(subscribe, openedDoors, openedDoors);
  const has: Partial<Record<SlotId, Has>> = { tasks: useHasTasks(), spaces: hasSpaces(spaces) };
  const wanted = LATER_SLOTS.filter((slot) => slot === lit || has[slot] === "some");
  useEffect(() => { wanted.forEach(keepDoor); });          // every commit: keeping a door already kept does nothing
  return LATER_SLOTS.filter((slot) => !opened.includes(slot) && !wanted.includes(slot) && has[slot] !== "failed");
}
