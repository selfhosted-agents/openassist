/* The working tray: the pill at the foot of every screen, the phone's button, and the panel
 * they open. Turns, child tasks and jobs, grouped by who they are waiting on, on any screen.
 *
 * A CHUNK OF ITS OWN, mounted through `lazy()` in `App.tsx`: the pill and the reads behind its
 * counts did not fit the first screen's byte budget. Everything that draws only once the panel
 * is open (`TrayDialog`) is a second chunk. The dock is fixed, so landing late moves nothing,
 * and the phone's button in flow has its space held by the fallback in `App.tsx`.
 *
 * REFRESHED ON THE STREAM, NEVER ON A TIMER. The reads run on mount and whenever the stream
 * says `runs` or `schedule` moved. A run that was open and has gone is asked about once
 * (`/runs?state=ok`): finished well, it is kept as Done until the page reloads; otherwise it
 * leaves. That is the bound on Done: what the stream reported since the page loaded.
 */
import { lazy, Suspense, useCallback, useEffect, useId, useLayoutEffect, useReducer, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation } from "react-router-dom";

import { api, onTurnsChanged, turnsInFlight } from "../lib/api";
import type { Approval } from "../lib/approvaltypes";
import { useNeedsYou } from "../lib/needsyou";
import { onRunsSettled, runEnded } from "../lib/runsended";
import { useRevision, useStream } from "../lib/stream";
import {
  doneRows, openRows, tallies, type Occurrence, type Row, type RunRow, type Tree,
} from "../lib/trayitems";
import { DockPill } from "../ui/DockPill";
import { Kbd } from "../ui/Kbd";
import { Mark } from "../ui/Mark";
import { chordLabel } from "./chordLabel";
import { useHotkey } from "./hotkeys";

const TrayDialog = lazy(() => import("./TrayDialog"));

type Runs = { items: RunRow[] };

/** When, after the last open turn of this tab closes, the run list is read again. The run's own row is written as the reply ends, but a turn with a
 *  tail (a task filed, a memory saved, a report written) writes it a second or more later, and one read at 400 ms left "1 running" up over a finished
 *  answer. Three reads, the last at 6 s, and none after: a run still going then is going. */
export const ENDED_SETTLE_MS = [400, 2_000, 6_000] as const;

/** The four reads, merged. Null when any of them failed: a half answer would read as runs
 *  that ended, so the last rows stand until the next frame. */
async function read(): Promise<{ open: Row[]; history: Occurrence[] } | null> {
  try {
    const [waiting, running, schedule, approvals] = await Promise.all([
      api<Runs>("/runs?state=waiting"), api<Runs>("/runs?state=running"),
      api<{ history?: Occurrence[] }>("/schedule"),
      /* THE PILL'S OWN SOURCE. The held count reads the pending approvals — the same
         list the approvals page draws — so a parked turn whose card expired, was
         withdrawn, or was decided without resuming the run stops pinning
         "needs you" with a link to a card that no longer exists. */
      api<Approval[]>("/approvals"),
    ]);
    const history = schedule.history ?? [];
    const asked = [...waiting.items, ...running.items].filter((run) => !run.job);
    const held = new Set((Array.isArray(approvals) ? approvals : [])
      .map((a) => a.trace_id).filter((t): t is string => !!t));
    const trees = new Map<string, Tree>();
    await Promise.all(asked.map((run) => api<Tree>(`/runs/${encodeURIComponent(run.trace_id)}/subagents`)
      .then((tree) => { trees.set(run.trace_id, tree); }, () => undefined)));
    return { open: openRows(waiting.items, running.items, trees, history, held), history };
  } catch {
    return null;
  }
}

/** Every row the tray shows, open ones first and then the finished ones. */
function useTrayRows(): Row[] {
  const runs = useRevision("runs");
  const schedule = useRevision("schedule");
  const [rows, setRows] = useState<Row[]>([]);
  const seen = useRef<Row[]>([]);
  const done = useRef(new Map<string, Row>());
  const turn = useRef(0);
  /* A REPLY THIS TAB WAS WAITING FOR HAS ENDED: the run list is read again a moment after the last turn closes, whatever the stream has said. The stream moves a version when a run is
     written, and a read that raced the write would leave "1 running" up over an answer that is already on the screen. */
  const [ended, setEnded] = useState(0);
  useEffect(() => {
    const timers: ReturnType<typeof setTimeout>[] = [];
    const off = onTurnsChanged(() => {
      timers.splice(0).forEach(clearTimeout);
      if (turnsInFlight() !== 0) return;
      for (const ms of ENDED_SETTLE_MS) timers.push(setTimeout(() => setEnded((n) => n + 1), ms));
    });
    return () => { off(); timers.forEach(clearTimeout); };
  }, []);
  useEffect(() => {
    const mine = ++turn.current;
    void (async () => {
      const found = await read();
      if (!found || mine !== turn.current) return;
      const ids = new Set(found.open.map((row) => row.id));
      const gone = seen.current.filter((row) => !ids.has(row.id) && !done.current.has(row.id));
      if (gone.length) {
        const ok = await api<Runs>("/runs?state=ok").catch(() => ({ items: [] as RunRow[] }));
        if (mine !== turn.current) return;
        for (const row of doneRows(gone, new Set(ok.items.map((r) => r.trace_id)), found.history)) {
          done.current.set(row.id, row);
        }
      }
      for (const id of ids) done.current.delete(id);
      seen.current = found.open;
      setRows([...found.open, ...done.current.values()]);
    })();
  }, [runs, schedule, ended]);
  return rows;
}

/** HOW MANY TURNS THIS TAB HAS OPEN, as it opens them: a message sent here is running the moment it is sent, and the run list that says so is read after the stream reports it, a second or
 *  three later. The pill counts the larger of the two, so it never lags the owner's own Send. */
function useTurnsHere(): number {
  const [mine, setMine] = useState(turnsInFlight);
  useEffect(() => onTurnsChanged(() => setMine(turnsInFlight())), []);
  return mine;
}

/** The kit's pieces take no `data-spec`; the region's id goes on the element they draw. */
function tagged(root: HTMLElement | null, selector: string) {
  root?.querySelector(selector)?.setAttribute("data-spec", "chat.tray");
}

/** Chat and Today draw the held card themselves, so the pill's amber dot is for the rest. */
const HERE = /^\/(chat|today)?(\/|$)/;

/** Mounted once, at the top of the content column. The dock and the panel are fixed, so
 *  where they are mounted moves nothing; the phone's button is the only part in flow. Below
 *  the dock's width the app has no top bar, and in flow at the top of the column the button
 *  covers no content. */
export default function Tray() {
  const read = useTrayRows();
  /* A RUN THIS TAB SAW END IS NOT RUNNING, whatever a read that raced its row says (`lib/runsended`): the pill and the panel drop it at the answer's end. */
  const [, ended] = useReducer((n: number) => n + 1, 0);
  useEffect(() => onRunsSettled(ended), []);
  const rows = read.filter((row) => !(row.group === "working" && runEnded(row.trace)));
  const [open, setOpen] = useState(false);
  const toggle = useCallback(() => setOpen((was) => !was), []);
  const close = useCallback(() => setOpen(false), []);
  useHotkey("mod+j", "the working tray", toggle);
  const { pathname } = useLocation();
  const dock = useRef<HTMLDivElement>(null);
  /* THE DOCK'S MOUNT. The rail's foot renders `#tray-dock-mount`; read it in a layout
     effect so the pill lands in the rail on the first paint, with no flash of the
     fallback corner. Null in tests and exotic embeds, where the fallback below keeps
     the pill working. */
  const [dockMount, setDockMount] = useState<HTMLElement | null>(null);
  /* THE PHONE'S BUTTON lives in the top bar (`PhoneBars`), so it costs the page no row of its own;
     in flow at the column's top only where there is no bar. */
  const [barMount, setBarMount] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    setDockMount(document.getElementById("tray-dock-mount"));
    setBarMount(document.getElementById("tray-bar-mount"));
  }, []);
  const { running: served, held: heldTurns, items } = tallies(rows);
  const running = Math.max(served, useTurnsHere());
  /* "NEEDS YOU" IS THE RAIL'S OWN COUNT: the number the Today badge, the lede and the Approvals page show (the stream's pending approvals). A turn parked on a card
     is one of them, but an install card or a task's card has no turn row, so counting turns said 1 where everything else said 2. */
  /* THE ONE NUMBER (`lib/needsyou`), the rail's and Today's, once its reads have answered; the stream's own count until then. */
  const shared = useNeedsYou();
  const { counts } = useStream();
  const waiting = shared ?? counts.approvals;
  const held = waiting === undefined ? heldTurns : Number(waiting);
  /* THE CARDS NO TURN ROW CARRIES (a task's card, an install card, a denied run still paused): counted in "needs you" above, so the panel it opens draws them as one
     line to Approvals, and "needs you" never opens onto "Nothing is running". */
  const others = Math.max(0, held - heldTurns);
  const amber = held > 0 && !HERE.test(pathname);
  /* QUIET AT REST, AS THE PROTOTYPE IS: nothing draws the tray while nothing runs and nothing waits on the owner. ⌘J still opens it
     (and says "Nothing is running."), and the pill is drawn for as long as it is open, so it has somewhere to stand. */
  const needed = running > 0 || held > 0 || open;
  /* The pill's own page id is stamped when it is drawn, which is no longer at first paint. */
  useEffect(() => tagged(dock.current, ".dockpill"), [dockMount, needed]);
  /* THE PILL, ONCE. It renders either portalled into the rail's foot or, with no mount,
     in the old fixed corner — one element, two homes. */
  const pill = (
    <DockPill expanded={open} onClick={toggle} title={`What is running (${chordLabel("J")})`}>
      <Mark size={18} state={running ? "thinking" : held ? "waiting" : "idle"} />
      <span><b className="num">{running}</b> running{held
        ? <> · <b className="num">{held}</b> needs you</> : null}</span>
      {amber ? <i data-testid="tray-dot" className="inline-block h-[0.4375rem] w-[0.4375rem] flex-none rounded-full bg-signal" /> : null}
      <Kbd>{chordLabel("J")}</Kbd>
    </DockPill>
  );
  const countId = useId();
  const phoneButton = (
    <button type="button" aria-label="What is running" aria-describedby={countId} aria-expanded={open} onClick={toggle}
      className="relative isolate -my-[5px] flex h-11 min-w-11 items-center justify-center gap-1.5 border-0 bg-transparent px-2 text-meta font-semibold tnum text-fg-dim
                 before:absolute before:inset-x-0 before:inset-y-[5px] before:-z-10 before:rounded-in before:content-[''] hover:before:bg-surface-3 active:before:bg-surface-3">
      <Mark size={16} state={running ? "thinking" : held ? "waiting" : "idle"} />
      {/* WORDS AND NOT A BARE NUMBER, and the number the Today tab carries: what needs the owner when something does (the tab's count), else what is running. A sum of the two said 3 over a tab that said 1. */}
      <span id={countId} data-testid="tray-phone-count">{held ? `${held} needs you` : running ? `${running} running` : items}</span>
    </button>
  );
  return (
    <>
      {!needed ? null : barMount ? createPortal(phoneButton, barMount)
        : <div className="hidden justify-end max-[47.4375rem]:flex">{phoneButton}</div>}
      {/* THE DOCK. The pill is portalled into `#tray-dock-mount` in the rail foot: in flow
          in the nav's own chrome, so it covers no content. */}
      {!needed ? null : dockMount
        ? createPortal(<div ref={dock} className="tray-dock-rail flex max-[47.4375rem]:hidden">{pill}</div>, dockMount)
        : (
          <div ref={dock} className="fixed right-[1.125rem] bottom-4 z-30 flex gap-2 max-[47.4375rem]:hidden">
            {pill}
          </div>
        )}
      {open ? <Suspense fallback={null}><TrayDialog rows={rows} others={others} onClose={close} /></Suspense> : null}
    </>
  );
}
