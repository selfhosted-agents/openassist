/* "Saved to memory: “…” · Undo": a quiet line under a reply that wrote something to memory, saying WHAT it kept, with one tap to take it back.
 *
 * Client-side only: the rows are `GET /memory/changes`, read once for the conversation and matched to a reply by its trace id (`run`), so nothing the server sends with
 * a turn changes. The chip shows whenever that run PUT something in (`added`), quoting the first claim: a write the owner cannot see is a write the owner cannot catch.
 * Undo is offered while the server says one tap reverts it (`revertible`); once a later change touched the same note it cannot be taken back on its own, so the chip
 * says so and links to Memory's Changes instead of vanishing; a write already taken back reads as that. A reply that saved nothing has no chip. It never says anything
 * was replaced: a note is superseded overnight, by the tidy-up, not by this write.
 *
 * "Forgot: “…” · Undo" is the same line for the owner's own "forget …" (`by: you`, claims taken out). A turn that
 * also saved something says both, and its one Undo says it takes back both. A forget that matched no claim changed nothing, so it has no
 * row: the run's own record says it (`FORGOT_NOTHING`, one of the `did` lines), never a guess from the words of the question. */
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

/** The `did` line of a run whose "forget …" matched no claim, word for word as the server says it (`core/agent/loop/presenter.py`). */
export const FORGOT_NOTHING = "Nothing matched; nothing was forgotten.";

/** The footer's lines less the one the chip draws under the same answer (`chip`), so it is said once. */
export function withoutForgot(lines: readonly string[] | undefined, chip: boolean): readonly string[] | undefined {
  return chip ? lines?.filter((line) => line !== FORGOT_NOTHING) : lines;
}

/** What the owner's own forget took out of memory: none for a row anyone else wrote. The forget runs before the turn, so a row that also saved something is still `by: you`. */
function forgotten(row: MemoryChange | undefined): string[] {
  return row?.by === "you" && Array.isArray(row.added) && Array.isArray(row.removed) ? row.removed : [];
}

/** Whether this reply's run put something into memory or forgot something, taken back or not: a write happened, so a line that says nothing was changed would contradict the chip beside it (`NoToolRan`). */
export function useSavedToMemory(traceId?: string | null): boolean {
  const saved = useContext(Ctx);
  const row = traceId ? saved?.rows.find((candidate) => candidate.run === traceId) : undefined;
  return (Array.isArray(row?.added) && row.added.length > 0) || forgotten(row).length > 0;
}

const NOTHING = () => {};

/** This reply's row of memory changes, if its run made one, and the read again a tap that changed memory asks for (`MemoryAsks.tsx`). */
export function useSaved(traceId?: string | null): { row: MemoryChange | undefined; reread: () => void } {
  const saved = useContext(Ctx);
  return { row: traceId ? saved?.rows.find((candidate) => candidate.run === traceId) : undefined, reread: saved?.reread ?? NOTHING };
}

const STUCK = "A later change touched the same note, so this one cannot be taken back on its own.";

const BOTH_UNDONE = "Both taken back: what was forgotten is in memory again, and what was saved is out.";
const BOTH_REVERTED = "Forgot one thing and saved another, then both were taken back.";

export function MemorySaved({ traceId, did }: { traceId?: string | null; did?: readonly string[] }) {
  const saved = useContext(Ctx);
  const [undone, setUndone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [trouble, setTrouble] = useState<string | null>(null);
  const row = traceId ? saved?.rows.find((candidate) => candidate.run === traceId) : undefined;
  const unmatched = did?.includes(FORGOT_NOTHING) ? <p data-testid="memory-forgot-nothing" className="m-0 mt-1 text-meta text-fg-dimmer">{FORGOT_NOTHING}</p> : null;
  const gone = forgotten(row);
  const forgot = gone.length > 0;
  // A row whose `added` is not a list is as malformed as a reply that is not a list of rows: no chip, and the thread is not unmounted for it.
  const kept = Array.isArray(row?.added) ? row.added : [];
  const both = forgot && kept.length > 0;
  if (undone) return <>{unmatched}<p data-testid="memory-undone" role="status" className="m-0 mt-1 text-meta text-fg-dimmer">{both ? BOTH_UNDONE : forgot ? "Put back into memory." : "Taken back out of memory."}</p></>;
  if (!saved || !row || (kept.length === 0 && !forgot)) return unmatched;
  const title = [...gone, ...kept].join("\n");
  if (row.reverted) return <>{unmatched}<p data-testid="memory-undone" className="m-0 mt-1 text-meta text-fg-dimmer" title={title}>{both ? BOTH_REVERTED : forgot ? "Forgotten, then put back into memory." : "Saved to memory, then taken back."}</p></>;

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
    <>{unmatched}<p data-testid={forgot ? "memory-forgot" : "memory-saved"} className="m-0 mt-1 text-meta text-fg-dimmer [overflow-wrap:anywhere]" title={title}>
      {forgot ? <>Forgot: <span className="text-fg-dim">{savedWords(gone)}</span></> : null}{both ? " · " : null}
      {kept.length > 0 ? <>Saved to memory: <span data-testid="memory-saved-what" className="text-fg-dim">{savedWords(kept)}</span></> : null}
      <span aria-hidden="true">{" ·"}</span>{" "}
      {row.revertible ? (
        <button type="button" onClick={() => void undo()} disabled={busy}
          className="cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline disabled:cursor-default disabled:no-underline">{both ? "Undo both" : "Undo"}</button>
      ) : (
        <Link to="/memory/changes" title={STUCK} className="whitespace-nowrap text-meta text-fg-dim underline">Change it in Memory</Link>
      )}
      {trouble ? <span role="alert" className="ml-2 text-stop">{trouble}</span> : null}
    </p></>
  );
}
