/* What the owner can do to a claim on any page that lists claims: pin it, unpin it, reword it, forget it (a sheet that lists what goes with it), move it. Each verb is a
 * call to `/memory/claims/{id}/…`, told in one line (`say`, with the trace that undoes it when it wrote anything) and followed by `changed`, so the page reads again.
 * A refusal is told in its own sentence; a claim that moved or went since the page read it reads again. Memory's Stored page and a space's Memory tab share this. */
import { Suspense, lazy, useRef, useState, type ReactNode } from "react";

import type { Claim, ClaimAnswer } from "../../../contract/wire";
import { api, ApiError } from "../../lib/api";
import type { Acts } from "./ClaimRow";
import { FORGET, SAID } from "./words";

const ForgetSheet = lazy(() => import("./ForgetSheet"));
const MoveSheet = lazy(() => import("./MoveSheet"));

/** One line of what happened. `trace` is the memory change an Undo reverts. */
export type Told = { text: string; trace?: string | null; bad?: boolean };

/** The sentence a refused verb is told in. */
export function refusal(error: unknown): string {
  if (error instanceof ApiError && error.code === "changed")
    return "That note changed since this page loaded, so nothing was written. It is shown again as it now reads.";
  if (error instanceof ApiError && error.code === "gone")
    return "That fact is no longer there: an edit or a move gives it a new identity. The list is read again.";
  return error instanceof Error ? error.message : String(error);
}

export function useClaimActs(say: (told: Told) => void, changed: () => void): { acts: Acts; sheets: ReactNode } {
  const [forgetting, setForgetting] = useState<Claim | null>(null);
  const [moving, setMoving] = useState<Claim | null>(null);
  const reworded = useRef<string | null>(null);

  async function verb(go: () => Promise<ClaimAnswer>, text: string | ((done: ClaimAnswer) => string)): Promise<boolean> {
    try {
      const done = await go();
      say({ text: typeof text === "string" ? text : text(done), trace: done.trace_id });   // null: it wrote nothing, so there is nothing to undo
      changed();
      return true;
    } catch (e) {
      say({ text: refusal(e), bad: true });
      if (e instanceof ApiError && (e.code === "changed" || e.code === "gone")) changed();
      return false;
    }
  }
  const acts: Acts = {
    pin: async (c) => { await verb(() => api<ClaimAnswer>(`/memory/claims/${c.id}/pin`, { method: "POST" }), SAID.pinned); },
    unpin: async (id) => { await verb(() => api<ClaimAnswer>(`/memory/claims/${id}/unpin`, { method: "POST" }), SAID.unpinned); },
    reword: (c, text) => verb(async () => {
      const done = await api<ClaimAnswer>(`/memory/claims/${c.id}`, { method: "PATCH", body: { text, expect_sha256: c.sha256 } });
      reworded.current = done.claim.id;
      return done;
    }, SAID.reworded),
    forget: setForgetting,
    move: setMoving,
    reworded,
  };
  const sheets = (
    <Suspense fallback={null}>
      {forgetting ? (
        <ForgetSheet claim={forgetting} onClose={() => setForgetting(null)} onForget={async (c, phrases) => {
          const go = () => api<ClaimAnswer>(`/memory/claims/${c.id}/forget`, { method: "POST", body: { phrases } });
          if (await verb(go, (done) => FORGET.done(done.remains))) setForgetting(null);
        }} />
      ) : null}
      {moving ? (
        <MoveSheet claim={moving} onClose={() => setMoving(null)} onPick={async (target) => {
          if (await verb(() => api<ClaimAnswer>(`/memory/claims/${moving.id}/move`, { method: "POST", body: target }), SAID.moved)) setMoving(null);
        }} />
      ) : null}
    </Suspense>
  );
  return { acts, sheets };
}
