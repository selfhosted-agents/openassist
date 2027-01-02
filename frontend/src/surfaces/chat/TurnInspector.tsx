import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import WhereChip from "../../kernel/ui/WhereChip";
import type { ReactNode } from "react";
import { createPortal } from "react-dom";

import { api } from "../../kernel/lib/api";
import type { Trace, TraceStep } from "../../contract/wire";
import type { Message, Turn } from "../../kernel/lib/turntypes";
import { usd } from "../../kernel/lib/format";
import { compact } from "../../kernel/ui/metrics";
import { DecisionRecords, decidedAs } from "../../kernel/shell/decisionRecords";
import { ranHere } from "./receiptFacts";
import { isFailure, isHeldCall, isRecorded, NOT_RECORDED, OUTCOMES } from "../../kernel/lib/calls";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { seconds } from "./Timeline";
import { firstLine } from "./fenced";

const LazyTimelineBody = lazy(() => import("./TimelineBody"));
const LazySubagentTree = lazy(() => import("./SubagentTree"));

/* THE TURN INSPECTOR: the prototype's "turn trace" panel — a turn's machinery behind one
 * click. The thread itself shows only the compact summary line (`▾ thought 1× · 3 tools ·
 * 6.2s`); pressing it opens this panel: a column on the right of a wide screen, a drawer from
 * the top of a narrow one, and never a block on the chat behind it. Six tabs — Timeline, Tools, Memory, Subagents, Web, Raw JSON — and a footer
 * with this turn's own spend, tokens and cache share.
 *
 * Every number here is the turn's own (`Turn.spent`, `tokensIn/Out`, `cacheRead`), never
 * the conversation's; a stored turn falls back to its model calls' summed costs and
 * tokens, the same arithmetic the thread's summary line already uses. A dollar figure appears
 * only when the server priced it — the client never invents one. Where the backend has
 * no representation at all (a turn that called no web tool), the tab says so rather
 * than inventing one.
 *
 * The overlay is chat's own (`#chat-inspector-root` portal): the shared shell `Inspector`
 * is a reserved column other surfaces depend on, and changing it to a slide-over would
 * move every caller's layout. This one starts closed and costs the thread nothing until
 * a summary is pressed, so the big trace bundle loads only on demand.
 */

type Tab = "timeline" | "tools" | "memory" | "subagents" | "web" | "raw";

const TABS: { id: Tab; label: string }[] = [
  { id: "timeline", label: "Timeline" },
  { id: "tools", label: "Tools" },
  { id: "memory", label: "Memory" },
  { id: "subagents", label: "Subagents" },
  { id: "web", label: "Web" },
  { id: "raw", label: "Raw JSON" },
];

type CallStep = Extract<TraceStep, { kind: "model_call" | "model_skip" }>;
type ToolStep = Extract<TraceStep, { kind: "tool_call" }>;
type MemoryStep = Extract<TraceStep, { kind: "memory" }>;
const isCall = (s: TraceStep): s is CallStep =>
  s.kind === "model_call" || s.kind === "model_skip";
const isTool = (s: TraceStep): s is ToolStep => s.kind === "tool_call";

/* Steps for the tabs. A turn still going draws the steps it streams (the same frames `Timeline` renders), with no fetch. Any other reads the
 * server's trace once, and again when the turn's state moves: the stored record carries what the frames never did, the wall a held or refused
 * call stopped at and why (`rule`, `why`), and the decision on a card. A turn of this session draws its own steps until that read lands, and
 * keeps them if it fails; a stored message, or a turn whose record has a gap, has only the read. Everything the tabs need comes from one record. */
function useInspectorTrace(turn: Turn | undefined, message: Message | undefined) {
  const traceId = turn?.traceId ?? message?.trace_id ?? null;
  const going = turn?.state === "running" || turn?.state === "reconnecting";
  const own = going ? turn?.steps : turn?.steps && !turn.stepsGap ? turn.steps : undefined;
  const [trace, setTrace] = useState<Trace | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (going || !traceId) return;
    let alive = true;
    setTrace(null);
    setFailed(false);
    api<Trace>(`/runs/${encodeURIComponent(traceId)}/trace`)
      .then((t) => { if (alive) setTrace(t); })
      .catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [traceId, going, turn?.state]);
  const stored = going ? undefined : trace?.steps;
  return { traceId, steps: stored ?? own ?? null, trace, failed: failed && !own,
           gapped: !!turn?.stepsGap && !going && !stored };
}

/* A tool call's honest status word: the step's own `outcome` (`core/outcome.py`; `held` is the
 * control plane's word for a call stopped on a card), with latency beside
 * it for the settled ones. Nothing is inferred from the gate or from absence.
 *
 * A CLOSED PAUSE READS AS HOW IT CLOSED, never as "waiting" once it has — "held · allowed
 * once", in the words the Timeline's decided line uses (`decidedAs`, one function for
 * both). An allowed call takes no hue, the same quiet tone a `done` call has; one that did
 * not go ahead (denied, expired, stopped) is `stop`. A FAILED CALL NAMES ITS REASON beside
 * the pill; the row's own first line of `says` is the why in full, composed server-side
 * into the one sentence a reader needs. */
function toolPill(step: ToolStep): { text: string; tone?: "signal" | "stop" } {
  if (isHeldCall(step)) {
    const decided = decidedAs(step);
    if (decided) return { text: `held · ${decided.words}`, tone: decided.tone };
    return { text: "held · waiting approval", tone: "signal" };
  }
  if (isLoaded(step)) return { text: OUTCOMES.loaded.verdict };
  if (step.outcome === "parked") return { text: OUTCOMES.parked.verdict };
  if (!isRecorded(step)) return { text: NOT_RECORDED.verdict };
  if (isFailure(step)) {
    return { text: `${step.outcome === "not_run" ? "did not run" : "failed"} · ${(step.reason || "no reason recorded").replace(/_/g, " ")}`,
             tone: "stop" };
  }
  const when = typeof step.latency_ms === "number" ? ` · ${seconds(step.latency_ms)}` : "";
  return { text: `${step.status === "ok" ? "done" : "—"}${when}` };
}

function ToolRow({ step }: { step: ToolStep }) {
  const pill = toolPill(step);
  /* What came back, as the outside words' own first line, never the harness's label above them; a call that did not run says why it was stopped. */
  const ran = !isLoaded(step) && ["ok", "error", "running"].includes(step.status);
  const out = (ran ? firstLine(step.says || "") : step.why || "").slice(0, 80);
  return (
    <div className="flex items-baseline justify-between gap-3 rounded-lg bg-surface-2 px-3 py-2">
      <div className="min-w-0">
        <p className="m-0 flex items-baseline gap-2 font-mono text-body text-fg">
          {step.tool || "tool"}
          <WhereChip box={step.box} isolated={step.isolated} />
        </p>
        <p className="m-0 mt-0.5 truncate font-mono text-meta text-fg-dim">
          {step.input_summary
            ? `{ ${step.input_summary} }${out ? ` → ${out}` : ""}`
            : out || "parameters not recorded"}
        </p>
      </div>
      <span data-testid="tool-pill"
        className={`flex shrink-0 items-center gap-1.5 rounded-full border border-line
                    px-2 py-0.5 font-mono text-meta
                    ${pill.tone === "signal" ? "text-signal" : pill.tone === "stop" ? "text-stop" : "text-fg-dim"}`}>
        <span aria-hidden="true"
          className={`inline-block h-1.5 w-1.5 rounded-full
                      ${pill.tone === "signal" ? "bg-signal" : pill.tone === "stop" ? "bg-stop" : "bg-fg-dim"}`} />
        {pill.text}
      </span>
    </div>
  );
}

function EmptyTab({ children }: { children: React.ReactNode }) {
  return (
    <p className="m-0 rounded-lg bg-surface-2 px-3 py-6 text-center font-mono text-meta text-fg-dim">
      {children}
    </p>
  );
}

function TabBody({ tab, steps, traceId, turn, failed }: {
  tab: Tab; steps: TraceStep[] | null; traceId: string | null;
  turn: Turn | undefined; failed: boolean;
}) {
  const loaded = useCallback((r: ReactNode) => (
    <Suspense fallback={
      <p className="m-0 py-8 text-center font-mono text-meta text-fg-dimmer">loading…</p>
    }>{r}</Suspense>
  ), []);
  if (failed) {
    return <EmptyTab>couldn't reach the run's record — the thread above is still the truth</EmptyTab>;
  }
  switch (tab) {
    case "timeline":
      if (!steps) {
        return (
          <EmptyTab>
            {traceId
              ? "loading the run's record…"
              : "no trace yet — this turn hasn't been routed"}
          </EmptyTab>
        );
      }
      return loaded(
        <>
          <LazyTimelineBody steps={steps} stepsGap={turn?.stepsGap} traceId={traceId}
            live={turn?.state === "running" || turn?.state === "reconnecting"} />
          {/* ONLY WHAT THE STEPS CANNOT SAY. The decision itself is the paused step's own
              decided row above; drawing its record here too put one decision on screen
              twice. A tap that did not land has no step to carry its sentence. */}
          <div className="mt-3">
            <DecisionRecords traceId={traceId ?? undefined} deadOnly />
          </div>
        </>,
      );
    case "tools": {
      const calls = (steps ?? []).filter(isTool);
      if (!calls.length) return <EmptyTab>this turn called no tools</EmptyTab>;
      return (
        <div className="flex flex-col gap-2">
          {calls.map((s, i) => <ToolRow key={s.span_id ?? `${s.tool}-${i}`} step={s} />)}
        </div>
      );
    }
    case "memory": {
      /* What this turn was HANDED, line by line: the run's own `memory_used`, the same list
         the live `routed` frame carried. `score` is bm25 (lower is better) and only a search
         hit has one — the head, a digest line and a pinned line were not ranked. */
      if (!steps) return <EmptyTab>{traceId ? "loading the run's record…" : "no trace yet — this turn hasn't been routed"}</EmptyTab>;
      const handed = steps.find((s): s is MemoryStep => s.kind === "memory")?.items ?? [];
      if (!handed.length) return <EmptyTab>this turn was handed no memory</EmptyTab>;
      return (
        <ul className="m-0 flex list-none flex-col gap-2 p-0" data-testid="inspector-memory">
          {handed.map((item, i) => (
            <li key={`${item.path}:${item.line_no ?? i}`} className="rounded-lg bg-surface-2 px-3 py-2">
              <p className="m-0 text-body text-fg">
                {item.claim || (item.reason === "head" ? "the head of MEMORY.md" : "(no fact text kept)")}
              </p>
              <p className="m-0 mt-0.5 flex flex-wrap gap-x-3 font-mono text-meta text-fg-dimmer">
                <span>{item.path}{item.line_no ? `:${item.line_no}` : ""}</span>
                <span>{item.reason ?? "unknown"}</span>
                {typeof item.score === "number" ? <span>bm25 {item.score.toFixed(2)}</span> : null}
                {item.terms?.length ? <span data-testid="inspector-memory-terms">matched {item.terms.join(", ")}</span> : null}
              </p>
            </li>
          ))}
        </ul>
      );
    }
    case "subagents":
      if (!traceId) return <EmptyTab>no trace id — helpers appear once the turn is routed</EmptyTab>;
      return loaded(<LazySubagentTree traceId={traceId} />);
    case "web": {
      const web = (steps ?? []).filter(
        (s): s is ToolStep => isTool(s) && /web|brows/i.test(s.tool));
      if (!web.length) return <EmptyTab>this turn searched no web, read no page and used no browser</EmptyTab>;
      return (
        <div className="flex flex-col gap-2">
          {web.map((s, i) => <ToolRow key={s.span_id ?? `${s.tool}-${i}`} step={s} />)}
        </div>
      );
    }
    case "raw": {
      if (!steps && !traceId) return <EmptyTab>no trace yet — this turn hasn't been routed</EmptyTab>;
      const payload = steps
        ? { trace_id: traceId, steps }
        : { trace_id: traceId, loading: true };
      return (
        <div className="rounded-lg bg-surface-2 p-3">
          <pre data-testid="inspector-raw"
            className="m-0 max-h-[48vh] overflow-auto font-mono text-meta text-fg-dim">
            {JSON.stringify(payload, null, 2)}
          </pre>
        </div>
      );
    }
  }
}

/** An Escape another layer owns: one pressed inside another dialog, menu or list (a sheet above the panel), or in a text field that is not the
 *  composer (a rename, an edit), which cancels itself. Everything else the panel takes. */
function ownedElsewhere(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.closest('dialog, [role="dialog"], [role="menu"], [role="listbox"]')) return true;
  if (target.getAttribute("aria-label") === "message") return false;
  return target.isContentEditable || target.closest("input, textarea, select") !== null;
}

export default function TurnInspector({ turn, message, question, onClose }: {
  turn?: Turn;
  message?: Message;
  question: string;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<Tab>("timeline");
  const closeRef = useRef<HTMLButtonElement>(null);
  const { traceId, steps, trace, failed, gapped } = useInspectorTrace(turn, message);

  /* THE PANEL NEVER BLOCKS THE CHAT: nothing behind it is locked, focus is not trapped, and the owner types, sends, scrolls and reads while
   * it is open (it streams beside them). Focus moves in when it opens; Esc closes it from wherever the hand is, the box included, because
   * the topmost thing open takes the press before the run does (`useEscapeStops`), except a press another layer owns: a sheet or a menu
   * above it, a rename or an edit field. Closing gives focus back to the summary that opened it only if focus was still in the panel. */
  const panelRef = useRef<HTMLDivElement>(null);
  /* ONCE, ON OPEN: the thread hands a new `onClose` on every render, and an effect keyed on it re-ran on every streamed word, taking focus
     back to ✕ Close from the box the owner was typing in (a space typed there then pressed Close). */
  const closeNow = useRef(onClose);
  closeNow.current = onClose;
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const inside = (node: EventTarget | Element | null) => node instanceof Node && Boolean(panelRef.current?.contains(node));
    const onKey = (e: KeyboardEvent) => {
      /* Taken already by a layer above (the box sheet a step's chip opened), it is that layer's. */
      if (e.key !== "Escape" || e.defaultPrevented || e.isComposing) return;
      if (!inside(e.target) && ownedElsewhere(e.target)) return;
      /* Claimed, so the page's Escape-stops-the-run listener leaves the run alone. */
      e.preventDefault();
      closeNow.current();
    };
    document.addEventListener("keydown", onKey);
    closeRef.current?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      const now = document.activeElement;
      if (!now || now === document.body || inside(now)) opener?.focus?.();
    };
  }, []);

  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const onTabKeys = (e: React.KeyboardEvent) => {
    const i = TABS.findIndex((t) => t.id === tab);
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const next = (i + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length;
    setTab(TABS[next]!.id);
    tabRefs.current[next]?.focus();
  };

  /* THIS TURN'S OWN LEDGER, per the prototype's footer: estimated cost / tokens /
     cache saved. The live turn's measured spend comes first; a stored turn falls back to
     its model calls' summed costs and tokens — the wire prices model calls, not tool
     calls, so this is the same arithmetic the thread's summary line already uses. A
     figure appears only when the server priced it — the client never invents a dollar
     amount. */
  const footer = useMemo(() => {
    const calls = (steps ?? []).filter(isCall);
    const tokensIn = turn?.tokensIn ?? calls.reduce((n, s) => n + s.tokens_in, 0);
    const tokensOut = turn?.tokensOut ?? calls.reduce((n, s) => n + s.tokens_out, 0);
    const cacheRead = turn?.cacheRead ?? calls.reduce((n, s) => n + s.cache_read, 0);
    const spent = turn?.spent ?? calls.reduce((n, s) => n + s.cost, 0);
    return {
      cost: spent > 0 ? usd(spent) : "—",
      tokens: compact(tokensIn + tokensOut),
      cache: tokensIn + cacheRead > 0
        ? `${Math.round((cacheRead / (tokensIn + cacheRead)) * 100)}%` : "—",
    };
  }, [turn, steps]);

  const model = turn?.model ?? trace?.model;
  const here = turn?.local === true ? true : ranHere((steps ?? []) as Parameters<typeof ranHere>[0]);
  const locality = here === undefined ? null : here ? "stayed on this machine" : "left this machine";

  const panel = (
    <div className="pointer-events-none fixed inset-0 z-50" role="dialog"
      data-testid="turn-inspector"
      aria-label={`turn trace: ${question}`}>
      {/* NO SCRIM: the thread and the composer stay usable while the panel is open. A WIDE SCREEN GIVES IT A COLUMN of its own on the
          right (the conversation makes room for it, `index.css`, `.oa-inspector`), so it covers nothing; a NARROW ONE GETS A DRAWER from
          the top, at most half the screen, so the newest words and the box stay in reach. Its body is its own scroll region
          (`overscroll-behavior: contain`), so a swipe over it never moves the thread. */}
      <div ref={panelRef}
        className="oa-inspector pointer-events-auto absolute inset-x-0 top-0
                   flex max-h-[50dvh] flex-col rounded-b-2xl border-b border-line bg-surface
                   shadow-2xl
                   min-[1100px]:inset-y-0 min-[1100px]:left-auto min-[1100px]:right-0 min-[1100px]:max-h-none min-[1100px]:w-[430px]
                   min-[1100px]:rounded-l-2xl min-[1100px]:rounded-br-none min-[1100px]:border-l min-[1100px]:border-b-0">
        <div className="border-b border-line px-4 pb-3 pt-4">
          <p className="m-0 font-mono text-meta uppercase tracking-widest text-fg-dimmer">
            turn trace
          </p>
          <div className="mt-1 flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h2 className="m-0 truncate text-body font-medium text-fg">{question || "this turn"}</h2>
              <p className="m-0 mt-0.5 font-mono text-meta text-fg-dim">
                {[model, locality].filter(Boolean).join(" · ") || "model not recorded"}
              </p>
            </div>
            <button ref={closeRef} type="button" onClick={onClose} aria-label="close turn trace"
              className="shrink-0 rounded-lg border border-line bg-transparent px-2.5 py-1
                         font-mono text-meta text-fg-dim hover:text-fg cursor-pointer">
              ✕ Close
            </button>
          </div>
          {/* THE TABS WRAP, never scroll: in the 430px column a scrolled row cut "Raw JSON" at the edge and hid that there was more. */}
          <div role="tablist" aria-label="turn trace tabs" onKeyDown={onTabKeys}
            className="mt-3 flex flex-wrap gap-1">
            {TABS.map((t, i) => (
              <button key={t.id} ref={(el) => { tabRefs.current[i] = el; }} role="tab"
                id={`inspector-tab-${t.id}`} aria-selected={tab === t.id}
                aria-controls={`inspector-panel-${t.id}`} tabIndex={tab === t.id ? 0 : -1}
                onClick={() => setTab(t.id)}
                className={`shrink-0 rounded-lg border px-2.5 py-1.5 font-mono text-meta cursor-pointer
                            ${tab === t.id
                              ? "border-line-hi bg-surface-2 text-fg"
                              : "border-transparent bg-transparent text-fg-dim hover:text-fg"}`}>
                {t.label}
              </button>
            ))}
          </div>
        </div>
        <div role="tabpanel" id={`inspector-panel-${tab}`} aria-labelledby={`inspector-tab-${tab}`}
          className="min-h-0 flex-1 overflow-y-auto px-4 py-3 overscroll-contain">
          <TabBody tab={tab} steps={steps} traceId={traceId} turn={turn} failed={failed} />
          {gapped && tab !== "timeline" ? (
            <p className="m-0 mt-3 font-mono text-meta text-fg-dimmer">
              the thread kept only the newest steps, so the timeline tab may show more than
              these tabs do
            </p>
          ) : null}
        </div>
        <div className="grid grid-cols-3 gap-2 border-t border-line px-4 py-3">
          <div>
            <b data-testid="inspector-cost"
              className="block font-mono text-body tnum text-fg">{footer.cost}</b>
            <span className="font-mono text-meta text-fg-dimmer">estimated cost</span>
          </div>
          <div>
            <b data-testid="inspector-tokens"
              className="block font-mono text-body tnum text-fg">{footer.tokens}</b>
            <span className="font-mono text-meta text-fg-dimmer">tokens</span>
          </div>
          <div>
            <b data-testid="inspector-cache"
              className="block font-mono text-body tnum text-fg">{footer.cache}</b>
            <span className="font-mono text-meta text-fg-dimmer">cache saved</span>
          </div>
        </div>
      </div>
    </div>
  );
  const root = document.getElementById("chat-inspector-root");
  return root ? createPortal(panel, root) : panel;
}
