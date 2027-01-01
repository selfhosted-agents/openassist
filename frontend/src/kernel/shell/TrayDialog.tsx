/* The open panel, "Now": the mark's line whole (and, when it waits on the owner, the way to the card), this turn's steps each with the gate's word and a way into the run's trace, then
 * the groups and rows. Its own chunk — nothing here is drawn until the tray is opened, so none of it is in the first screen.
 *
 * THE PANEL DECIDES NOTHING. A card is one tap away and never answered here: no Allow or Deny is drawn (#123). */
import { Fragment, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { Trace } from "../../contract/wire";
import { api } from "../lib/api";
import type { Approval } from "../lib/approvaltypes";
import { callsOf, outcomeOf } from "../lib/calls";
import type { MarkView } from "../lib/markstate";
import { verbOf, type Line } from "../lib/nowline";
import { thisTurn } from "../lib/thisturn";
import { GROUPS, tallies, type Row } from "../lib/trayitems";
import { useResource } from "../lib/useResource";
import { since } from "../lib/format";
import { CANT_ASK } from "../lib/offline";
import { READ_OUTSIDE } from "../lib/outside";
import { useTurnStore } from "../lib/TurnStore";
import { Icon } from "../ui/Icon";
import { Mark } from "../ui/Mark";
import { NowLine } from "../ui/NowLine";
import { Shown } from "../ui/Shown";
import { Pill, TrayGroup, TrayItem, TrayPanel } from "../ui/kit";
import { PANEL_PLACE } from "../ui/TrayPanel";
import { useHotkey } from "./hotkeys";

const BADGE = { turn: "turn", child: "child task", job: "job" } as const;

/** The cards waiting that no turn row carries: one quiet line, and the way to the page that lists every one. */
function OtherCards({ n, onClose }: { n: number; onClose: () => void }) {
  return (
    <TrayItem held lead={<Mark size={22} state="waiting" />}>
      <div className="flex items-center gap-2"><b className="truncate">{n === 1 ? "1 more card" : `${n} more cards`}</b></div>
      <div className="tray-s">
        <Link to="/approvals" onClick={onClose} className="font-semibold text-fg underline underline-offset-[0.1875rem] decoration-line-hi">
          waiting on you — open Approvals
        </Link>
      </div>
    </TrayItem>
  );
}

/** The gate's words for a call, as the panel says them: what the guard did about it. */
const GATE: Record<string, string> = { Ran: "Allowed", Asked: "Asked you", Waiting: "Asked you" };

/** This turn's steps: each one a link to the run's trace at that step, with the gate's word on it. */
function TurnSteps({ trace, live, onClose }: { trace: string; live: Trace["steps"] | undefined; onClose: () => void }) {
  const read = useResource<Trace | null>(() => (live ? Promise.resolve(null) : api<Trace>(`/runs/${encodeURIComponent(trace)}/trace`)), [trace, live === undefined]);
  const calls = callsOf(live ?? (Array.isArray(read.data?.steps) ? read.data!.steps : []));
  if (!calls.length) return null;
  return (
    <>
      <TrayGroup label="This turn" count={calls.length} />
      {calls.map((call, i) => {
        const word = outcomeOf(call).word;
        return (
          <li key={call.span ?? i} data-testid="tray-step">
            <Link to={`/chat/run/${encodeURIComponent(trace)}${call.span ? `?span=${encodeURIComponent(call.span)}` : ""}`} onClick={onClose}
              className="flex min-w-0 flex-1 items-center gap-2 text-fg no-underline hover:underline">
              <Pill>{GATE[word] ?? word}</Pill>
              <span className="min-w-0 truncate"><Shown text={verbOf(call.tool, call.doing).words} />{call.about ? <> — <Shown text={call.about} /></> : null}</span>
            </Link>
          </li>
        );
      })}
    </>
  );
}

/** Where the card a waiting mark names is drawn: the chat of its run, else the Approvals page. */
function cardPath(cards: readonly Approval[], rows: readonly Row[], session: (trace: string) => string | undefined): string {
  const trace = cards[0]?.trace_id;
  const chat = trace ? session(trace) ?? rows.find((row) => row.trace === trace)?.session : undefined;
  return chat ? `/chat/${encodeURIComponent(chat)}` : "/approvals";
}

export default function TrayDialog({ rows, others, running, held, view, line, cards, onClose }: {
  rows: Row[]; others: number; running: number; held: number; view: MarkView; line: Line; cards: readonly Approval[]; onClose: () => void;
}) {
  const store = useTurnStore();
  const target = thisTurn(view, store.turns, Date.now());
  const [stopping, setStopping] = useState<ReadonlySet<string>>(new Set());
  const [refused, setRefused] = useState<ReadonlySet<string>>(new Set());
  const root = useRef<HTMLDivElement>(null);
  useHotkey("escape", "the working tray", onClose);
  useEffect(() => root.current?.firstElementChild?.setAttribute("data-spec", "chat.tray"), []);

  const mark = (id: string, on: boolean) => setStopping((was) => {
    const next = new Set(was);
    if (on) next.add(id); else next.delete(id);
    return next;
  });

  /* ONE ROW'S STOP, AND ONLY THAT ROW'S. A turn this tab is running stops through the store's
     `stop(session)`, the one StopBar and the composer use; any other row, or a turn another
     tab started, asks the cancel route for its own run. Nothing here touches the card a held
     row is waiting on: it stays answerable until the cancel lands and the stream moves the row. */
  const stop = (row: Row) => {
    mark(row.id, true);
    setRefused((was) => { const next = new Set(was); next.delete(row.id); return next; });
    if (row.kind === "turn" && row.session && store.busyIn(row.session)) {
      store.stop(row.session);
      return;
    }
    if (!row.trace) return;
    api(`/runs/${encodeURIComponent(row.trace)}/cancel`, { method: "POST" })
      .catch(() => {
        mark(row.id, false);
        setRefused((was) => new Set(was).add(row.id));
      });
  };

  const count = tallies(rows).items + others;
  return (
    <div ref={root} className={PANEL_PLACE}>
      <TrayPanel title="Now" count={count === 1 ? "1 item" : `${count} items`} onClose={onClose}
        footer={<>Turns, child tasks, jobs and cards across the product. <Link to="/activity" onClick={onClose}
          className="font-semibold text-brand">All activity</Link></>}>
        {line.length ? (
          <TrayItem held={view.state === "waiting"} lead={<Mark size={22} state={view.state} />}>
            <div data-testid="tray-now" className="break-words"><NowLine line={line} /></div>
            {view.state === "waiting" ? (
              <div className="tray-s">
                <Link to={cardPath(cards, rows, (trace) => store.turns.find((t) => t.traceId === trace)?.session)} onClick={onClose}
                  className="font-semibold text-fg underline underline-offset-[0.1875rem] decoration-line-hi">Open the card</Link>
              </div>
            ) : null}
          </TrayItem>
        ) : null}
        {/* WHILE THE LINK IS DOWN the panel cannot say what is running, with rows from before or none: it says so, and draws no live count until the link is back. */}
        {view.state === "offline" ? <li data-testid="tray-cant-ask" className="tray-s text-fg-dim">{CANT_ASK}</li> : (
          <li data-testid="tray-counts" className="tray-s text-fg-dim">
            <span className="num font-semibold text-fg">{running}</span> running{held ? <> · <span className="num font-semibold text-fg">{held}</span> needs you</> : null}
          </li>
        )}
        {target ? <TurnSteps trace={target.trace} live={target.turn?.steps} onClose={onClose} /> : null}
        {GROUPS.map(({ group, label }) => {
          const list = rows.filter((row) => row.group === group);
          const more = group === "needs" ? others : 0;
          if (!list.length && !more) return null;
          return (
            <Fragment key={group}>
              <TrayGroup label={label} count={list.length + more} />
              {list.map((row) => (
                <TrayRow key={row.id} row={row} onClose={onClose}
                  stopping={stopping.has(row.id) || (row.kind === "turn" && !!row.session && store.stoppingIn(row.session))}
                  refused={refused.has(row.id)} onStop={() => stop(row)} />
              ))}
              {more ? <OtherCards n={more} onClose={onClose} /> : null}
            </Fragment>
          );
        })}
        {rows.length || others || view.state === "offline" ? null : <li className="text-fg-dim">Nothing is running.</li>}
      </TrayPanel>
    </div>
  );
}

function TrayRow({ row, stopping, refused, onStop, onClose }: {
  row: Row; stopping: boolean; refused: boolean; onStop: () => void; onClose: () => void;
}) {
  const held = row.group === "needs";
  /* A row with a session has its card in that conversation (a child carries its parent's);
     a job, or a child with no session, has it only under Activity. */
  const card = row.session ? `/chat/${encodeURIComponent(row.session)}` : row.kind === "turn" ? "/chat" : "/activity";
  const done = row.group === "done";
  const title = row.title || BADGE[row.kind];
  const action = done ? <span className="text-fg-dimmer"><Icon name="check" size={14} /></span>
    : row.trace ? (
      <button type="button" onClick={onStop} disabled={stopping} aria-label={`Stop ${title}`}
        title={stopping ? "Stopping" : undefined}
        className="inline-flex h-[1.375rem] items-center justify-center gap-1 rounded-[0.375rem] border
                   border-line-hi bg-surface px-[0.4375rem] text-[0.6875rem] font-semibold whitespace-nowrap
                   hover:enabled:bg-surface-2 disabled:opacity-45">
        <Icon name="stop" size={12} />Stop
      </button>
    ) : undefined;
  return (
    <TrayItem held={held} spec={row.kind === "child" ? "chat.child" : undefined}
      ended={row.kind === "child" && done} lead={<Mark size={22} state={held ? "waiting" : done ? "rest" : "thinking"} />}
      action={action}>
      <div className="flex items-center gap-2">
        <b className="truncate">{title}</b>
        <Pill>{BADGE[row.kind]}</Pill>
        {row.outside ? <Pill tone="signal">{READ_OUTSIDE}</Pill> : null}
      </div>
      <div className="tray-s">
        {held ? (
          <Link to={card} onClick={onClose}
            className="font-semibold text-fg underline underline-offset-[0.1875rem] decoration-line-hi">
            held for your tap — open the card
          </Link>
        ) : done ? "done" : "running"}
      </div>
      {refused ? <div role="alert" className="text-stop">the stop did not land</div> : null}
      {row.started ? (
        <div className="flex items-center gap-2">
          <span className="num text-fg-dimmer">{since(Date.now() - row.started)}</span>
        </div>
      ) : null}
    </TrayItem>
  );
}
