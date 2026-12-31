/* Memory › Changes: what changed in memory, newest first, in a sentence each, with the claims it took out in red and the ones it put in in green,
 * and one tap to undo it. The curator's nightly runs and the owner's own edits are the same kind of row. A run's log never shows here: a run
 * that wrote nothing is one plain line, and its output stays on the run's page, one link away.
 *
 * Revert is offered where it would work. A later change to the same note means this one can no longer be taken back alone, and the row says so. */
import { useState } from "react";
import { Link } from "react-router-dom";

import type { MemoryChange } from "../../contract/wire";
import { api, ApiError } from "../../kernel/lib/api";
import { when } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Icon } from "../../kernel/ui/Icon";
import { Button } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";

import { useMemory } from "./context";
import { Plate, PlateRow, REACH } from "../../kernel/ui/claims/parts";
import { SAID, ranAsRun } from "./words";

const PAGE = 30;
const BY = { curator: "the overnight tidy-up", idle: "after your chat", you: "you", assistant: "the assistant", system: "the system" } as const;

function Diff({ removed, added }: { removed: string[]; added: string[] }) {
  if (!removed.length && !added.length) return null;
  const line = "whitespace-pre-wrap break-words px-2.5 py-1";
  return (
    <div className="mt-2 overflow-hidden rounded-sm border border-line font-mono text-meta" aria-label="what changed">
      {removed.map((t, i) => <div key={`r${i}`} className={`${line} bg-stop-soft text-stop`}><span aria-label="taken out">− </span>{t}</div>)}
      {added.map((t, i) => <div key={`a${i}`} className={`${line} bg-here-soft text-here`}><span aria-label="put in">+ </span>{t}</div>)}
    </div>
  );
}

export default function ChangesTab() {
  const { version, changed, say } = useMemory();
  const revision = useRevision("memory");
  const runs = useRevision("runs");
  const [limit, setLimit] = useState(PAGE);
  const [busy, setBusy] = useState<string | null>(null);
  const rows = useResource<MemoryChange[]>(
    () => api<MemoryChange[]>(`/memory/changes?limit=${limit}`), [limit, revision, runs, version]);

  async function revert(row: MemoryChange) {
    setBusy(row.run);
    try {
      await api(`/memory/changes/${encodeURIComponent(row.run)}/revert`, { method: "POST" });
      say({ text: SAID.reverted });
      changed();
    } catch (e) {
      say({ text: e instanceof ApiError && e.status === 409
        ? "A later change touched the same note, so this one cannot be taken back on its own."
        : e instanceof Error ? e.message : String(e), bad: true });
      rows.reload();
    } finally { setBusy(null); }
  }

  return (
    <div>
      <p className="m-0 mb-4 text-ui text-fg-dim">What it kept after your chats, what the overnight tidy-up changed, and what you changed. One tap undoes any of it.</p>
      <Loaded resource={rows} skeleton={3} skeletonShape="row" read="what changed" firstRun
        empty={{ title: "Nothing has changed yet.", hint: "What it keeps after a chat, what the overnight tidy-up does, and what you change here, lists with one tap to undo it." }}>
        {(list) => (
          <>
            <Plate label="changes">
              {list.map((row) => {
                const wrote = row.added.length + row.removed.length > 0;
                return (
                  <PlateRow key={row.run}>
                    <div className="min-w-0 flex-1">
                      <p className="m-0 break-words text-lead font-medium text-fg">{row.what}</p>
                      <Diff removed={row.removed} added={row.added} />
                      <p className="m-0 mt-2 flex flex-wrap items-center gap-x-2 text-meta text-fg-dimmer">
                        <span>{when(row.when)}</span><span>· {BY[row.by] ?? row.by}</span>
                        {ranAsRun(row) ? (
                          <Link to={`/chat/run/${encodeURIComponent(row.run)}`} className={`text-fg-dim no-underline hover:text-brand ${REACH}`}>· See the run</Link>
                        ) : null}
                      </p>
                    </div>
                    {row.reverted ? (
                      <span className="inline-flex h-5.5 items-center rounded-sm bg-surface-3 px-2 text-meta font-medium text-fg-dim">Reverted</span>
                    ) : wrote || row.revertible ? (
                      <Button line busy={busy === row.run} disabled={!row.revertible}
                        title={row.revertible ? undefined : "A later change touched the same note, so this one cannot be undone on its own"}
                        onClick={() => void revert(row)}>
                        <span className="inline-flex items-center gap-1.5"><Icon name="undo" size={14} />Revert</span>
                      </Button>
                    ) : null}
                  </PlateRow>
                );
              })}
            </Plate>
            {list.length >= limit ? (
              <div className="mt-3"><Button onClick={() => setLimit((n) => n + PAGE)}>Show more</Button></div>
            ) : null}
          </>
        )}
      </Loaded>
    </div>
  );
}
