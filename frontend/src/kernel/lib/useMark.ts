/* THE MARK IN REACT: what it draws (`useMark`), and the feeds that are not frames (`useMarkFeeds`), mounted once, by the tray. A frame reaches the store from `applyFrame`; these are
 * the rest of what the spec's table enters and leaves on: the tray's rows, the pending cards, the link, and memory moving under another hand. */
import { useEffect, useRef, useSyncExternalStore } from "react";

import type { MemoryChange } from "../../contract/wire";
import { api } from "./api";
import { current, feed, onMark } from "./markfeed";
import type { MarkView } from "./markstate";
import { useNeedsCards } from "./needsyou";
import { useRevision, useShownLink } from "./stream";
import type { Row } from "./trayitems";

export function useMark(): MarkView {
  return useSyncExternalStore(onMark, current);
}

/** The working rows the mark counts: a built-in upkeep job keeps its row in the tray and leaves the mark alone. */
export const workingKeys = (rows: readonly Row[]): string[] =>
  rows.filter((row) => row.group === "working" && !row.builtin).map((row) => row.trace ?? row.id);

/** Whether a change `GET /memory/changes` lists is one the mark notes: the owner's own write is not news to the owner. */
export const notable = (change: MemoryChange | undefined): change is MemoryChange => change !== undefined && change.by !== "you";

/** Everything the mark reads that is not a frame. `turnsHere` is how many turns this tab has open. */
export function useMarkFeeds(rows: readonly Row[], turnsHere: number): void {
  const cards = useNeedsCards();
  const { shown } = useShownLink();
  const memory = useRevision("memory");
  const ended = useRef(new Set<string>());
  useEffect(() => {
    feed({ on: "rows", working: workingKeys(rows) });
    /* A ROW MOVING TO DONE is the end of a run this tab may not have watched; one it did already blinked (`ended`). */
    for (const row of rows) {
      if (row.group !== "done" || ended.current.has(row.id)) continue;
      ended.current.add(row.id);
      if (!row.builtin) feed({ on: "finished", run: row.trace ?? row.id });
    }
    /* NO STATE OUTLIVES ITS SOURCE: no turn open here and nothing working in the tray's reads. */
    if (turnsHere === 0 && !workingKeys(rows).length) feed({ on: "idle" });
  }, [rows, turnsHere]);
  useEffect(() => feed({ on: "cards", n: cards.length }), [cards]);
  useEffect(() => feed({ on: "link", down: shown === "down" }), [shown]);
  /* THE NEWEST ROW SEEN, so Noted is for a row newer than it: memory's revision also moves for an index, a source or a note no row lists, and the row from last night is not news again. The
   * first read only takes the baseline; undefined until it has. */
  const newest = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    api<MemoryChange[]>("/memory/changes?limit=1").then((changes) => {
      const [row] = Array.isArray(changes) ? changes : [];
      const id = row ? `${row.run}@${row.when}` : null;
      const before = newest.current;
      newest.current = id;
      if (live && before !== undefined && id !== before && notable(row)) feed({ on: "noted", text: row.added[0] });
    }, () => undefined);
    return () => { live = false; };
  }, [memory]);
}
