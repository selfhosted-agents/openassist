/* The reads Today composes, each its own resource so one that fails darkens its section and
 * nothing else. All existing routes, called through the one client, each read again when the
 * stream says its own revision moved, never on a timer. */
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../../kernel/lib/api";
import { errorText } from "../../kernel/ui/feedback";
import type { Listed } from "../../kernel/lib/modelchoice";
import { useRevision } from "../../kernel/lib/stream";
import { useResource, type Resource } from "../../kernel/lib/useResource";
import type { HeldPlan, ParkedRead, SpaceRow, SpaceSummary } from "../../contract/wire";
import { readSummaries } from "../../kernel/lib/spaces";
import type { AnalystRead, Approval, Brief, Chain, Digest, Levers, MemoryChanges, NightRead, Plugin, RanRead, Spent, SpaceLine, StripRead } from "./types";
import { midnight, sinceMidnight } from "../../kernel/ui/clock";
import { closedKey, closedNight, closeNight, deliversToday, BRIEF, DIGEST_ROLLOVER, DISMISSED, type Ended, heldRuns, holdRuns, LEAVING, markSeen, READ, REV, RUN_GONE, seenSince, stays, UNFINISHED } from "./words";

type NightRun = NonNullable<Brief["run"]>;

/** The run the clock made in the night for one task. The task's newest runs are read first, which carry what a card says of one; a task run so often since that they no longer reach back to the night
 *  has the run read by its own trace, so a busy task keeps its card. A run that is gone (404) leaves that task without a card; any other failure is that task's alone (`readNight` keeps it in `unread`). */
async function nightRun(job: string, trace: string): Promise<NightRun | null> {
  const listed = (await api<{ items: NightRun[] }>(READ.runsOf(job))).items.find((item) => item.trace_id === trace);
  return listed ?? runOf(trace);
}

async function runOf(trace: string): Promise<(NightRun & { job?: string | null }) | null> {
  try {
    const one = await api<NightRun & { job?: string | null; totals?: { cost?: number }; parked?: { open?: number } }>(READ.runOf(trace));
    return { job: one.job, trace_id: one.trace_id, status: one.status, started_ts: one.started_ts, ended_ts: one.ended_ts, output: one.output, cost: one.totals?.cost ?? null, parked_open: one.parked?.open ?? 0 };
  } catch (error) {
    if (error instanceof ApiError && error.status === RUN_GONE) return null;
    throw error;
  }
}

/** The night "While you slept" covers and the newest run of each task that delivers to Today that ended since `since` (`seenSince`): by the clock or by hand, day or night, each marked
 *  `overnight` when the server says it was the night's (Today showed only 22:00 to 07:00). The schedule says which tasks deliver here, and one runs read per such task says
 *  what its run did. A task that is switched off is left out. */
async function readNight(since: number): Promise<NightRead> {
  const read_ms = Date.now();
  const held = heldRuns();
  const [sched, night] = await Promise.all([
    api<{ jobs: { name: string; kind?: string; authored?: boolean; enabled?: boolean; deliver?: string[]; last_status?: string | null; last_trace_id?: string | null;
                  last_code?: string | null; last_plugin?: string | null; last_reason?: string | null; last_tool_calls?: number | null }[] }>(READ.schedule),
    api<{ from_ms: number; to_ms: number; runs: { job: string; trace_id: string; overnight?: boolean; more?: number }[] }>(READ.slept(since)),
  ]);
  const tasks = new Map((sched.jobs ?? []).filter(deliversToday).map((t) => [t.name, t]));
  const listed = new Set(night.runs.map((run) => run.trace_id));
  /* The server's list, then the runs this browser keeps until they are dismissed (`stays`) that the list no longer holds. */
  const wanted: { trace_id: string; job?: string; overnight?: boolean; more?: number }[] = [...night.runs.filter((run) => tasks.has(run.job)),
    ...Object.keys(held).filter((trace) => held[trace] !== DISMISSED && !listed.has(trace)).map((trace) => ({ trace_id: trace, overnight: false }))];
  /* A run that finished reads `ok` in the runs list; the schedule says how its occurrence ended (`unfinished`: every tool failed, or it did and said nothing), why (the console's code and
     sentence) and how many tool calls it made, and that is what a brief says: the word the Tasks list says of the same run (`kernel/lib/runOutcome`). */
  const said = (t: (typeof sched.jobs)[number], run: NightRun): NightRun => (run.trace_id !== t.last_trace_id ? run
    : { ...run, ...(t.last_status === UNFINISHED ? { status: UNFINISHED } : {}), code: t.last_code ?? null, plugin: t.last_plugin ?? null, reason: t.last_reason ?? null, tool_calls: t.last_tool_calls ?? null });
  /* ONE TASK'S RUN THAT CANNOT BE READ IS THAT TASK'S CARD, NOT THE NIGHT'S: the others keep theirs, and the one that failed says so (`unread`). The schedule and the night's own read failing darkens the section. */
  const read = await Promise.all(wanted.map(async ({ trace_id: trace, job, overnight, more }) => {
    try {
      const run: Awaited<ReturnType<typeof runOf>> = await (job ? nightRun(job, trace) : runOf(trace));
      const task = tasks.get(job ?? run?.job ?? "");
      /* HOW A KEPT RUN ENDED IS WHAT WAS SAVED WHEN IT WAS FIRST KEPT, wherever it is read from: the schedule speaks only of a task's last run. */
      const brief: Brief | null = run && task ? { name: task.name, run: { ...said(task, run), ...(held[trace] as Ended | undefined) }, overnight: overnight !== false, more: more ?? 0,
        reminder: task.kind === BRIEF.kind, held: !job } : null;
      return { trace, name: job ?? BRIEF.earlier, brief, error: null };
    } catch (error) { return { trace, name: job ?? BRIEF.earlier, brief: null, error: errorText(error) }; }
  }));
  /* Read again, so a run dismissed while this read was on its way stays dismissed. */
  const now = heldRuns();
  /* ONE CARD A TASK: one that stays before a good run, then the newest. */
  const cards = new Map<string, Brief>();
  read.flatMap(({ brief }) => (brief && now[brief.run!.trace_id] !== DISMISSED ? [brief] : []))
    .sort((a, b) => Number(stays(b)) - Number(stays(a)) || (b.run!.started_ts ?? 0) - (a.run!.started_ts ?? 0))
    .forEach((brief) => { if (!cards.has(brief.name)) cards.set(brief.name, brief); });
  const briefs = [...cards.values()];
  const keep = new Map<string, Ended>([...read.filter((one) => one.error !== null).map((one): [string, Ended] => [one.trace, {}]),
    ...briefs.filter(stays).map(({ run }): [string, Ended] => [run!.trace_id, { status: run!.status, code: run!.code }])]);
  Object.keys(held).forEach((trace) => { if (!keep.has(trace) && !(now[trace] === DISMISSED && listed.has(trace))) delete now[trace]; });
  keep.forEach((ended, trace) => { const was = now[trace]; if (was !== DISMISSED && !was?.status) now[trace] = ended; });
  holdRuns(now);
  return { from_ms: night.from_ms, to_ms: night.to_ms, briefs, read_ms, unread: read.flatMap(({ name, error }) => (error === null ? [] : [{ name, error }])) };
}

/** The installed spaces, each with how many of its widgets could not be refreshed and the line its newest good read said, both counted on the server (`GET /spaces/summary`) as the Spaces page counts
 *  them. A space it could not read has no count, never a zero: an unread space is not a quiet one. */
async function readSpaces(): Promise<SpaceLine[]> {
  const [rows, said] = await Promise.all([api<SpaceRow[]>(READ.spaces), readSummaries().catch(() => new Map<string, SpaceSummary>())]);
  return rows.map((r): SpaceLine => ({ name: r.name, title: r.title || r.name, icon: r.icon, named: r.plugins, chats: r.chats, alerts: said.get(r.name)?.alerts ?? null, says: said.get(r.name)?.says ?? null }));
}

/** THE MARK MOVES ONLY OVER RESULTS THAT WERE ON SCREEN: once a read that holds at least one task's run has been drawn while the page was visible, the
 *  mark becomes the moment that read began, and it is left when Today is left. A failed or empty read, a reload before it lands, or a tab that was never shown moves nothing. */
function useSeenMark(night: NightRead | null | undefined): void {
  const shown = useRef<number | null>(null);
  useEffect(() => {
    if (!night?.briefs.length) return;
    const drawn = () => { if (document.visibilityState !== LEAVING.hidden) shown.current = Math.max(shown.current ?? 0, night.read_ms); };
    drawn();
    document.addEventListener(LEAVING.visibility, drawn);
    return () => document.removeEventListener(LEAVING.visibility, drawn);
  }, [night]);
  useEffect(() => {
    const leave = () => { if (shown.current !== null) markSeen(shown.current); };
    const hidden = () => { if (document.visibilityState === LEAVING.hidden) leave(); };
    window.addEventListener(LEAVING.hide, leave);
    document.addEventListener(LEAVING.visibility, hidden);
    return () => { window.removeEventListener(LEAVING.hide, leave); document.removeEventListener(LEAVING.visibility, hidden); leave(); };
  }, []);
}

/** The digest the card draws: the night's lines when it has any and this browser has not closed them (a line made after the close draws the card again). A read that failed or has not answered draws no lines, and the card says so itself. */
export function useDigest(read: Resource<Digest>): { shown: Digest | null; close: () => void } {
  const [closed, setClosed] = useState(closedNight);
  const night = read.error || !Array.isArray(read.data?.lines) ? null : read.data;
  const shown = night && night.lines.length > 0 && closedKey(night.night) !== closed ? night : null;
  const close = () => { if (night) { closeNight(closedKey(night.night)); setClosed(closedKey(night.night)); } };
  /* THE CARD ENDS WHEN THE NEXT NIGHT BEGINS, which no event says: a tab left open past it would hold last night's lines, whose buttons the server no longer knows. */
  const from = night?.night.from_ms;
  const { reload } = read;
  useEffect(() => {
    if (from === undefined) return;
    let timer: ReturnType<typeof setTimeout>;
    const look = () => { reload(); timer = setTimeout(look, DIGEST_ROLLOVER.every); };
    timer = setTimeout(look, Math.max(0, from + DIGEST_ROLLOVER.after - Date.now()));
    return () => clearTimeout(timer);
  }, [from, reload]);
  return { shown, close };
}

export function useTodayReads() {
  /* The moment the unseen runs are read from (`seenSince`): read once, when the page opens. */
  const [since] = useState(() => seenSince(Date.now()));
  const approvalsRev = useRevision(REV.approvals);
  const eventsRev = useRevision(REV.events);
  const ledgerRev = useRevision(REV.ledger);
  const memoryRev = useRevision(REV.memory);
  const runsRev = useRevision(REV.runs);
  const scheduleRev = useRevision(REV.schedule);
  const sessionsRev = useRevision(REV.sessions);
  const briefs = useResource<NightRead>(() => readNight(since), [scheduleRev, runsRev, since]);
  useSeenMark(briefs.data);
  return {
    approvals: useResource<Approval[]>(() => api<Approval[]>(READ.approvals), [approvalsRev]),
    /* Runs left paused by a Deny that could not carry them on: decided, so not in the queue above, and counted in the badge. A read that fails counts none. */
    paused: useResource<Approval[]>(() => api<Approval[]>(READ.paused), [approvalsRev]),
    /* Plans held for the owner's yes: no card, counted in the badge (`lib/needsyou`) and listed in Needs you. A read that fails counts none. */
    plans: useResource<HeldPlan[]>(() => api<HeldPlan[]>(READ.plans), [approvalsRev, runsRev]),
    /* The night's parked steps, from the sentinel's files: a tap, a deny or a lapse moves the approvals revision, and a task's end moves the runs one. */
    parked: useResource<ParkedRead>(() => api<ParkedRead>(READ.parked), [approvalsRev, runsRev]),
    /* An install files a card, so the approvals revision is the one that moves a plugin's state. It is not
       read on every event: the plugin list counts the day's calls out of the audit files. */
    plugins: useResource<Plugin[]>(() => api<Plugin[]>(READ.plugins), [approvalsRev]),
    ran: useResource<RanRead>(() => api<RanRead>(READ.ran(midnight(Date.now()))), [eventsRev]),
    ledger: useResource<Spent>(() => api<Spent>(READ.ledger(sinceMidnight(Date.now()))), [ledgerRev]),
    /* The day's cap is a lever the Models page edits; it is read once, as that page reads it. */
    levers: useResource<Levers>(() => api<Levers>(READ.levers), []),
    /* What memory changed in the night: a run that ends moves the runs revision, and an act on a line (or an undo of one) the memory one. */
    digest: useResource<Digest>(() => api<Digest>(READ.digest), [memoryRev, runsRev]),
    changes: useResource<MemoryChanges>(() => api<MemoryChanges>(READ.changes(midnight(Date.now()))), [runsRev]),
    /* The analyst runs on the clock, so a finding arrives with the job's run: the two revisions its own card reads again on. */
    analyst: useResource<AnalystRead>(() => api<AnalystRead>(READ.analyst), [eventsRev, scheduleRev]),
    briefs,
    spaces: useResource<SpaceLine[]>(readSpaces, [approvalsRev]),
    chain: useResource<Chain>(() => api<Chain>(READ.chain), []),
    /* The models the ask box's menu offers (`ui/ModelMenu`). */
    models: useResource<{ data?: Listed[] }>(() => api<{ data?: Listed[] }>(READ.models), []),
    /* The name on the greeting is the one the account signs in with, as Welcome says it; a read that fails leaves the greeting as it was. */
    account: useResource<{ username?: string }>(() => api(READ.account), []),
    /* A goal moves when a chat that works toward it is spoken in; an idea arrives with the nightly job. */
    strip: useResource<StripRead>(() => api<StripRead>(READ.strip), [sessionsRev, scheduleRev]),
  };
}
