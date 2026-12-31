/* "Saved to memory: “…” · Undo": a quiet line under a reply that wrote something to memory, saying WHAT it kept, with one tap to take it back.
 *
 * Client-side only: the rows are `GET /memory/changes`, read once for the conversation and matched to a reply by its trace id (`run`), so nothing the server sends with
 * a turn changes. The chip shows whenever that run PUT something in (`added`), quoting the first claim: a write the owner cannot see is a write the owner cannot catch.
 * Undo is offered while the server says one tap reverts it (`revertible`); once a later change touched the same note it cannot be taken back on its own, so the chip
 * says so and links to Memory's Changes instead of vanishing; a write already taken back reads as that. A reply that saved nothing has no chip. It never says anything
 * was replaced: a note is superseded overnight, by the tidy-up, not by this write. */
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { MemoryChange } from "../../contract/wire";
import { api, ApiError } from "../../kernel/lib/api";
import { savedWords } from "../../kernel/lib/savedwords";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";

const LIMIT = 50;

type Saved = { rows: MemoryChange[]; reread: () => void };
const Ctx = createContext<Saved | null>(null);

/** Reads the memory changes once for everything below, again when memory changes and when a turn settles (`settled`, a count the host bumps), so a chip appears when the reply's write lands. */
export function MemorySavedProvider({ settled, children }: { settled: number; children: ReactNode }) {
  const revision = useRevision("memory");
  const [version, setVersion] = useState(0);
  const read = useResource<MemoryChange[]>(() => api<MemoryChange[]>(`/memory/changes?limit=${LIMIT}`), [revision, settled, version]);
  const reread = useCallback(() => setVersion((n) => n + 1), []);
  const rows = answered(read);
  // A reply that is not a list (an older server, a proxy's page) draws no chip: this line is never worth breaking the thread for.
  return <Ctx.Provider value={{ rows: Array.isArray(rows) ? rows : [], reread }}>{children}</Ctx.Provider>;
}

/** Whether this reply's run put something into memory, taken back or not: a write happened, so a line that says nothing was changed would contradict the chip beside it (`NoToolRan`). */
export function useSavedToMemory(traceId?: string | null): boolean {
  const saved = useContext(Ctx);
  const row = traceId ? saved?.rows.find((candidate) => candidate.run === traceId) : undefined;
  return Array.isArray(row?.added) && row.added.length > 0;
}

const NOTHING = () => {};

/** This reply's row of memory changes, if its run made one, and the read again a tap that changed memory asks for (`MemoryAsks.tsx`). */
export function useSaved(traceId?: string | null): { row: MemoryChange | undefined; reread: () => void } {
  const saved = useContext(Ctx);
  return { row: traceId ? saved?.rows.find((candidate) => candidate.run === traceId) : undefined, reread: saved?.reread ?? NOTHING };
}

const STUCK = "A later change touched the same note, so this one cannot be taken back on its own.";

export function MemorySaved({ traceId }: { traceId?: string | null }) {
  const saved = useContext(Ctx);
  const [undone, setUndone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [trouble, setTrouble] = useState<string | null>(null);
  const row = traceId ? saved?.rows.find((candidate) => candidate.run === traceId) : undefined;
  if (undone) return <p data-testid="memory-undone" role="status" className="m-0 mt-1 text-meta text-fg-dimmer">Taken back out of memory.</p>;
  // A row whose `added` is not a list is as malformed as a reply that is not a list of rows: no chip, and the thread is not unmounted for it.
  if (!saved || !row || !Array.isArray(row.added) || row.added.length === 0) return null;
  if (row.reverted) return <p data-testid="memory-undone" className="m-0 mt-1 text-meta text-fg-dimmer" title={row.added.join("\n")}>Saved to memory, then taken back.</p>;

  async function undo() {
    setBusy(true);
    setTrouble(null);
    try {
      await api(`/memory/changes/${encodeURIComponent(row!.run)}/revert`, { method: "POST" });
      setUndone(true);
      saved!.reread();
    } catch (error) {
      setTrouble(error instanceof ApiError && error.status === 409 ? STUCK : error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    /* ONE SENTENCE THAT WRAPS AS TEXT: the quote, then its action held to the quote's last word, so a narrow screen never starts a line with the dot. */
    <p data-testid="memory-saved" className="m-0 mt-1 text-meta text-fg-dimmer [overflow-wrap:anywhere]" title={row.added.join("\n")}>
      Saved to memory: <span data-testid="memory-saved-what" className="text-fg-dim">{savedWords(row.added)}</span>
      <span aria-hidden="true">{" ·"}</span>{" "}
      {row.revertible ? (
        <button type="button" onClick={() => void undo()} disabled={busy}
          className="cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline disabled:cursor-default disabled:no-underline">Undo</button>
      ) : (
        <Link to="/memory/changes" title={STUCK} className="whitespace-nowrap text-meta text-fg-dim underline">Change it in Memory</Link>
      )}
      {trouble ? <span role="alert" className="ml-2 text-stop">{trouble}</span> : null}
    </p>
  );
}
