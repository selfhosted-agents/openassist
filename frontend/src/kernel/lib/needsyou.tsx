/* THE ONE NUMBER: how many things need the owner. The rail's Today badge, the phone's Today tab, the tab title and Today's own line ("3 things need you") all say this number, from
 * one rule, so they cannot disagree (a count that is wrong anywhere is wrong everywhere the owner looks).
 *
 * It is the cards waiting (the night's parked cards counted from the sentinel's files, and none twice), the cards the owner denied whose run is still paused, the plans held for the owner's
 * yes (`GET /waiting/plans`: a plan files no card, and the Overview used to be the only page that said one waited) and the plugins that wait on a token or on a folder (`needsAFolder`, the rule Today's list draws its folder rows by). `null` is "not read yet": nothing is drawn rather than a zero that may be wrong. Today draws the same sum from the reads it already holds (`needsYou`); the shell reads them
 * itself (`useNeedsYou`) so the badge is there on every page, and each read is asked again when the approvals revision moves.
 *
 * IT IS READ ONCE. The shell wraps the app in `NeedsYouProvider`, which makes the five reads one time and hands the number to every `useNeedsYou` below it (the rail, the phone's
 * bars, the tray, the title, Activity's line, the Map and Approvals' own heading), so one revision costs five requests and not twenty, and no two places can show different numbers for
 * a moment. A caller with no provider above it (a page drawn alone) reads for itself.
 */
import { createContext, useContext, useEffect, useMemo, useReducer, type ReactNode } from "react";

import { api } from "./api";
import type { Approval } from "./approvaltypes";
import { nightOf, waitingCount } from "./morning";
import { useHolds, useSendingNow } from "./decidehold";
import { reconcile, useDecidedHere } from "../shell/decisionRecords";
import { useRevision } from "./stream";
import { onRunsSettled } from "./runsended";
import { PARKED_READ } from "./useParked";
import { useResource } from "./useResource";

import type { HeldPlan, ParkedRead } from "../../contract/wire";

type Row = { state?: string; needs_folder?: boolean };

/** A plugin that reads folders and was given none: Today lists it under Needs you, so the number counts it. One that waits on a token is counted for that, once. */
export const needsAFolder = (p: Row): boolean => p.needs_folder === true && p.state !== "needs_secret";

type Reads = { approvals: Approval[] | null; paused: unknown; plans?: unknown; parked: ParkedRead | null; parkedFailed: boolean; plugins: Row[] | null; pluginsFailed?: boolean; held?: ReadonlySet<number> };

/** The cards this tab has answered, as far as the owner can tell: each in its hold for Undo or on its way with none (a password, Always: `lib/decidehold`), and each with a decision record
 *  (`shell/decisionRecords`), which stands from the tap until the server's list stops naming the card, and goes if the tap landed nothing. The number and the mark leave them, so a card whose
 *  decide is posted and not yet read back is not waited on again, and one whose decide was refused is waited on again. */
export function useAnswered(): ReadonlySet<number> {
  const holds = useHolds();
  const sending = useSendingNow();
  const decided = useDecidedHere();
  return useMemo(() => new Set([...holds.map((h) => h.id), ...sending, ...decided]), [holds, sending, decided]);
}

/** The cards waiting, from the approvals read: not one this tab has answered (`useAnswered`), and not one the night parked once that read has answered, which `parked` counts. Null while the approvals are not read. */
function openCards(read: Pick<Reads, "approvals" | "held">, parkedN: number | null): Approval[] | null {
  /* A CARD ANSWERED HERE IS ANSWERED AS FAR AS THE OWNER CAN TELL: the number leaves it at the tap, takes it back if Undo does, and does not take it back when the hold ends and the decide is posted but the approvals read has not moved yet. */
  const open = read.approvals && read.held?.size ? read.approvals.filter((row) => !read.held!.has(row.id)) : read.approvals;
  return open && parkedN !== null ? open.filter((row) => !row.parked) : open;
}

const parkedCount = (read: Pick<Reads, "parked" | "parkedFailed">): number | null => waitingCount(nightOf(read.parkedFailed ? null : read.parked));

/** The cards a run can be waiting on, oldest first: what the mark says it waits for (`lib/nowline`). The plans, the denied calls still paused and the connectors that wait on a token
 *  or a folder count in the number and have no card, so they are not here. */
export function pendingCards(read: Pick<Reads, "approvals" | "held" | "parked" | "parkedFailed">): Approval[] {
  return [...openCards(read, parkedCount(read)) ?? []].sort((a, b) => (a.requested_at ?? a.id) - (b.requested_at ?? b.id));
}

/** The number, from the five reads, or null while one is not read. A parked read that failed leaves the night's cards in the queue and out of the count, so none disappears and none is counted twice. */
export function needsYou(read: Reads): number | null {
  const parkedN = parkedCount(read);
  const rows = openCards(read, parkedN);
  /* A read that failed counts none, as `paused` does: a number that is wrong is worse than one a plan short for a moment. */
  const stuck = (Array.isArray(read.paused) ? read.paused.length : 0) + (Array.isArray(read.plans) ? read.plans.length : 0);
  /* A PLUGINS READ THAT FAILED COUNTS NONE where the caller says so (the shell's one number), as a failed parked read does: left as "not read yet" it kept the number unread
     for good, and the tray said its own fallback (the stream's card count) while Approvals said the cards and the plans, 2 against 1. Today's line passes no
     `pluginsFailed`, so it never claims that nothing needs you over a read it could not make. */
  if (!rows || (!read.plugins && !read.pluginsFailed) || (parkedN === null && !read.parkedFailed)) return null;
  return rows.length + (read.plugins ?? []).filter((p) => p.state === "needs_secret" || needsAFolder(p)).length + (parkedN ?? 0) + stuck;
}

type Read = { value: number | undefined; cards: readonly Approval[] };
/** `null` is "no provider above": the hook then reads for itself. */
const Shared = createContext<Read | null>(null);

const NO_CARDS: readonly Approval[] = [];

/** The five reads and the sum. With `skip` it asks nothing and says nothing: the caller has the number from above. */
function useNeedsYouRead(skip: boolean): Read {
  /* A TURN OF THIS TAB PAUSED OR ENDED (`lib/runsended`): its card, or its plan, is on the server before its `done` is, so the number is read then and a
     card on screen is never one the count does not hold yet. */
  const [settled, settle] = useReducer((n: number) => n + 1, 0);
  useEffect(() => (skip ? undefined : onRunsSettled(settle)), [skip]);
  const approvalsRev = `${useRevision("approvals")}:${settled}`;
  const runsRev = useRevision("runs");
  const none = <T,>(): Promise<T | null> => Promise.resolve(null);
  const parked = useResource<ParkedRead | null>(() => (skip ? none<ParkedRead>() : api<ParkedRead>(PARKED_READ)), [approvalsRev, runsRev, skip]);
  const approvals = useResource<Approval[] | null>(() => (skip ? none<Approval[]>() : api<Approval[]>("/approvals")), [approvalsRev, skip]);
  const paused = useResource<Approval[] | null>(() => (skip ? none<Approval[]>() : api<Approval[]>("/approvals?state=paused")), [approvalsRev, skip]);
  const plans = useResource<HeldPlan[] | null>(() => (skip ? none<HeldPlan[]>() : api<HeldPlan[]>("/waiting/plans")), [approvalsRev, runsRev, skip]);
  const plugins = useResource<Row[] | null>(() => (skip ? none<Row[]>() : api<Row[]>("/plugins")), [approvalsRev, skip]);
  const all = (value: unknown): Row[] | null => (Array.isArray(value) ? (value as Row[]) : null);
  const answered = useAnswered();
  /* A TAP WHOSE FATE WAS NOT KNOWN is settled by the next approvals read that succeeds: a card it still lists waits again (`decisionRecords.reconcile`). */
  useEffect(() => {
    if (!skip && approvals.error === null && Array.isArray(approvals.data)) reconcile(new Set(approvals.data.map((row) => row.id)));
  }, [skip, approvals.data, approvals.error]);
  const cards = useMemo(() => (skip ? NO_CARDS : pendingCards({ approvals: all(approvals.data) as Approval[] | null, parked: parked.data, parkedFailed: parked.error !== null,
                                                                 held: answered })), [skip, approvals.data, parked.data, parked.error, answered]);
  if (skip) return { value: undefined, cards };
  return { cards, value: needsYou({ approvals: all(approvals.data) as Approval[] | null, paused: paused.data, plans: plans.data, parked: parked.data, parkedFailed: parked.error !== null,
                                    plugins: all(plugins.data), pluginsFailed: plugins.error !== null, held: answered }) ?? undefined };
}

/** The shell's one read of the number. */
export function NeedsYouProvider({ children }: { children: ReactNode }) {
  const read = useNeedsYouRead(false);
  return <Shared.Provider value={read}>{children}</Shared.Provider>;
}

/** The number from the provider above and nothing else: undefined with none, and while it has not answered. For a page that holds reads of its own to fall back on (Approvals' line under its title). */
export function useSharedNeedsYou(): number | undefined {
  return useContext(Shared)?.value;
}

/** The number for the shell: undefined until every read has answered, so the badge draws nothing rather than a guess. */
export function useNeedsYou(): number | undefined {
  const shared = useContext(Shared);
  const own = useNeedsYouRead(shared !== null);
  return shared !== null ? shared.value : own.value;
}

/** The cards waiting, oldest first, from the provider above: empty with none, and until its reads have answered. The mark waits for these and nothing else. */
export function useNeedsCards(): readonly Approval[] {
  return useContext(Shared)?.cards ?? NO_CARDS;
}
