/* The working tray: the pill at the foot of every screen, the phone's button, and the panel
 * they open. The pill and the button are the living mark and the "now" line beside it, always drawn (rest included): layer one of the three the spec names. The panel is layer two: the
 * line whole, this turn's steps, then turns, child tasks and jobs, grouped by who they are waiting on, on any screen.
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
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation } from "react-router-dom";

import { api, onTurnsChanged, turnsInFlight } from "../lib/api";
import type { Approval } from "../lib/approvaltypes";
import { NAMES } from "../lib/markstate";
import { useNeedsCards, useNeedsYou } from "../lib/needsyou";
import { callsEnded, nowLine, wordsOf } from "../lib/nowline";
import { onRunsSettled, runEnded } from "../lib/runsended";
import { useRevision, useStream } from "../lib/stream";
import { useMark, useMarkFeeds } from "../lib/useMark";
import { useTurnStore } from "../lib/TurnStore";
import {
  doneRows, openRows, tallies, type Occurrence, type Row, type RunRow, type Tree,
} from "../lib/trayitems";
import { OPENS_WHEN_BACK, RELOAD } from "../lib/offline";
import { DockPill } from "../ui/DockPill";
import { ErrorBoundary } from "../ui/ErrorBoundary";
import { Kbd } from "../ui/Kbd";
import { Mark } from "../ui/Mark";
import { NowLine } from "../ui/NowLine";
import { PANEL_PLACE, TrayPanel } from "../ui/TrayPanel";
import { chordLabel } from "./chordLabel";
import { MarkLive } from "./MarkLive";
import { useHotkey } from "./hotkeys";

/** How the panel's chunk is fetched: one door, so the tests can make the import reject as a browser does while the server is down. */
export const panelChunk = { load: () => import("./TrayDialog") };
const loadDialog = () => panelChunk.load();
/** The panel's chunk is asked for when the browser is idle, so the first tap finds it and a server that went away since the page loaded cannot take it from the owner. */
const IDLE_PRELOAD_MS = 2_000;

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
  /* A `lazy()` that failed stays failed for good (React keeps the rejection), so a chunk that could not load is followed by a fresh one for the next open. */
  const [Dialog, setDialog] = useState(() => lazy(loadDialog));
  const askAgain = useCallback(() => setDialog(() => lazy(loadDialog)), []);
  useEffect(() => {
    const preload = () => { void loadDialog().catch(() => undefined); };
    if (typeof window.requestIdleCallback === "function") {
      const id = window.requestIdleCallback(preload);
      return () => window.cancelIdleCallback(id);
    }
    const id = window.setTimeout(preload, IDLE_PRELOAD_MS);
    return () => window.clearTimeout(id);
  }, []);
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
  const { running: served, held: heldTurns } = tallies(rows);
  const here = useTurnsHere();
  const running = Math.max(served, here);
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
  /* THE MARK AND ITS LINE (`lib/markstate`, `lib/nowline`): drawn at rest too, where it is the mark alone. Its feeds are the reads this component already holds. */
  const { turns } = useTurnStore();
  const cards = useNeedsCards();
  useMarkFeeds(rows, here);
  const mark = useMark();
  const line = nowLine({ view: mark, turns, rows, cards });
  const said = wordsOf(line);
  const name = said ? `OpenAssist: ${NAMES[mark.state]}, ${said}` : `OpenAssist: ${NAMES[mark.state]}`;
  const beat = callsEnded(turns, mark.by);
  /* The pill's own page id is stamped when it is drawn, which is no longer at first paint. */
  useEffect(() => tagged(dock.current, ".dockpill"), [dockMount]);
  /* THE PILL, ONCE. It renders either portalled into the rail's foot or, with no mount,
     in the old fixed corner — one element, two homes. */
  const pill = (
    <DockPill expanded={open} onClick={toggle} title={`What is running (${chordLabel("J")})`} label={name}>
      <Mark size={18} state={mark.state} beat={beat} />
      {said ? <span className="min-w-0 truncate"><NowLine line={line} /></span> : null}
      {amber ? <i data-testid="tray-dot" className="inline-block h-[0.4375rem] w-[0.4375rem] flex-none rounded-full bg-signal" /> : null}
      <Kbd>{chordLabel("J")}</Kbd>
    </DockPill>
  );
  const phoneButton = (
    <button type="button" aria-label={name} aria-expanded={open} onClick={toggle}
      className="relative isolate -my-[5px] flex h-11 min-w-11 max-w-full items-center justify-center gap-1.5 border-0 bg-transparent px-2 text-meta font-semibold text-fg-dim
                 before:absolute before:inset-x-0 before:inset-y-[5px] before:-z-10 before:rounded-in before:content-[''] hover:before:bg-surface-3 active:before:bg-surface-3">
      <Mark size={16} state={mark.state} beat={beat} />
      {said ? <span data-testid="tray-phone-line" className="min-w-0 truncate"><NowLine line={line} /></span> : null}
    </button>
  );
  /* THE CHAT OF THE TURN THE MARK WATCHES has its own live line, so the mark's live region leaves it most of what it says. */
  const chat = /^\/chat\/([^/]+)/.exec(pathname)?.[1];
  const watching = turns.find((t) => t.traceId === mark.by)?.session;
  const onChat = chat !== undefined && watching !== undefined && decodeURIComponent(chat) === watching;
  return (
    <>
      {barMount ? createPortal(phoneButton, barMount) : <div className="hidden justify-end max-[47.4375rem]:flex">{phoneButton}</div>}
      {/* THE DOCK. The pill is portalled into `#tray-dock-mount` in the rail foot: in flow
          in the nav's own chrome, so it covers no content. */}
      {dockMount
        ? createPortal(<div ref={dock} className="tray-dock-rail flex max-[47.4375rem]:hidden">{pill}</div>, dockMount)
        : (
          <div ref={dock} className="fixed right-[1.125rem] bottom-4 z-30 flex gap-2 max-[47.4375rem]:hidden">
            {pill}
          </div>
        )}
      <MarkLive state={mark.state} said={said} onChat={onChat} />
      {open ? (
        <ErrorBoundary where="tray-panel" onChunkFailed={askAgain}
          offline={<div className={PANEL_PLACE}><TrayPanel title="Now" onClose={close}><li role="status" className="text-fg-dim">
            {OPENS_WHEN_BACK}. {/* The browser may keep the address that failed, so asking again can fail once the server is back: a fresh page cannot. */}
            <button type="button" className="ml-1 cursor-pointer border-0 bg-transparent p-0 text-fg underline" onClick={() => { window.location.reload(); }}>{RELOAD}</button>
          </li></TrayPanel></div>}>
          <Suspense fallback={null}><Dialog rows={rows} others={others} running={running} held={held} view={mark} line={line} cards={cards} onClose={close} /></Suspense>
        </ErrorBoundary>
      ) : null}
    </>
  );
}
