/* THE HELPERS A TURN STARTED, under the answer that started them, the way a task list is drawn: ONE QUIET LINE per helper (a helper is what the code calls a subagent) that
 * updates in place — its name, where it stands (running, waiting on you, done, failed or stopped, in the safety colours), how many steps it has taken and for how long — and
 * never spills its words into the conversation. Its report is not a chat message either (`Thread.tsx` leaves `kind: "subagent"` rows out): the parent reads it and answers once.
 *
 * A TAP OPENS THE HELPER: the exact brief its parent gave it, its transcript as it happens (what it thought, each call and what came back, and the words it is writing now),
 * its approvals (the card itself is in the sheet above the box, `ApprovalSheet.tsx`, where Decide takes the reader), Stop while it is not over, and Open full to its own page.
 * The line and its detail read ONE trace (`useWatchedSteps`, live while it runs), so closing and opening it again, or a reload, picks the stream up where it is. Stop all ends
 * every helper still going; while the parent itself runs, the box's Stop ends it and its helpers together (`core/runs/cancel.py` walks the children).
 *
 * `?helper=<trace id>` on the conversation's address opens that line (the Chats pane's child row goes there). WHICH TURNS GET LINES is read off what the thread already holds
 * (`spawnedBy` in `./Watch.tsx`); the lines are the one read `GET /runs/{id}/subagents`, asked again when the `runs` or `approvals` revision moves.
 */
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import type { SubagentNode, SubagentTree, ToolStartedFrame, TraceStep } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { formatDuration, usd } from "../../kernel/lib/format";
import { memberSlug } from "../../kernel/lib/words";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { DecisionRecords } from "../../kernel/shell/decisionRecords";
import { Icon } from "../../kernel/ui/Icon";
import { TAP } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { ThinkingMark } from "../../kernel/ui/Thinking";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { NotifyOffer } from "./NotifyOffer";
import { outcomeOf } from "../../kernel/lib/calls";
import { isLive, isOpen, isPaused, statusTone } from "./subagentwords";
import { useWatchedSteps } from "./WatchDetail";

type Call = Extract<TraceStep, { kind: "tool_call" }>;

/** Where a helper stands, in the owner's words and the hue that says so: amber only for the one state that needs the owner, red for one that failed. A stop the owner
 *  asked for is not an alarm (`statusTone`). */
export function standing(status: string): { words: string; tone: string } {
  if (isLive(status)) return { words: "Running", tone: "text-brand" };
  if (isPaused(status)) return { words: "Waiting on you", tone: "text-signal" };
  if (status === "ok") return { words: "Done", tone: "text-here" };
  return { words: status === "error" ? "Failed" : "Stopped", tone: statusTone(status) === "stop" ? "text-stop" : "text-fg-dim" };
}

/** `mcp__files__list_items` as a person reads it: `files.list_items`. */
const toolWords = (tool: string): string => {
  const [head, ...rest] = tool.replace(/^mcp__/, "").split("__");
  return rest.length ? `${head}.${rest.join(".")}` : tool;
};

const oneLine = (text: string | undefined, cut = 48): string | null => {
  const first = (text ?? "").split("\n").find((line) => line.trim())?.trim();
  return first ? (first.length > cut ? `${first.slice(0, cut - 1)}…` : first) : null;
};

/** How a call ended, as the parent's rows say it (`Steps.outcomeOf`): "Failed: exit 1 · 0.4s", "Refused: did not run". */
const endOf = (step: Call) => outcomeOf({ tool: step.tool, status: step.status, allowed: step.allowed, reason: step.reason, exit: step.exit, ran_ms: step.ran_ms });

/** What a call's result looks like in one line: its end when it did not work, else the tool's own first words. */
const resultOf = (step: Call): string => {
  if (step.status === "needs_approval") return "waiting on you";
  if (step.status === "ok" && step.allowed !== 0) return oneLine(step.says) ?? "done";
  const { word, note, took } = endOf(step);
  const why = [note, took].filter(Boolean).join(" · ");
  return why ? `${word}: ${why}` : word;
};

/** The clock now, ticking each second while `running`: an elapsed time that updates in place. */
function useNow(running: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return undefined;
    // A CLOCK, NOT A REFRESH: nothing is read on it, and no frame arrives while a helper only thinks, so the elapsed time would stand still.
    const tick = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(tick);
  }, [running]);
  return now;
}

/** What it did, in order: each thought, each call and what came back, its answer, and while it runs the calls it is running now and the words it is writing.
 *  A call is drawn from its start (`going`, off its `tool_started` frame): its span lands only when it ends, and a 40 s command read "No step yet" until then. */
function Transcript({ rows, writing, live, going, now }: { rows: TraceStep[]; writing: string; live: boolean; going: ToolStartedFrame[]; now: number }) {
  const items = rows.filter((s) => s.kind === "thinking" || (s.kind === "tool_call" && !isLoaded(s)) || (s.kind === "answer" && s.text));
  const running = live ? going : [];
  if (!items.length && !writing && !running.length) return <p className="m-0 text-body text-fg-dimmer">{live ? "No step yet." : "Nothing was kept."}</p>;
  return (
    <ol aria-label="transcript" className="m-0 flex list-none flex-col gap-2 p-0">
      {items.map((step) => {
        if (step.kind === "thinking") {
          return <li key={step.seq} data-kind="thinking"><p data-testid="helper-thinking" className="m-0 whitespace-pre-wrap break-words text-ui italic text-fg-dim"><Shown text={step.text} lines /></p></li>;
        }
        if (step.kind === "answer") {
          return <li key={step.seq} data-kind="answer"><p data-testid="helper-answer" className="m-0 whitespace-pre-wrap break-words text-ui text-fg"><Shown text={step.text ?? ""} lines /></p></li>;
        }
        const call = step as Call;
        const bad = call.status !== "needs_approval" && endOf(call).tone === "stop";
        return (
          <li key={step.seq} data-kind="tool_call" className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-baseline gap-x-2.5 text-body max-nav:grid-cols-[minmax(0,1fr)]">
            <span className="font-mono text-meta text-fg">{toolWords(call.tool || "a tool")}</span>
            <span className="min-w-0 truncate text-fg-dim">{call.input_summary ? <Shown text={call.input_summary} /> : null}</span>
            <span className={`text-right text-meta max-nav:text-left ${bad ? "text-stop" : "text-fg-dimmer"}`}><Shown text={resultOf(call)} /></span>
          </li>
        );
      })}
      {running.map((call) => (
        <li key={call.span_id} data-kind="going" data-testid="helper-going" className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-baseline gap-x-2.5 text-body max-nav:grid-cols-[minmax(0,1fr)]">
          <span className="font-mono text-meta text-fg">{toolWords(call.tool || "a tool")}</span>
          <span className="min-w-0 truncate text-fg-dim">{call.summary ? <Shown text={call.summary} /> : null}</span>
          <span className="text-right text-meta text-brand max-nav:text-left">running{now > call.ts ? <span className="tnum">{` · ${formatDuration(now - call.ts)}`}</span> : null}</span>
        </li>
      ))}
      {live && writing ? <li data-kind="writing"><p data-testid="helper-writing" className="m-0 whitespace-pre-wrap break-words text-ui text-fg"><Shown text={writing} lines /></p></li> : null}
    </ol>
  );
}

/** What Stop says while the helper it asked is still going. Said only then: once the helper has ended, its row says Stopped. */
const ASKED_TO_STOP = "Asked to stop. It ends at its next step.";

/** Stop, for one helper or for every one still going: the run's own cancel, which ends it at its next step. */
async function stopRuns(traces: string[]): Promise<string> {
  try {
    await Promise.all(traces.map((t) => api(`/runs/${encodeURIComponent(t)}/cancel`, { method: "POST" })));
    return ASKED_TO_STOP;
  } catch (error: unknown) {
    return `It did not stop: ${error instanceof Error ? error.message : String(error)}`;
  }
}

function Detail({ node, session, steps, gapped, writing, going, now }: {
  node: SubagentNode; session: string; steps: TraceStep[] | null | undefined; gapped: boolean; writing: string; going: ToolStartedFrame[]; now: number;
}) {
  const [stop, setStop] = useState<string | null>(null);
  const navigate = useNavigate();
  const rows = steps ?? [];
  const asked = rows.find((s) => s.kind === "prompt");
  const label = "text-eyebrow font-semibold uppercase tracking-wide text-fg-dimmer";
  const button = "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-in px-3 text-ui max-nav:h-11 pointer-coarse:h-11";
  /* THE CARD IS IN THE SHEET ABOVE THE BOX, as a paused turn's is: Decide brings it into view there, and only a page with no sheet goes to the Approvals page. */
  const decide = (id: number) => {
    const card = document.querySelector<HTMLElement>(`[data-testid="approval-sheet"] [data-card-id="${id}"]`)
      ?? document.querySelector<HTMLElement>('[data-testid="approval-sheet"]');
    if (card) card.scrollIntoView?.({ block: "nearest" });
    else navigate(`/approvals?card=${encodeURIComponent(String(id))}`);
  };
  return (
    <div data-testid="helper-detail" className="mt-2 flex flex-col gap-3 rounded-m border border-line bg-surface px-4 pb-4 pt-3">
      <div>
        <p className={`m-0 mb-1 ${label}`}>Asked to</p>
        {steps === null ? <p className="m-0 text-body text-fg-dimmer">Reading…</p>
          : steps === undefined ? <p className="m-0 text-body text-fg-dimmer">Its steps could not be read.</p>
          : <p className="m-0 whitespace-pre-wrap break-words text-ui text-fg" data-testid="helper-asked">{asked && asked.kind === "prompt" ? <Shown text={asked.text} lines /> : "—"}</p>}
      </div>
      <div>
        <p className={`m-0 mb-1.5 ${label}`}>What it did</p>
        <Transcript rows={rows} writing={writing} live={isLive(node.status)} going={going} now={now} />
        {gapped ? <p className="m-0 mt-1 text-meta text-fg-dimmer">Some steps were missed while connecting; they are read back when it ends.</p> : null}
      </div>
      {node.pending_card ? (
        <p className="m-0 text-body text-fg" data-testid="helper-card">
          <b className="font-semibold">Waiting on you:</b> <Shown text={node.pending_card.preview} />
        </p>
      ) : null}
      <DecisionRecords traceId={node.trace_id} />
      <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-fg-dimmer">
        {node.model ? <span data-testid="kid-model">{memberSlug(node.model)[1]}</span> : null}
        {node.local == null ? null : <span data-testid="kid-where" className={node.local ? "text-here" : "text-sent"}>{node.local ? "Local" : "Cloud"}</span>}
        {node.started && node.ended && node.ended > node.started ? <span className="tnum">{formatDuration(node.ended - node.started)}</span> : null}
        {node.cost ? <span className="tnum">{usd(node.cost)}</span> : null}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        {node.pending_card ? (
          <button type="button" data-testid="helper-decide" onClick={() => decide(node.pending_card!.id)}
            className={`${button} border-0 bg-brand font-semibold text-brand-ink hover:bg-brand-2`}>Decide</button>
        ) : null}
        {isOpen(node.status) ? (
          <button type="button" disabled={stop === "asking"} data-testid="helper-stop"
            onClick={() => { setStop("asking"); void stopRuns([node.trace_id]).then(setStop); }}
            className={`${button} border border-line-hi bg-surface font-[550] text-fg hover:bg-surface-2 disabled:cursor-default disabled:opacity-60`}>
            <Icon name="stop" size={12} />Stop
          </button>
        ) : null}
        {stop && stop !== "asking" && !(stop === ASKED_TO_STOP && !isOpen(node.status)) ? <span role="status" className="text-meta text-fg-dimmer">{stop}</span> : null}
        <Link to={`/chat/${encodeURIComponent(session)}/watch/${encodeURIComponent(node.trace_id)}`} data-testid="helper-open-full"
          className="ml-auto inline-flex items-center gap-1 text-meta font-medium text-brand no-underline hover:underline max-nav:min-h-11">Open full <Icon name="arrow-right" size={12} /></Link>
      </div>
    </div>
  );
}

function Row({ node, session, startOpen, onChoose }: { node: SubagentNode; session: string; startOpen: boolean; onChoose: (open: boolean) => void }) {
  /* OPEN WHILE IT WORKS, SHUT ONCE IT ENDS, unless the owner chose: a tap (or `?helper=`) holds the row the way it was left. */
  const [chosen, setChosen] = useState<boolean | null>(startOpen || null);
  const open = chosen ?? isOpen(node.status);
  const setOpen = (value: boolean) => { setChosen(value); onChoose(value); };
  const here = useRef<HTMLElement>(null);
  /* The Chats pane's child row opens this one, also while this chat is already open: open it and bring it into view, where the reader asked for it. */
  useEffect(() => {
    if (!startOpen) return;
    setChosen(true);
    here.current?.scrollIntoView?.({ block: "nearest" });
  }, [startOpen]);
  const { steps, gapped, writing, going } = useWatchedSteps(node.trace_id, node.status);
  const live = isLive(node.status);
  const now = useNow(live);
  const stand = standing(node.status);
  // A CALL UNDER WAY IS A STEP IT HAS TAKEN: the line said "0 steps" for the whole of a 40 s command.
  const calls = (steps ?? []).filter((s) => s.kind === "tool_call" && !isLoaded(s)).length + (live ? going.length : 0);
  const took = node.started ? (node.ended ?? (live ? now : null)) : null;
  const elapsed = node.started && took && took > node.started ? formatDuration(took - node.started) : null;
  const name = node.title || "a helper";
  return (
    <article ref={here} data-testid="helper" data-helper={node.trace_id} data-state={stand.words}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} data-testid="helper-toggle"
        className={`flex max-w-full cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-left text-body text-fg-dimmer hover:text-fg-dim ${TAP}`}>
        <span aria-hidden="true" className="chevron-turn inline-flex shrink-0" data-open={open ? "true" : undefined}><Icon name="chevron-down" size={14} /></span>
        {live ? <span className="inline-flex shrink-0"><ThinkingMark size={12} /></span> : null}
        <span className="min-w-0 truncate">
          <span className="font-medium text-fg-dim"><Shown text={name} /></span>
          {" · "}<span className={stand.tone}>{stand.words}</span>
          {steps ? ` · ${calls} ${calls === 1 ? "step" : "steps"}` : ""}
          {elapsed ? <span className="tnum">{` · ${elapsed}`}</span> : null}
          {live && going.length ? <span className="font-mono">{" · "}<Shown text={toolWords(going[going.length - 1]!.tool || "a tool")} /></span> : null}
        </span>
      </button>
      {open ? <Detail node={node} session={session} steps={steps} gapped={gapped} writing={writing} going={going} now={now} /> : null}
    </article>
  );
}

function Helpers({ traceId, count, session }: { traceId: string; count: number; session: string }) {
  const runs = useRevision("runs");
  const cards = useRevision("approvals");
  const wanted = useSearchParams()[0].get("helper");
  const [stopped, setStopped] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [showDone, setShowDone] = useState<boolean | null>(null);
  const [held, setHeld] = useState<ReadonlySet<string>>(() => new Set());
  const tree = useResource<SubagentTree>(() => api<SubagentTree>(`/runs/${encodeURIComponent(traceId)}/subagents`), [traceId, runs, cards]);
  const kids = tree.data?.subagents ?? [];
  /* A SPAWN THE ROOM REFUSED started nothing: `spawnedBy` counts the call, the read counts the helpers, and a read that found none draws no block. */
  if (tree.data && !kids.length) return null;
  const going = kids.filter((k) => isOpen(k.status)).map((k) => k.trace_id);
  /* THE FINISHED ONES FOLD INTO ONE LINE once there are two: the working helpers stay in view, and a done, stopped or failed one is a tap away. */
  const done = kids.filter((k) => !isOpen(k.status));
  const failed = done.filter((k) => k.status === "error").length;
  const folds = done.length > 1;
  const unfolded = !folds || (showDone ?? done.some((k) => k.trace_id === wanted));
  const choose = (id: string) => (open: boolean) => setHeld((was) => { const now = new Set(was); if (open) now.add(id); else now.delete(id); return now; });
  const row = (node: SubagentNode) =>
    <Row key={node.trace_id} node={node} session={session} startOpen={wanted === node.trace_id} onChoose={choose(node.trace_id)} />;
  /* ONE KEYED LIST, so a helper that finishes keeps its row (and the owner's tap) as it moves; one the owner opened stays above the fold. */
  const shown = (k: SubagentNode) => isOpen(k.status) || held.has(k.trace_id);
  const rows = [...kids.filter(shown).map(row),
    folds ? (
      <button key="helpers-finished" type="button" data-testid="helpers-finished" aria-expanded={unfolded} onClick={() => setShowDone(!unfolded)}
        className={`flex cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-left text-body text-fg-dimmer hover:text-fg-dim ${TAP}`}>
        {`${done.length} helpers finished${failed ? ` · ${failed} failed` : ""} · ${unfolded ? "hide" : "show"}`}
      </button>
    ) : null,
    ...(unfolded ? done.filter((k) => !shown(k)).map(row) : [])];
  return (
    <section aria-label="Helpers" data-testid="helpers" className="mb-1 mt-3 flex flex-col gap-1">
      {rows}
      {going.length ? <NotifyOffer /> : null}
      {/* THE STOP LINE HOLDS ITS PLACE from the first helper going, and Stop all asks before it stops anything: it used to appear under the rows the instant a
          second helper started, and the owner's click to look at a helper landed on it and stopped both. One helper's Stop is in its own detail. */}
      {going.length ? (
        <p data-testid="helpers-stop-line" className="m-0 flex min-h-[1.25rem] flex-wrap items-center gap-2 text-meta text-fg-dimmer">
          {going.length > 1 && confirming ? (
            <span data-testid="helpers-stop-confirm" className="inline-flex items-center gap-2">
              <span>Stop {going.length} helpers?</span>
              <button type="button" data-testid="helpers-stop-all-yes" disabled={stopped === "asking"}
                onClick={() => { setConfirming(false); setStopped("asking"); void stopRuns(going).then(setStopped); }}
                className={`cursor-pointer border-0 bg-transparent p-0 text-meta font-medium text-stop underline decoration-line-hi disabled:opacity-60 ${TAP}`}>
                Stop
              </button>
              <button type="button" data-testid="helpers-stop-all-keep" onClick={() => setConfirming(false)}
                className={`cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline decoration-line-hi hover:text-fg ${TAP}`}>
                Keep
              </button>
            </span>
          ) : going.length > 1 ? (
            <button type="button" data-testid="helpers-stop-all" disabled={stopped === "asking"} onClick={() => setConfirming(true)}
              className={`cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline decoration-line-hi hover:text-fg disabled:opacity-60 ${TAP}`}>
              Stop all {going.length} helpers
            </button>
          ) : null}
          {stopped && stopped !== "asking" ? <span role="status">{stopped}</span> : null}
        </p>
      ) : null}
      {tree.error ? <p role="status" className="m-0 text-body text-fg-dimmer">The helpers could not be read.</p> : null}
      {!tree.data && !tree.error ? <p role="status" className="m-0 text-body text-fg-dimmer">{count === 1 ? "A helper started…" : `${count} helpers started…`}</p> : null}
    </section>
  );
}

/** Drawn only for a turn that started something. */
export function HelpersBlock({ traceId, count, session }: { traceId: string; count: number; session: string }) {
  return count && session ? <Helpers traceId={traceId} count={count} session={session} /> : null;
}
