/* The status line's reads: what is waiting, what ran today, what was refused and what it cost, and whether anything is running. Every
 * figure is the owner's local day, each is a read's own, and a read that failed draws no figure (`answered`).
 *
 * THE CALLS FIGURE COUNTS WHAT THE LIST UNDER TOOL CALLS SHOWS: the allowed calls of the owner's chats and tasks, by the same rule (`deriveCalls`), so "4 calls allowed today"
 * is never printed above "No calls yet". The gateway's own total also holds the product's background reads (a record read, a sandbox starting), which the list leaves out until
 * "Show background reads" is on; counting them here is how a day with no chat in it read as four calls. */
import { api } from "../../kernel/lib/api";
import { answered, useResource } from "../../kernel/lib/useResource";
import { taskTitle } from "../../kernel/lib/morning";
import { useRevision } from "../../kernel/lib/stream";
import type { HistoryPage } from "../../kernel/lib/approvaltypes";
import { useNeedsYou } from "../../kernel/lib/needsyou";
import { deriveCalls, firstLine, type Audit, type Run, type Runs } from "./callRows";
import { readAudit, type AuditRead } from "./Log";
import { midnight, sinceMidnight } from "../../kernel/ui/clock";

const RUNS_READ = 500;
/** The most allowed lines the gateway sends in one read; a day with more says so (`callsMore`). */
const CALLS_READ = 1000;
const WHAT_CHARS = 60;

export type Status = {
  waiting: number | null; calls: number | null; callsMore: boolean; refused: number | null; refusedMore: boolean; spent: number | null;
  running: Run[] | null; last: Run | null;
};

export function useStatus(): Status {
  const approvalsRev = useRevision("approvals");
  const eventsRev = useRevision("events");
  const runsRev = useRevision("runs");
  const since = midnight(Date.now());
  /* WHAT WAITS ON THE OWNER IS THE SHELL'S ONE NUMBER (`lib/needsyou`): the rail's badge, Today and this line say the same figure from one rule, so they cannot disagree. */
  const needs = useNeedsYou();
  const ran = useResource<Audit>(() => api<Audit>(`/audit?since=${since}&decision=allow&limit=${CALLS_READ}`), [eventsRev]);
  /* WHAT WAS REFUSED IS THE LOG'S OWN READING OF IT ("Refused, off or blocked"): the gateway's refusals and the calls the owner denied on a card (a card's no is no gateway `deny`),
     counted from the same reads and by the same rule (`deriveCalls`), for the owner's day, so this figure and that list cannot disagree. */
  const refusals = useResource<AuditRead>(() => readAudit("refused", null), [eventsRev, approvalsRev]);
  const decided = useResource<HistoryPage>(() => api<HistoryPage>("/approvals?state=history&limit=100"), [approvalsRev]);
  const ledger = useResource<{ cost?: number }>(() => api(`/ledger?days=${sinceMidnight(Date.now())}`), [eventsRev]);
  const runs = useResource<Runs>(() => api<Runs>(`/runs?limit=${RUNS_READ}`), [runsRev]);
  const rows = answered(runs)?.items ?? null;
  const allowed = answered(ran);
  const calls = allowed && rows
    ? deriveCalls({ lines: allowed.lines ?? [], cards: [], runs: rows, show: "all" }).filter((call) => call.at >= since && !call.system).length : null;
  const lines = answered(refusals), cards = answered(decided);
  /* A figure that was not read whole is not printed as one: the console's own refusals that could not be read leave it out (the Log says why), and a window that cut rows makes it "N+". */
  const refused = lines && !lines.missed && cards && rows
    ? deriveCalls({ lines: lines.lines ?? [], cards: cards.items, runs: rows, show: "refused" }).filter((call) => call.at >= since && !call.system).length : null;
  return {
    waiting: needs ?? null, calls, callsMore: Boolean(allowed && (allowed.total ?? 0) > (allowed.lines?.length ?? 0)), refused, refusedMore: Boolean(lines?.truncated),
    spent: answered(ledger)?.cost ?? null,
    running: rows ? rows.filter((r) => r.status === "running") : null, last: rows?.[0] ?? null,
  };
}

/** What a run was about, in a line: a job's name, or the first line of the words that started it. */
export const whatOf = (run: Run): string => (run.job ? taskTitle(run.job) : "") || firstLine(run.raw_prompt || run.task, WHAT_CHARS) || "a turn";
