/* WHAT A DECIDED CARD LEAVES BEHIND, kept by trace: the record of each tap (the quiet line, or the server's own sentence for a tap that changed
 * nothing), the transient notice of a tap, the email being edited, and the read that brings the records back after a reload. */
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";

import type { DecidedVia } from "../../contract/wire";
import { api } from "../lib/api";
import { askTitle } from "../lib/askTitle";
import type { Named } from "../lib/pluginName";
import type { Approval, DecideResult, HistoryPage } from "../lib/approvaltypes";
import { PAUSED } from "../lib/stillpaused";
import { announceGrowth } from "../lib/threadGrowth";
import { clock } from "../ui/clock";
import { errorText } from "../ui/feedback";
import { Shown } from "../ui/Shown";
import { isHostCard } from "./cardWords";
import { DecidedMail, type Edit } from "./MailCard";
import { amendedMail, snapshotOf, type MailSnapshot } from "./mailfields";

/** `mark` is "Allow for this task" on a private-data card (the `mark` scope also grants the name or line the card named); its record never
 *  says "allowed once". `each` is the unscoped one-call approve of a card that starts something. `chat` and `chat-prefix` are their own
 *  decide scopes. */
export type Verb = "once" | "run" | "mark" | "always" | "deny" | "each" | "chat" | "chat-prefix";
/** `dead`: the server's own sentence for a tap that changed NOTHING (withdrawn, a lost race, the turn process unreachable, or a 409 on a
 *  withdrawn card). It REPLACES `recordWords`, which would claim a decision took effect. Not set for an executed grant's own
 *  `resumed: false` success (`DEAD_STATUSES`). */
export type DecisionRecord = {
  id: number; verb: Verb; at: number; dead?: string;
  /** What the card asked, in its own short words (`askTitle`), so the decided card that stays in the chat says what was decided, not only how and when. */
  what?: string;
  /** A Deny that was recorded and could not carry its run on: tapping Deny again asks the console to try the run once more. Never set on an Allow. */
  retry?: boolean;
  /** A model address the owner allowed (`isHostCard`): it stays allowed until it is revoked, so its record never says "once". */
  stands?: true;
  /** A mail card's decision, kept with the email it was about so the thread can draw it decided; `landed` is when this tab recorded it. */
  mail?: MailSnapshot; landed?: number;
};

/** The `DecideResult.status` values of a `resumed: false` 200 that mean the tap did NOT land; any other status there is an executed
 *  grant's success. */
export const DEAD_STATUSES = new Set(["withdrawn", "running", "failed"]);

export const VERB_WORDS: Record<Verb, string> = {
  once: "allowed once", run: "allowed for this task", mark: "allowed for this task", always: "always allowed", deny: "denied", each: "allowed once",
  chat: "allowed for this chat", "chat-prefix": "allowed for this chat",
};

/** The verbs whose tap wrote a grant that outlives the call: the record's words are a button that opens the call, the grant and Revoke (`GrantChip`). */
export const GRANTING: ReadonlySet<Verb> = new Set<Verb>(["run", "mark", "chat", "chat-prefix"]);

/** The verb a decided row's `scope` names. */
export function verbOfScope(scope: string | null | undefined): Verb {
  return scope === "run" || scope === "mark" || scope === "always" || scope === "chat" || scope === "chat-prefix" ? scope : "once";
}

export function recordWords(record: DecisionRecord): string {
  return record.stands && record.verb === "once" ? "allowed until you revoke it" : VERB_WORDS[record.verb];
}

/** What a tap says while its Undo time runs, and until the server answers: the decision is the owner's, not yet the record's, so no word here claims it landed
 *  (the toast, the queue's mark and the card's line all read these, and `VERB_WORDS` takes over when it did). */
const HELD_WORDS: Record<Verb, string> = {
  once: "allowing once", run: "allowing for this task", mark: "allowing for this task", always: "allowing always", deny: "denying", each: "allowing once",
  chat: "allowing for this chat", "chat-prefix": "allowing for this chat",
};

/** `HELD_WORDS` for this card: a model address stays allowed until it is revoked, as its button says (`cardVerbs`). */
export const heldWords = (verb: Verb, row: Approval): string => (verb === "once" && isHostCard(row) ? "allowing until you revoke it" : HELD_WORDS[verb]);

/** The three fields that say how a paused call was closed — on a `tool_call` step, stored
 *  (`steps_of`) or live (`applyDecision`). */
export type PauseDecision = {
  decision?: "approved" | "denied" | "expired" | null;
  decided_via?: DecidedVia;
  scope?: "once" | "run" | "mark" | "always" | "chat" | "chat-prefix" | null;
  decision_verified?: boolean;
};

/** How a pause was closed, in words. `closed`: nobody decided it (withdrawn, expired, stopped). `tone` `stop`: the call did not go
 *  ahead. `unverified`: the row's tag did not verify, so its stamp and its "by" are not shown. */
export type DecidedAs = { words: string; closed: boolean; tone?: "stop"; unverified?: true };

/** THE ONE READING OF A DECIDED PAUSE, for every surface that draws one. `decided_via` is read first: a withdrawn card is stamped
 *  `expired` and a stopped one `denied`. A `null` scope is once. `null` when nothing was decided. */
export function decidedAs(d: PauseDecision): DecidedAs | null {
  if (!d.decision) return null;
  // A row nothing signed is nobody's decision: the room can write `approvals`.
  if (d.decision_verified === false) {
    return { words: "unverified", closed: true, tone: "stop", unverified: true };
  }
  if (d.decided_via === "withdrawn") return { words: "withdrawn", closed: true };
  if (d.decided_via === "stopped") return { words: "stopped", closed: true, tone: "stop" };
  if (d.decided_via === "expired" || d.decision === "expired") {
    return { words: "expired", closed: true, tone: "stop" };
  }
  if (d.decision === "denied") return { words: VERB_WORDS.deny, closed: false, tone: "stop" };
  return { words: VERB_WORDS[verbOfScope(d.scope)], closed: false };
}

const records = new Map<string, DecisionRecord[]>();
const listeners = new Set<() => void>();
/** The ids of every card with a record, whichever trace it belongs to, less the cards the server still lists as waiting after a tap whose fate it could not tell (`stillWaiting`): rebuilt when
 *  a record moves, so a reader can hold it between changes. */
let decided: ReadonlySet<number> = new Set();
/** TAPS WHOSE FATE IS NOT KNOWN: the answer never came and the card could not be read back (`useCardDecide`). They stand as answered until the next read of the approvals that succeeds, which says. */
const unresolved = new Set<number>();
/** Of those, the cards that read still lists: the record's line stands (the card offers no verbs), but the number and the mark wait on the card again, as the server says it waits. */
const stillWaiting = new Set<number>();

/** A record was set or taken off: the ids are read again, and everyone listening is told. */
function recordsMoved() {
  decided = new Set([...records.values()].flatMap((list) => list.map((r) => r.id)).filter((id) => !stillWaiting.has(id)));
  listeners.forEach((listener) => listener());
}

export function remember(traceId: string, record: DecisionRecord) {
  const kept = (records.get(traceId) || []).filter((r) => r.id !== record.id);
  records.set(traceId, [...kept, record]);
  unresolved.delete(record.id);
  stillWaiting.delete(record.id);
  recordsMoved();
}

/** A tap whose answer never came and whose card could not be read: whether it landed is not known, so the next successful read of the approvals (`reconcile`) is what says. */
export function leftUnresolved(id: number) {
  unresolved.add(id);
}

/** An approvals read that succeeded, with the ids it lists as waiting: a tap left unresolved is settled by it. A card the read no longer lists was decided; one it still lists did not take the tap,
 *  and is waited on again. */
export function reconcile(waiting: ReadonlySet<number>) {
  if (!unresolved.size) return;
  unresolved.forEach((id) => { if (waiting.has(id)) stillWaiting.add(id); });
  unresolved.clear();
  recordsMoved();
}

/** Take a decision's record off again: a tap that was taken back, or that changed nothing. */
export function forget(traceId: string, id: number) {
  records.set(traceId, (records.get(traceId) || []).filter((r) => r.id !== id));
  unresolved.delete(id);
  stillWaiting.delete(id);
  recordsMoved();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/* A TAP'S TRANSIENT OUTCOME lives beside the records, not in the card's state: the card unmounts at the tap, and the POST's answer
 * must reach the card that remounts. Cleared at the next tap. */
const notices = new Map<number, { failed?: string; note?: string; denyOnly?: boolean }>();

export function setNotice(id: number, notice: { failed?: string; note?: string; denyOnly?: boolean } | null) {
  if (notice) notices.set(id, { ...(notices.get(id) || {}), ...notice });
  else notices.delete(id);
  listeners.forEach((listener) => listener());
}

const NO_NOTICE: { failed?: string; note?: string; denyOnly?: boolean } = {};

/* AN EMAIL'S BODY BEING EDITED lives here too, so Undo or a refused edit brings back the owner's words. Cleared once the server took
 * the decision. */
const draftEdits = new Map<number, Edit>();

export function setDraftEdit(id: number, edit: Edit | null) {
  if (edit) draftEdits.set(id, edit); else draftEdits.delete(id);
  listeners.forEach((listener) => listener());
}

export function useDraftEdit(id: number): Edit | null {
  return useSyncExternalStore(subscribe, () => draftEdits.get(id) ?? null);
}

export function useCardNotice(id: number): { failed?: string; note?: string; denyOnly?: boolean } {
  return useSyncExternalStore(subscribe, () => notices.get(id) || NO_NOTICE);
}

const NONE: DecisionRecord[] = [];

export function useDecisionRecords(traceId?: string | null): DecisionRecord[] {
  return useSyncExternalStore(subscribe,
    () => (traceId ? records.get(traceId) || NONE : NONE));
}

/** The ids this tab decided for one trace, read without subscribing (the caller holds one `subscribeDecisions` for its list). */
export function decidedIds(traceId: string | null | undefined): Set<number> {
  if (!traceId) return new Set<number>();
  return new Set((records.get(traceId) || []).map((r) => r.id));
}

/** The ids of the cards this tab has decided and not taken back: a record stands from the tap until a tap that landed nothing forgets it. */
export function useDecidedHere(): ReadonlySet<number> {
  return useSyncExternalStore(subscribe, () => decided);
}

/** One subscription for every decision record. */
export function subscribeDecisions(listener: () => void): () => void {
  return subscribe(listener);
}

/** What a card asked, on one line: the words its toast and its decided card say it in. */
export const whatOf = (row: Approval, plugins: readonly Named[] = []): string => askTitle(row, plugins).replace(/\s+/g, " ").trim();

/** The record a decided row leaves, read back from the server after a reload. */
export function recordOf(row: Approval): DecisionRecord | null {
  if (!row.decided_at || (row.decision !== "approved" && row.decision !== "denied")) return null;
  const verb: Verb = row.decision === "denied" ? "deny" : verbOfScope(row.scope);
  const edited = verb === "deny" || verb === "always" ? null : amendedMail(row);
  return { id: row.id, verb, at: row.decided_at, what: whatOf(row), ...(verb === "once" && isHostCard(row) ? { stands: true as const } : {}), ...(edited ? { mail: snapshotOf(edited, row.tool ?? "", edited.body) } : {}) };
}

/* THE RECORDS SURVIVE A RELOAD: read once per page load from the decided history; a record already held is never overwritten. */
let history: Promise<Approval[]> | null = null;
/* The denied cards whose run is still paused (it waits for a second Deny), so a reload does not draw them as a quiet "denied". */
let stuck: Promise<Approval[]> | null = null;

export function forgetHistory() { history = null; stuck = null; }

function hydrate(traceId: string) {
  history ??= api<HistoryPage>("/approvals?state=history&limit=100")
    .then((page) => page.items || [])
    .catch(() => { history = null; return []; });
  stuck ??= api<Approval[]>("/approvals?state=paused")
    .then((rows) => (Array.isArray(rows) ? rows : []))
    .catch(() => { stuck = null; return []; });
  void Promise.all([history, stuck]).then(([rows, paused]) => {
    const held = records.get(traceId) || [];
    const waiting = paused.filter((row) => row.trace_id === traceId && !held.some((h) => h.id === row.id))
      .map((row): DecisionRecord => ({ id: row.id, verb: "deny", at: row.decided_at ?? 0, dead: PAUSED.line, retry: true }));
    const open = new Set(paused.map((row) => row.id));
    const found = rows.filter((row) => row.trace_id === traceId)
      .map(recordOf).filter((r): r is DecisionRecord => r !== null)
      .filter((r) => !held.some((h) => h.id === r.id) && !open.has(r.id));
    const all = [...found, ...waiting].sort((a, b) => a.at - b.at);
    if (!all.length) return;
    records.set(traceId, [...held, ...all]);
    recordsMoved();
  })
    // An unreadable history is asked again on the next mount.
    .catch(() => { history = null; });
}

/** A Deny whose run could not be carried on, tapped again: the same decide, which tries the run once more; the held call never runs. */
function denyAgain(traceId: string, record: DecisionRecord): void {
  remember(traceId, { id: record.id, verb: "deny", at: record.at, dead: "Trying again…" });
  api<DecideResult>(`/approvals/${record.id}/decide`, { method: "POST", body: { decision: "deny" } })
    .then((out) => {
      if (out.resumed === false && DEAD_STATUSES.has(out.status || "")) {
        remember(traceId, { id: record.id, verb: "deny", at: Date.now(), dead: (out.note ?? out.output) || "recorded; the run is still paused",
                            ...(out.status === "failed" ? { retry: true } : {}) });
      } else remember(traceId, { id: record.id, verb: "deny", at: Date.now() });
    })
    .catch((error: unknown) => remember(traceId, { id: record.id, verb: "deny", at: record.at,
      dead: `Not carried on: ${error instanceof Error ? error.message : String(error)}`, retry: true }));
}

/** The way to tap Deny again on a record that offers it. */
export function DenyAgain({ traceId, record }: { traceId: string; record: DecisionRecord }) {
  return (
    <button type="button" data-testid="deny-again" onClick={() => denyAgain(traceId, record)}
      className="ml-2 inline-flex min-h-8 cursor-pointer items-center rounded-sm border border-line bg-transparent px-2.5 font-sans text-meta font-medium text-fg hover:bg-surface-2 max-nav:min-h-11">
      Deny again
    </button>
  );
}

/** A grant as `GET /approvals/grants` lists it; `approval_id` is the card whose tap wrote it, the join this chip is drawn by. */
type LiveGrant = { id: string; what: string; scope: string; until: number; approval_id?: number | null };

/** "allowed for this task" or "for this chat" AS A BUTTON: it opens the call, the grant that tap wrote (read from the gateway, never from the record) and Revoke,
 *  a route that can only take away. A grant already spent, revoked or run out says so and offers nothing. */
export function GrantChip({ approvalId, words, call = null }: { approvalId: number | string | null; words: string; call?: string | null }) {
  const [open, setOpen] = useState(false);
  const [grants, setGrants] = useState<LiveGrant[] | null>(null);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const id = approvalId === null ? NaN : Number(approvalId);
  const toggle = () => {
    setOpen(!open);
    if (open) return;
    setSaid(null);
    api<{ grants: LiveGrant[] }>("/approvals/grants")
      .then((answer) => setGrants((answer.grants ?? []).filter((g) => g.approval_id === id)))
      .catch((error: unknown) => { setGrants([]); setSaid({ text: `The grant could not be read: ${errorText(error)}`, bad: true }); });
  };
  const revoke = () => {
    if (!grants?.length) return;
    setBusy(true);
    Promise.all(grants.map((g) => api(`/approvals/grants/${encodeURIComponent(g.id)}/revoke`, { method: "POST" })))
      .then(() => { setGrants([]); setSaid({ text: "Revoked. The next such call asks again." }); })
      .catch((error: unknown) => setSaid({ text: `Not revoked: ${errorText(error)}`, bad: true }))
      .finally(() => setBusy(false));
  };
  return (
    <span className="inline">
      <button type="button" data-testid="grant-chip" aria-expanded={open} onClick={toggle}
        className="cursor-pointer rounded-sm border border-line bg-transparent px-1.5 font-sans text-meta text-fg-dim underline decoration-dotted underline-offset-2 hover:bg-surface-2 max-nav:min-h-11">
        {words}
      </button>
      {open ? (
        <span data-testid="grant-panel" className="mt-1 block max-w-[62ch] rounded-sm border border-line bg-surface-2 px-3 py-2 text-meta text-fg-dim">
          {call ? <span className="block [overflow-wrap:anywhere]">The call: <Shown text={call} /></span> : null}
          {grants === null ? <span className="block">Reading the grant…</span>
            : grants.length ? grants.map((g) => (
              <span key={g.id} data-testid="grant-what" className="block [overflow-wrap:anywhere]">
                Allowed: <Shown text={g.what} /> · {g.scope === "chat" ? "for this chat, until Start clean" : `until ${clock(g.until)}`}
              </span>))
            : said ? null : <span className="block">No grant from this tap is in force: it was spent, revoked or ran out.</span>}
          {grants?.length ? (
            <button type="button" data-testid="grant-revoke" onClick={revoke} disabled={busy} aria-busy={busy || undefined}
              className="mt-1 inline-flex min-h-8 cursor-pointer items-center rounded-sm border border-line-hi bg-transparent px-2.5 font-sans text-meta font-semibold text-fg hover:bg-surface-3 disabled:opacity-40 max-nav:min-h-11">
              Revoke
            </button>) : null}
          {said ? <span role={said.bad ? "alert" : "status"} className={`block ${said.bad ? "text-stop" : ""}`}><Shown text={said.text} /></span> : null}
        </span>) : null}
    </span>
  );
}

/** The record's words: a tap that wrote a grant is a `GrantChip`. */
export function RecordWords({ record }: { record: DecisionRecord }) {
  return GRANTING.has(record.verb) ? <GrantChip approvalId={record.id} words={recordWords(record)} call={record.what ?? null} /> : <>{recordWords(record)}</>;
}

/** A decided mail card settles (`.card-settle`) only when its decision landed just now, not when the thread is drawn again later. */
const SETTLE_WINDOW_MS = 1500;

/** The quiet line a decided card leaves behind — or, for a tap that changed nothing, the
 *  server's own words for why (`r.dead`), never the optimistic verb it would otherwise claim.
 *
 *  `deadOnly` is for a surface that already draws the decision itself — the inspector's
 *  Timeline tab, whose decided row is the step's own — so only what a step cannot carry is
 *  added: the sentence for a tap that did not land. Those are only ever this tab's own taps,
 *  so the history is not read for them. */
export function DecisionRecords({ traceId, deadOnly }: {
  traceId?: string | null; deadOnly?: boolean;
}) {
  const kept = useDecisionRecords(traceId);
  useEffect(() => { if (traceId && !deadOnly) hydrate(traceId); }, [traceId, deadOnly]);
  const shown = deadOnly ? kept.filter((r) => r.dead) : kept;
  /* The lines a reload reads back land under the answer after the thread has laid itself out: say so, for a pinned reader. */
  const at = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => announceGrowth(at.current), [shown.length]);
  if (!shown.length) return null;
  return (
    <div ref={at} className="mt-2">
      {shown.map((r) => r.mail && !r.dead ? (
        <DecidedMail key={r.id} mail={r.mail} denied={r.verb === "deny"} at={r.at}
          fresh={Date.now() - (r.landed ?? 0) < SETTLE_WINDOW_MS} />
      ) : (
        /* A COMPACT DECIDED CARD, not a bare "denied · 14:05": what was asked, then how it was decided and when. */
        <div key={r.id} data-testid="approval-decided" className={r.what ? "mt-1 max-w-[62ch] rounded-sm border border-line px-3 py-1.5" : undefined}>
          {r.what ? <p data-testid="approval-decided-what" className="m-0 text-meta text-fg-dim [overflow-wrap:anywhere]"><Shown text={r.what} /></p> : null}
          <p data-testid={r.dead ? "approval-dead" : "approval-record"}
            className={r.retry ? "m-0 mt-1 text-body tnum text-fg" : "m-0 text-meta tnum text-fg-dimmer"}>
            {r.dead ? <Shown text={r.dead} /> : <RecordWords record={r} />} · {clock(r.at)}
            {r.retry && traceId ? <DenyAgain traceId={traceId} record={r} /> : null}
          </p>
        </div>
      ))}
    </div>
  );
}
