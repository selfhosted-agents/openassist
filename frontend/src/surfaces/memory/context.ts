/* What the Memory shell hands each tab: the totals the head and the tab counts are drawn from, a counter a tab bumps when it has changed
 * memory (so the others read again), and the one line a toast says, with the trace that undoes it. */
import { useOutletContext } from "react-router-dom";

import type { MemoryTotals } from "../../contract/wire";
import type { Resource } from "../../kernel/lib/useResource";

/** One toast line. `trace` is a memory change Undo reverts; `undo` is an Undo of its own, for what is not a memory write (the persona's fields). */
export type Said = { text: string; trace?: string | null; undo?: () => void | Promise<void>; bad?: boolean };

export type MemoryCtx = {
  totals: Resource<MemoryTotals>;
  /** Moves when something on any tab changed memory: a tab reads again when it moves. */
  version: number;
  changed: () => void;
  say: (said: Said) => void;
};

export const useMemory = () => useOutletContext<MemoryCtx>();

/** `GET /memory/pending`: the live held lines. `lineage` is the label a keep would write; `by` is a held supersede's newer claim (its `claim` is the line it would replace). */
export type Held = { line: number; kind: string; claim: string; source_path: string; day: string; lineage: string; posture: string; by?: string };
export type HeldRead = { path: string; count: number; held: Held[] };

/** An upkeep guess built from something read outside: never kept on its own, so it is not one to check, and Suggestions' count leaves it out. A chat's held
 *  write about a person is not one: its lineage says what the chat had read, and the owner's Keep is how it lands (`core/memory/app/pending.decide`). */
export const fromOutside = (h: Pick<Held, "lineage" | "kind">) => h.lineage === "tainted-derived" && !h.kind.startsWith("person ");
