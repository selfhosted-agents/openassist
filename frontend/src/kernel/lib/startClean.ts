import { useState } from "react";

import { api } from "./api";

/* WHAT START CLEAN SAYS, ONCE, for every place that says it (Advanced's row and the chat's menu): what it does before it is tapped, and what was done after. Two wordings of one act
 * read as two acts. It acts on one conversation: what it read (a page, a connector's answer, the owner's own notes) is dropped, so that stops making it ask; memory is untouched, and the private-data check still reads every
 * search, so a name or number from the notes can still raise a card in any chat, clean or not (docs/specs/read-leak.md, "What it cannot catch"). */
export const START_CLEAN_DOES = "Drops what this chat has read, so that stops making it ask. Names and numbers from your notes can still raise a card. Memory stays.";
export const STARTED_CLEAN = "Started clean. What it had read is dropped; memory is untouched.";

/** Start clean on one conversation (`POST /sessions/{id}/start-clean`). */
export const startClean = (session: string): Promise<unknown> => api(`/sessions/${encodeURIComponent(session)}/start-clean`, { method: "POST" });

/** What a failed Start clean says, wherever it was tapped. */
export const notStartedClean = (error: unknown): string => `It was not started clean: ${error instanceof Error ? error.message : String(error)}`;

/** One tap's Start clean: `go` posts it, `busy` while it runs, `failed` the sentence when it did not, and `done` on success. */
export function useStartClean(session: string, done: () => void): { go: () => void; busy: boolean; failed: string | null } {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const go = () => {
    setBusy(true);
    setFailed(null);
    startClean(session).then(done).catch((e: unknown) => setFailed(notStartedClean(e))).finally(() => setBusy(false));
  };
  return { go, busy, failed };
}
