/* THE TIMELINE: one inline, chronological record of an assistant turn — prompt, thinking,
 * tool call (exact arguments and output), thinking, answer. This is the one place
 * that order is drawn.
 *
 * ONE COMPONENT, ONE RENDER, LIVE OR REOPENED. `steps` is `TraceStep[]` — the exact shape
 * `core/reads/trace.py`'s `steps_of` returns and `kernel/lib/tracesteps.ts` builds
 * incrementally from the same frames a live turn streams — so there is no branch here that
 * draws a running turn one way and a stored one another.
 *
 * A RELOADED TURN DRAWS ITS COLLAPSED LINE FROM WHAT `GET /sessions/{id}` ALREADY SENT
 * (`thinking`, `work`) rather than fetching anything for it — the session payload already
 * paid for a count of thoughts and calls. The ordered `/trace` is asked for only once the
 * reader actually expands the row, in `TimelineBody.tsx`.
 *
 * THE HEAVY PART IS LAZY. Pretty-printing a tool's arguments, showing its full recorded
 * output and the per-call verdict table are all useless bytes until a reader opens a turn,
 * so they live in `TimelineBody.tsx`, loaded the way `ChartBlock.tsx` loads `ChartFence`: a
 * dynamic import, so it stays out of the entry bundle.
 */
import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";

import { formatDuration, usd } from "../../kernel/lib/format";

import { AnswerBar, type Pager } from "./AnswerBar";
import Endpoint from "./Endpoint";
import { Receipt } from "./Receipt";
import { neverLeft, receiptOf, stayed, withStoredReach } from "./receiptFacts";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { keepTap, keptTap } from "./detailsTaps";

import type { Approval, CallOutcome, SpanFrame, TraceStep } from "../../contract/wire";

const LazyTimelineBody = lazy(() => import("./TimelineBody"));

export function seconds(ms: number | undefined | null): string {
  if (!ms || ms <= 0) return "0.0s";
  return formatDuration(ms);
}

export { stayed } from "./receiptFacts";

/** The countable facts a collapsed line needs, read off either the real `TraceStep[]` (once
 *  known) or the session payload's `thinking`/`work` (before anyone has asked for more).
 *  Same numbers either way, from one function, so a reader must never see the count change
 *  the moment they expand a turn they had already glanced at collapsed. */
type Row = { kind?: string; ts?: number | null; latency_ms?: number; tokens_in?: number;
             tokens_out?: number; cost?: number; model?: string | null; provider?: string | null;
             overhead?: boolean; local?: boolean; status?: string | null; outcome?: CallOutcome };
type Summary = { thoughts: number; tools: number; skips: number; wallMs: number;
                 tokens: number; cost: number; model: string | null; provider: string | null; local: boolean | undefined };

function summarize(rows: Row[]): Summary {
  let thoughts = 0, tools = 0, skips = 0, tokens = 0, cost = 0;
  let model: string | null = null, provider: string | null = null, local: boolean | undefined;
  const stamped: number[] = [];
  for (const row of rows) {
    if (row.kind === "thinking") thoughts += 1;
    if (row.kind === "tool_call" && !isLoaded(row)) tools += 1;
    if (row.kind === "model_skip") skips += 1;
    if (row.kind === "model_call" || row.kind === "tool_call") {
      tokens += Number(row.tokens_in || 0) + Number(row.tokens_out || 0);
      cost += Number(row.cost || 0);
    }
    if (row.kind === "model_call" && !row.overhead && row.model) {
      model = row.model;
      provider = row.provider ?? null;
      /* WHERE IT RAN IS ONLY WHAT THE CALL RECORDED: a call that recorded nothing, or whose prompt never left, is neither "stayed" nor "left" (`core/util/stayed.py`). */
      local = row.local == null || (!stayed(row) && neverLeft(row)) ? undefined : stayed(row);
    }
    if (row.ts) stamped.push(Number(row.ts) - Number(row.latency_ms || 0), Number(row.ts));
  }
  const wallMs = stamped.length ? Math.max(...stamped) - Math.min(...stamped) : 0;
  return { thoughts, tools, skips, wallMs, tokens, cost, model, provider, local };
}

export type TimelineProps = {
  /** This tab's own reconstruction of the trace, live or already complete — present once a
   *  turn has been watched at all; absent for a message freshly loaded from the session,
   *  which carries `thinking`/`work` instead. */
  steps?: TraceStep[];
  /** `steps` above is known to be missing frames (`Turn.stepsGap`) — draw the collapsed
   *  line from it if there is nothing else, but always ask `/trace` for the truth once this
   *  is expanded rather than rendering a trace known to have a hole in it. */
  stepsGap?: boolean;
  /** The reloaded message's own ingredients for the collapsed line ONLY. Flat and unordered
   *  against each other — `thinking` carries no link to the call it belongs to — which is
   *  exactly why the ordered render waits for `/trace` instead of being built from these. */
  thinking?: string[];
  work?: SpanFrame[];
  /** The stored thread's copy of a turn this tab watched, once the thread has been read after it ended: its `spawn` calls carry how many of their background tasks are
   *  not over and what those tasks did, which no frame does. The receipt lays it over `steps` (`withStoredReach`), so it settles when a task ends. */
  settled?: SpanFrame[];
  traceId?: string | null;
  /** The model that answered, off the `done` frame or `runs.model` — preferred over a
   *  step's own name because a chain may hand off to a later member than the one that
   *  placed the first call. */
  model?: string | null;
  /** Open while the turn is live, unless `onInspect` is set: the thread keeps its receipt
   *  closed and the reader unfolds the trace; the one-turn page opens it live. */
  live?: boolean;
  /** Start expanded regardless of `live` — the one-turn page (`RunOpened.tsx`) is nothing
   *  BUT this trace, so there is no collapsed state worth defaulting to. */
  defaultOpen?: boolean;
  /** Open the turn inspector (`./TurnInspector.tsx`): the unfolded trace offers it in its
   *  footer for the detail the rows do not carry. Present in the thread; absent in
   *  `RunOpened`, which keeps the plain inline expansion. */
  onInspect?: () => void;
  /** The cards this tab knows, so a held call's trace row can name its rule and reason. */
  approvals?: Approval[];
  /** A card is pending now, for a turn reloaded from the session (it holds no `approvals`): the receipt counts a held call nobody has
   *  decided as "waiting", not "asked". */
  waiting?: boolean;
  /** The answer bar's other two buttons (`./AnswerBar.tsx`): each is drawn only where the thread gives it something to do. */
  onCopy?: () => void;
  onAgain?: () => void;
  onFork?: () => void;
  /** Which version of the answer this is, when it was asked again. */
  pager?: Pager;
};

/* EVERY DISCLOSURE HERE IS A REAL `<button aria-expanded>`, never `<details>/<summary>`:
   Chromium exposes `<summary>` with role `group`, so a fold built the native way is
   unreachable to anyone — or anything — looking for the control by the role a disclosure
   actually has. Learned building the Thinking fold this replaces; kept here because it is
   the same shape of control, several times over, in the one component most likely to grow
   another one. */

/** One turn's timeline: collapsed to a summary line, expanded to the chronological steps. */
export function Timeline({ steps, stepsGap, thinking, work, settled, traceId, model,
                          live = false, defaultOpen, onInspect, approvals, waiting, onCopy, onAgain, onFork, pager }: TimelineProps) {
  // The owner's own Details tap on this trace, kept across the remount from the live run to the stored message (`detailsTaps.ts`).
  const kept = keptTap(traceId);
  const [open, setOpenState] = useState(kept ?? defaultOpen ?? (live && !onInspect));
  const setOpen = (next: boolean) => { setOpenState(next); if (toggled.current) keepTap(traceId, next); };
  const [min, setMin] = useState(false);
  // THE READER'S OWN TOGGLE WINS, FOREVER, ONCE PRESSED. `wasLive` is what tells a turn
  // that just finished from one that was never live (a reopened message has nothing to
  // collapse FROM) — only the true→false edge closes the disclosure, and only when
  // `toggled` is still false. Both are refs rather than state: neither should itself cause
  // a render, and a ref set from an event handler is read by the very next effect run,
  // which a state update racing this same commit would not guarantee.
  const wasLive = useRef(live);
  // `toggled` is a tap in THIS mount (it scrolls the panel into view); `remembered` is one from before the remount, which keeps the fold as
  // the owner left it but never scrolls: a restored preference is not a gesture.
  const toggled = useRef(false);
  const remembered = kept !== undefined;
  useEffect(() => {
    if (wasLive.current && !live && !toggled.current && !remembered && !onInspect) setOpen(false);
    wasLive.current = live;
  }, [live]); // eslint-disable-line react-hooks/exhaustive-deps
  // THE NOTE OUTLIVED THE HOLE IT DESCRIBED. `stepsGap` is the PARENT's flag and this
  // component does not clear it — but `TimelineBody` fetches `/trace` independently of
  // whatever cleared (or didn't) the flag upstream, and once that fetch resolves, THIS
  // reader's copy of the trace is provably complete regardless of what the note still says.
  // `gapResolved` is local and reset on a fresh gap (`wasGapped`'s false→true edge) so a
  // second reconnect gets its own note rather than inheriting the first one's resolution.
  /* DETAILS OPENS WITH ITS PANEL IN VIEW. The newest answer sits against the composer, so a panel unfolded under it opened below the fold with a sliver
     showing; the owner's own tap brings it up, once the lazy body has drawn (nearest: a panel already in view does not move). Never on a render the owner did not ask for. */
  /* ONLY ON THE TAP THAT OPENS IT, never again: keyed on `onInspect`, which the thread makes afresh on every render, this ran on every
     streamed token of a LATER turn while an earlier Details stayed open, and "nearest" pulled a reader following the stream at the bottom back up to that
     panel. Keyed on the panel opening, and on whether the thread has an inspector at all. */
  const frame = useRef<HTMLDivElement>(null);
  const inspecting = Boolean(onInspect);
  useEffect(() => {
    if (!open || !toggled.current || !inspecting) return;
    const quick = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    const show = () => frame.current?.scrollIntoView?.({ block: "nearest", behavior: quick ? "auto" : "smooth" });
    const timers = [window.setTimeout(show, 150), window.setTimeout(show, 600)];
    return () => timers.forEach((t) => window.clearTimeout(t));
  }, [open, inspecting]);
  const wasGapped = useRef(stepsGap);
  const [gapResolved, setGapResolved] = useState(false);
  /* THE TRACE DETAILS FETCHED, which is whole where this tab's `steps` had a hole: the receipt is counted from it (a reconnect may have lost a web call or a cost). */
  const [whole, setWhole] = useState<TraceStep[] | null>(null);
  const resolved = useCallback((fetched: TraceStep[]) => { setGapResolved(true); setWhole(fetched); }, []);
  useEffect(() => {
    if (!wasGapped.current && stepsGap) { setGapResolved(false); setWhole(null); }
    wasGapped.current = stepsGap;
  }, [stepsGap]);
  // A GAP NEVER EMPTIES THE SUMMARY. `stepsGap` says this tab's own `steps` MAY be missing
  // frames a reconnect could not safely replay (`runfollow.ts`'s `reattach`) — it says
  // nothing about whether `steps` is otherwise usable, and a live turn always has at least
  // its own prompt step. Discarding it here on a gap is the bug this reads: the toggle,
  // and everything already known, must survive a dropped connection.
  const haveSteps = Boolean(steps && steps.length);
  const summary = haveSteps
    ? summarize(steps as Row[])
    : summarize([
        ...(thinking || []).map(() => ({ kind: "thinking" }) as Row),
        ...(work || []) as Row[],
      ]);
  const who = model || summary.model || "";
  const here = who && summary.provider ? summary.local : undefined;

  // NEVER NULL FOR A LIVE TURN, OR ONE THAT ALREADY HAS STEPS. `haveSteps` stands in for
  // "there is a real trace behind this, even an empty-looking one" rather than a bare
  // `traceId` check: `merge.ts`'s revived plan card carries a trace id for a run that has
  // not happened yet, and most ordinary turns call no tool and think nothing at all —
  // a bare `traceId` guard would put an empty "no steps
  // recorded" line under nearly every short answer, which is the noise this rule exists to
  // avoid, not the blank-on-reconnect bug it was written for. `live` covers the turn actually
  // in flight regardless of what has landed yet.
  const traced = live || haveSteps || Boolean(who || summary.thoughts || summary.tools || summary.skips);
  if (!traced && !(onInspect && (onCopy || onAgain || onFork || pager))) return null;

  const label = [
    summary.thoughts ? `thought ${summary.thoughts}×` : null,
    summary.tools ? `${summary.tools} tool${summary.tools === 1 ? "" : "s"}` : null,
    summary.skips ? `${summary.skips} skipped` : null,
    summary.wallMs ? seconds(summary.wallMs) : null,
  ].filter(Boolean).join(" · ") || "no steps recorded";

  /* IN THE THREAD THE ANSWER BAR (`./AnswerBar.tsx`) CARRIES THE TURN'S RECEIPT (`./Receipt.tsx`, facts from `./receiptFacts.ts`), and
     its Details button unfolds the trace under the turn (`./TraceSection.tsx`, lazy). Only what the turn's rows carry is drawn: a
     missing fact is a missing cell, never a guessed one. The inspector stays one click from the unfolded trace for the detail the
     rows do not carry. */
  // VISIBLE EVEN COLLAPSED, because the toggle is: a reader deciding whether to open a
  // gapped turn needs to know the count beside it is provisional before they open it, not
  // after. The lazy body's own fetch of `/trace` resolves it (`onResolved`).
  const gapNote = stepsGap && !gapResolved ? (
    <p className="m-0 mt-0.5 font-mono text-meta text-fg-dimmer" data-testid="timeline-gap-note">
      may be missing steps; {onInspect ? "open the trace" : "reopen"} to refresh
    </p>
  ) : null;
  const body = (inline: boolean) => open ? (
    <Suspense fallback={inline ? null : (
      <p className="m-0 mt-1 font-mono text-meta text-fg-dimmer">loading the timeline…</p>)}>
      <LazyTimelineBody steps={haveSteps ? steps : undefined} stepsGap={stepsGap}
        traceId={traceId ?? null} live={live} onResolved={resolved}
        {...(inline ? { inline: true as const, approvals, settled, min, onMin: setMin, onInspect,
                        onClose: () => { toggled.current = true; setOpen(false); setMin(false); } }
                    : {})} />
    </Suspense>
  ) : null;

  if (onInspect) {
    const counted = stepsGap && gapResolved && whole ? whole : haveSteps ? steps : undefined;
    const watched = (counted ?? work) as Parameters<typeof receiptOf>[0];
    const rows = counted ? withStoredReach(watched ?? [], settled as Parameters<typeof withStoredReach>[1]) : watched;
    const facts = receiptOf(rows ?? [], who || null, approvals ? approvals.length : null, Boolean(waiting));
    return (
      <div data-testid="timeline" ref={frame}>
        <AnswerBar open={open} onCopy={onCopy} onAgain={onAgain} onFork={onFork} pager={pager}
          onToggle={traced ? () => { toggled.current = true; setOpen(!open); setMin(false); } : undefined}>
          {traced ? <Receipt facts={facts} partial={live} detailed={open} /> : null}
        </AnswerBar>
        {body(true)}
        {gapNote}
      </div>
    );
  }

  return (
    <div className="mt-2" data-testid="timeline">
      <p className="m-0 flex flex-wrap items-baseline gap-x-1.5 font-mono text-meta tnum
                    text-fg-dimmer">
        {who ? <span className="text-fg-dim">{who}</span> : null}
        {here !== undefined ? (
          <>
            <span aria-hidden="true">·</span>
            <span className={here ? "text-here" : "text-sent"}>
              {here ? "stayed on this machine" : "left this machine"}
            </span>
          </>
        ) : null}
        {summary.provider ? (
          <>
            <span aria-hidden="true">·</span>
            <Endpoint slug={summary.provider} />
          </>
        ) : null}
        {summary.tokens ? (
          <><span aria-hidden="true">·</span><span>{summary.tokens} tok</span></>
        ) : null}
        {summary.cost ? (
          <><span aria-hidden="true">·</span><span>{usd(summary.cost)}</span></>
        ) : null}
        <span aria-hidden="true">·</span>
        <button type="button" onClick={() => { toggled.current = true; setOpen(!open); }}
          aria-expanded={open} data-testid="timeline-toggle"
          className="inline-flex items-baseline gap-1 bg-transparent border-0 p-0
                     font-mono text-meta tnum text-fg-dim hover:text-fg cursor-pointer">
          <span aria-hidden="true" className="chevron-turn inline-block"
            data-open={open ? "true" : undefined}>▾</span>
          {label}
        </button>
      </p>
      {gapNote}
      {body(false)}
    </div>
  );
}
