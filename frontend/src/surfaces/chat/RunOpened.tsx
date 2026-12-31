/* ONE TURN'S TRACE, as the prototype's trace page draws it: a way back to the chat, "Turn N · what was asked", four figures (wall time,
 * model and tool calls, tokens, cost with how much was cached), the waterfall with its key and its three blocks, the sentinel's decisions
 * as a list, what the turn was handed from memory with a way into Memory, and Export JSON. Activity opens a turn here when it belongs to
 * no conversation (a task's run), and the thread's Details ends here for one that does, so the page reads the run's own record
 * (`GET /runs/{id}`, `GET /runs/{id}/trace`, `GET /memory/turns/{id}`) and nothing typed in. The page draws no Chats pane (the view's
 * `hideOn`), and not the answer of a turn that has a conversation: that is in the thread, which the way back leads to. A run with NO conversation (a task's
 * run) has no thread, so this page is the only place its result lives: it stays one tap away behind a quiet fold, and is never drawn open.
 *
 * A FIGURE THE TRACE DOES NOT CARRY IS NOT DRAWN AS ZERO. The turn's number is its place among the conversation's answers, and only a
 * turn that belongs to one has it; a task's run is named by what it was asked.
 */
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import type { MemoryTurnRead, ParkedRefused, RunParks, Trace } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { formatDuration, num } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { MORNING, nightOf } from "../../kernel/lib/morning";
import { isParked } from "../../kernel/lib/parked";
import { useParked } from "../../kernel/lib/useParked";
import { useResource } from "../../kernel/lib/useResource";
import { HeldHere } from "../../kernel/shell/ApprovalCard";
import { Figure, Figures } from "../../kernel/ui/Figure";
import { Icon } from "../../kernel/ui/Icon";
import { HandedFromMemory } from "../../kernel/ui/claims/HandedFromMemory";
import { Markdown } from "../../kernel/ui/Markdown";
import { Button, Out, Page } from "../../kernel/ui/kit";
import { RefusedNote } from "../../kernel/ui/RefusedNote";
import { Loaded } from "../../kernel/ui/State";
import { Tag } from "../../kernel/ui/Tag";

import { cachedWords, costWords, kilo, statsOf, tokensLabel } from "./traceStats";
import { notPricedOf } from "./receiptFacts";
import { traceRows } from "./traceRows";
import type { SessionDetail } from "../../kernel/lib/turntypes";

const LazyBody = lazy(() => import("./TimelineBody"));

type RunDetail = {
  trace_id?: string;
  task?: string;
  raw_prompt?: string;
  status?: string;
  model?: string;
  job?: string | null;
  output?: string | null;
  conversation?: { id: string; title: string } | null;
  /** Set on a background task's run: the turn that started it, and the title it was given. */
  parent_trace_id?: string | null;
  title?: string | null;
  /** A task's night, from the sentinel's own files and ledger (`core/reads/parked.py`): how many steps this run parked and the words for them,
   *  and what the sentinel refused it. Absent on a server that predates it. */
  parked?: RunParks;
  refused?: ParkedRefused;
};

/** The words that name a turn: what was asked, on one line, cut where a line stops being a name (a pasted page is not a heading). */
const NAME_MAX = 90;
const asked = (run: RunDetail) => {
  const line = (run.raw_prompt || run.task || "").split("\n").find((l) => l.trim())?.trim() ?? "";
  return line.length > NAME_MAX ? `${line.slice(0, NAME_MAX - 1).trimEnd()}…` : line;
};


/** Save the trace as the file the owner asked for: the server's own read, as JSON. */
function exportJson(trace: Trace, id: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(trace, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `trace-${id.slice(0, 8)}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** A task's result, for a run that belongs to no conversation: folded, so it is on the page and not in the way. */
function TaskResult({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label="Its result" className="flex flex-col items-start gap-2">
      <button type="button" aria-expanded={open} aria-controls="task-result" onClick={() => setOpen(!open)}
        className="-ml-2 inline-flex h-7 pointer-coarse:h-11 max-nav:h-11 cursor-pointer items-center gap-1.5 rounded-in border-0 bg-transparent px-2
                   text-body font-[550] text-fg-dimmer hover:bg-surface-2 hover:text-fg aria-expanded:bg-brand-soft aria-expanded:text-brand">
        <Icon name="doc" size={14} />What it said
      </button>
      {open ? (
        <div id="task-result" data-testid="task-result" className="w-full rounded-m border border-line bg-surface px-3.5 py-3 text-body text-fg-dim">
          <Markdown source={text} />
        </div>
      ) : null}
    </section>
  );
}

/** The sentinel's decision on each tool call of the turn, in the order they landed. `span` is the step a link from the mark's panel opened at (`?span=`): its row is marked and brought into view. */
function Decisions({ trace, span }: { trace: Trace; span: string | null }) {
  const rows = traceRows(trace.steps, "normal").rows.filter((row) => row.kind === "tool");
  const at = useRef<HTMLLIElement>(null);
  useEffect(() => { at.current?.scrollIntoView?.({ block: "center" }); }, [span, rows.length]);
  if (!rows.length) return <p className="m-0 text-ui text-fg-dimmer">No tool call was decided in this turn.</p>;
  return (
    <ul data-testid="sentinel-decisions" className="m-0 list-none overflow-hidden rounded-m border border-line bg-surface p-0">
      {rows.map((row) => {
        const here = span !== null && row.step.kind === "tool_call" && row.step.span_id === span;
        return (
        <li key={row.key} ref={here ? at : undefined} aria-current={here ? "location" : undefined}
          className={`flex items-center gap-3 border-t border-line px-3.5 py-2.5 first:border-t-0 ${here ? "bg-brand-soft" : ""}`}>
          <span className="grid size-6 shrink-0 place-items-center rounded-full bg-brand-soft text-brand"><Icon name="security" size={13} /></span>
          <span className="min-w-0 flex-1">
            <span className="flex flex-wrap items-center gap-2">
              <span className="truncate font-mono text-ui text-fg">{row.step.kind === "tool_call" ? row.step.tool : row.name}</span>
              <Tag tone={row.stop ? "stop" : row.needs || row.held ? "signal" : "neutral"}>{row.verdict}</Tag>
            </span>
            {row.rule ? <span className="mt-0.5 block font-mono text-meta text-fg-dimmer">{row.rule}</span> : null}
          </span>
          <span className="shrink-0 text-meta tnum text-fg-dimmer">{row.durMs ? `${row.durMs} ms` : "—"}</span>
        </li>
        );
      })}
    </ul>
  );
}

export function RunOpened({ traceId }: { traceId: string }) {
  const runs = useRevision("runs");
  const resource = useResource<RunDetail>(() => api<RunDetail>(`/runs/${encodeURIComponent(traceId)}`), [traceId, runs]);
  const traced = useResource<Trace>(() => api<Trace>(`/runs/${encodeURIComponent(traceId)}/trace`), [traceId, runs]);
  /* What the turn was handed from memory: drawn only where it was handed something. A turn with no memory read (a 404 here), or handed
     none, draws no section, as the prototype's trace draws one only for a turn that has a read. */
  const handed = useResource<MemoryTurnRead>(() => api<MemoryTurnRead>(`/memory/turns/${encodeURIComponent(traceId)}`), [traceId, runs]);
  const run = resource.data;
  const [params] = useSearchParams();
  /* The card this run left for the owner, if one still waits: the line's way to it. */
  const card = (nightOf(useParked().parked.data)?.cards ?? []).find((c) => c.run_trace === traceId);
  const conversation = run?.conversation?.id;
  const convo = useResource<SessionDetail>(
    () => (conversation ? api<SessionDetail>(`/sessions/${encodeURIComponent(conversation)}`) : Promise.resolve({})), [conversation]);
  const turn = (convo.data?.messages ?? []).filter((m) => m.role === "assistant" && !m.kind).findIndex((m) => m.trace_id === traceId) + 1;
  /* A BACKGROUND TASK'S RUN is read in the conversation that started it, on its own line (`Helpers.tsx`): the way back opens that line. */
  const child = Boolean(run?.parent_trace_id);
  const back = run?.conversation
    ? `/chat/${encodeURIComponent(run.conversation.id)}${child ? `?helper=${encodeURIComponent(traceId)}` : ""}` : "/activity";
  const title = !run ? "Turn" : child ? `Background task · ${run.title || asked(run)}`
    : [turn ? `Turn ${turn}` : run.job ? `Task · ${run.job}` : "Turn", asked(run)].filter(Boolean).join(" · ");
  /* A read that is not a trace (a run too old to have steps, an answer of another shape) draws no figures rather than throwing. */
  const whole = traced.data && Array.isArray(traced.data.steps) ? traced.data : null;
  const stats = whole ? statsOf(whole.steps) : null;
  return (
    <>
    {/* THE WAY BACK IS ONE LINK, above the title, to the conversation this turn is in: the shell draws none for this address (`BackLink`). */}
    <Link to={back} data-testid="back-to-chat" className="mb-2.5 inline-flex w-fit items-center gap-1 self-start text-body text-fg-dim no-underline hover:text-fg">
      <Icon name="chevron-left" size={14} />{run?.conversation || !run ? "Back to chat" : "Back to Activity"}
    </Link>
    <Page title={title} subtitle="Every model call, tool call and safety check decision in this turn." tabs={false}
      actions={whole ? (
        <button type="button" onClick={() => exportJson(whole, traceId)}
          className="inline-flex h-8 pointer-coarse:h-11 cursor-pointer items-center gap-1.5 rounded-in border border-line-hi bg-surface px-3 text-ui font-[550] text-fg hover:bg-surface-2">
          <Icon name="upload" size={15} />Export JSON
        </button>
      ) : null}>
      <Loaded resource={resource}
        isEmpty={(d) => !d || !d.trace_id}
        missing={{ title: "No such turn.", hint: "Nothing here has that id.", action: <Out to="/activity">back to Activity →</Out> }}
        empty={{ title: "No such turn.", hint: "Nothing here has that id." }}>
        {(detail) => (
          <div className="flex max-w-[60rem] flex-col gap-5">
            {detail.parked?.line ? (
              <p data-testid="run-parked" className={`m-0 flex flex-wrap items-center gap-3 text-ui ${detail.parked.open ? "text-signal" : "text-fg-dim"}`}>
                {detail.parked.line}
                {detail.parked.open ? <Button primary size="xs" to={card?.approval_id ? `/approvals?card=${card.approval_id}` : "/today"}>{MORNING.seeCard}</Button> : null}
              </p>
            ) : null}
            {detail.refused?.count ? <RefusedNote refused={detail.refused} now={Date.now()} /> : null}
            {stats ? (
              <Figures testId="trace-figures">
                <Figure value={stats.wallMs === null ? "—" : formatDuration(stats.wallMs)} label="wall time" />
                <Figure value={`${stats.models} · ${stats.tools}`} label="model · tool calls" />
                <Figure value={`${kilo(stats.tokensIn + stats.cached)} / ${num(stats.tokensOut)}`} label={tokensLabel(stats)} />
                <Figure value={<span title={notPricedOf(stats)}>{costWords(stats)}</span>} label={cachedWords(stats)} />
              </Figures>
            ) : null}
            {isParked(detail.status) ? (
              /* A PAUSED RUN IS NOT A FAILED ONE: amber while it waits on the owner, and its card is decided here. */
              <section aria-label="Waiting on you" className="flex flex-col gap-2">
                <p className="m-0 text-ui text-signal">This turn is waiting on you.</p>
                {detail.status === "needs_approval" ? <HeldHere traceId={traceId} /> : null}
              </section>
            ) : detail.status && !detail.status.startsWith("ok") && detail.status !== "running" ? (
              <p role="status" className="m-0 text-ui text-stop">This turn ended: {detail.status.replace(/_/g, " ")}.</p>
            ) : null}
            {!detail.conversation && detail.output ? <TaskResult text={detail.output} /> : null}
            {/* A BACKGROUND TASK'S OWN CONVERSATION: what its parent asked it, word for word, and what it said back. Its report is no message of the thread, so it is here. */}
            {child ? (
              <section aria-labelledby="its-conversation" data-testid="child-conversation" className="flex flex-col gap-2">
                <h2 id="its-conversation" className="m-0 text-title font-semibold text-fg">Its conversation</h2>
                <p className="m-0 text-eyebrow font-semibold uppercase tracking-wide text-fg-dimmer">Asked</p>
                <p data-testid="child-asked" className="m-0 whitespace-pre-wrap break-words rounded-m border border-line bg-surface px-3.5 py-3 text-body text-fg">
                  {detail.raw_prompt || detail.task || "—"}</p>
                <p className="m-0 text-eyebrow font-semibold uppercase tracking-wide text-fg-dimmer">It said</p>
                <div data-testid="child-said" className="rounded-m border border-line bg-surface px-3.5 py-3 text-body text-fg-dim">
                  {detail.output ? <Markdown source={detail.output} /> : <span className="text-fg-dimmer">{detail.status === "running" ? "Still working." : "Nothing yet."}</span>}
                </div>
              </section>
            ) : null}
            <section aria-labelledby="waterfall">
              <h2 id="waterfall" className="m-0 mb-2 text-title font-semibold text-fg">Waterfall</h2>
              <Suspense fallback={<p className="m-0 text-meta text-fg-dimmer">loading the trace…</p>}>
                <LazyBody traceId={traceId} live={detail.status === "running"} inline page min={false} onMin={() => {}} onClose={() => {}} />
              </Suspense>
              <p className="m-0 mt-2 text-meta text-fg-dimmer">Tap a row for its rule, sandbox and result.</p>
            </section>
            <section aria-labelledby="decisions">
              <h2 id="decisions" className="m-0 mb-2 text-title font-semibold text-fg">Safety checks</h2>
              {traced.error ? <p role="alert" className="m-0 text-ui text-stop">The decisions could not be read.</p>
                : whole ? <Decisions trace={whole} span={params.get("span")} /> : <p className="m-0 text-meta text-fg-dimmer">{traced.data ? "This turn kept no steps." : "Reading…"}</p>}
            </section>
            {handed.data && Array.isArray(handed.data.items) && handed.data.items.length ? (
              <section aria-labelledby="handed">
                <h2 id="handed" className="m-0 mb-2 flex items-baseline gap-3 text-title font-semibold text-fg">
                  What this turn was handed from memory
                  <Link to={`/memory/read?t=${encodeURIComponent(traceId)}`} className="ml-auto text-ui font-medium text-brand no-underline hover:underline">
                    Open in Memory</Link>
                </h2>
                <HandedFromMemory read={handed.data} />
              </section>
            ) : handed.error && !handed.notFound ? (
              <p role="alert" className="m-0 text-ui text-stop">What this turn was handed from memory could not be read.</p>
            ) : null}
          </div>
        )}
      </Loaded>
    </Page>
    </>
  );
}
