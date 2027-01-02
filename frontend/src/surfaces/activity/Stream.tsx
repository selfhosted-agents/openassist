/* History's Chats and runs tab: every turn and task run, with the tool calls and decisions beside them. The Tool calls tab reads the gateway's record of calls,
 * so a job that failed with no tool call is only here: this is where a failed run shows, at `/activity/runs` and `/activity/errors`, and one
 * task's runs at `/activity/task/<name>` (the Tasks screen's Runs buttons link to it). Two tiles (how many runs, what today cost), filter chips, and one row per
 * thing that happened: when · what · result · cost, in a person's words (`runWords`); the wire's own names, and how much of a run's input was reused, are behind each row's Details. A row with a recorded turn opens it in Chat.
 * A call that paused for the owner's card is the card's one row ("waiting on you", "you allowed it"), not a second "refused" row beside it.
 *
 * WHERE EACH ROW COMES FROM, and none of it is composed here:
 *   turn / job  a run (`GET /runs`), what the room started;
 *   tool        a tool call on the ledger (`GET /events?kind=tool_call`) with the gate's verdict;
 *   held / you  an approval (`GET /approvals`, and its history), the decisions you made.
 */
import { Fragment, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { backgroundOf } from "../../kernel/lib/background";
import { cachedShare, cost, num, usd } from "../../kernel/lib/format";
import type { CallOutcome, Price } from "../../contract/wire";
import { isFailure, isRefusal, isWait } from "../../kernel/lib/calls";
import { isParked } from "../../kernel/lib/parked";
import { useLink, useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { clockSeconds, sinceMidnight } from "../../kernel/ui/clock";
import { Empty, Loaded } from "../../kernel/ui/State";
import WhereChip from "../../kernel/ui/WhereChip";
import { cardHeadline } from "../../kernel/lib/cardframe";
import { askTitle } from "../../kernel/lib/askTitle";
import { taskTitle } from "../../kernel/lib/morning";
import type { Named } from "../../kernel/lib/pluginName";
import { usePluginNames } from "../../kernel/lib/pluginNames";
import { firstLine, opensTrace, type Run, type Runs } from "./callRows";
import { cancelled, cardVerdict, KIND_WORDS, summaryWords, toolTitle, toolVerdict, type Raw } from "./words";
import type { Approval, HistoryPage } from "../../kernel/lib/approvaltypes";

type Event = {
  id: number; trace_id: string; span_id?: string | null; ts: number; kind: string; tool?: string | null;
  model?: string | null; allowed?: number | null; outcome?: CallOutcome; cost?: number | null; status?: string | null;
  input_summary?: string | null;
  /** Where a tool call ran, when the row says (`WhereChip`); absent means no claim. */
  isolated?: boolean; box?: string;
};
type Events = { total: number; events: Event[] };
type Ledger = { cost?: number; runs?: number };

type Row = {
  key: string; at: number; kind: string; what: string; verdict: string;
  tone: "signal" | "stop" | "here" | "sent" | "neutral"; cost: number | null;
  /** A run's price state (`core/cost/pricestate.py`): its cost reads "local" or "not priced" by it, never a $0 nobody priced. */
  price?: Price;
  trace?: string | null; decision: boolean; error: boolean; job?: string | null;
  /** Held on a card nobody has decided: it opens the thread, where the card can be tapped. */
  waiting?: boolean;
  /** A tool call's `box` / `isolated`, for the chip; absent means the row makes no claim. */
  box?: string; isolated?: boolean;
  /** The wire's own words for the row (the tool's wire name, the run's status, the trace), one tap behind Details. */
  raw: Raw;
};

const SHOWN = 100;

type Filter = "runs" | "errors";
const FILTERS: { key: Filter; label: string; to: string }[] = [
  { key: "runs", label: "runs", to: "/activity/runs" },
  { key: "errors", label: "errors", to: "/activity/errors" },
];

const TONE: Record<Row["tone"], string> = {
  signal: "text-signal", stop: "text-stop", here: "text-here", sent: "text-sent",
  neutral: "text-fg-dim",
};

const RUN_ERRORS = new Set(["error", "budget_exceeded", "timeout", "failed", "cancelled"]);

function runRow(run: Run): Row {
  const status = String(run.status || "");
  const cached = cachedShare(run.total_input ?? 0, run.cache_read ?? 0);
  const where = run.model ? `${run.model}${run.local == null ? "" : ` · ${run.local ? "stayed on this machine" : "left this machine"}`}` : "";
  let verdict = "answered";
  let tone: Row["tone"] = "neutral";
  if (isParked(status)) {
    verdict = "held · waiting on you";
    tone = "signal";
  } else if (status.split(":")[0] === "refused") {
    // `refused:rate_limited` is still a refusal — the suffix is detail, so the base is
    // matched the way run_state (core/runs/states.py) treats every `refused*` as refused.
    verdict = "refused";
    tone = "stop";
  } else if (RUN_ERRORS.has(status.split(":")[0] ?? "")) {
    // Statuses carry composite detail (`error:rate_limited` — runbus appends the suffix),
    // so the set is matched against the base, the way the server's own run_state does.
    verdict = `${status.replace(/_/g, " ")}${run.output ? ` · ${firstLine(run.output, 48)}` : ""}`;
    tone = "stop";
  } else if (status === "blocked") {
    // Neither an error nor a clean "ran": a job (curation, migration 090) that could not
    // reach a local model. The reason rides in `run.output`, shown here rather than only
    // on a hover nobody triggers on a row that otherwise reads as unremarkable.
    verdict = `blocked${run.output ? ` · ${firstLine(run.output, 48)}` : ""}`;
    tone = "signal";
  } else if (status === "running") {
    verdict = "running";
  } else if (run.occurrence === "unfinished") {
    // The run finished and the clock's occurrence says it did not do the work (every tool failed or was refused, or it said nothing): amber, as Tasks and Today say it.
    verdict = "didn't finish";
    tone = "signal";
  } else if (run.job) {
    verdict = run.local ? "ran here" : "ran";
  }
  return {
    key: `run:${run.trace_id}`, at: Number(run.started_ts || 0),
    kind: run.job ? "job" : "turn",
    what: run.job ? `${taskTitle(run.job)}${where ? ` · ${where}` : ""}` : where || firstLine(run.raw_prompt || run.task),
    verdict, tone, cost: run.cost ?? null, price: run.price, trace: run.trace_id,
    decision: false, error: tone === "stop" && status.split(":")[0] !== "refused", job: run.job,
    waiting: isParked(status),
    raw: [["status", status || "—"], ["trace", run.trace_id], ...(run.model ? [["model", run.model] as [string, string]] : []),
      ...(cached == null ? [] : [["input reused", `${cached}%`] as [string, string]])],
  };
}

function toolRow(event: Event, plugins: readonly Named[]): Row {
  const failed = isFailure(event);
  return {
    key: `tool:${event.id}`, at: Number(event.ts || 0), kind: "tool",
    what: `${toolTitle(event.tool, plugins)}${event.input_summary ? ` · ${firstLine(summaryWords(event.input_summary), 72)}` : ""}`,
    verdict: toolVerdict(event), tone: isRefusal(event) || failed ? "stop" : "neutral",
    cost: event.cost ? Number(event.cost) : null, trace: event.trace_id,
    decision: true, error: failed,
    ...(event.box ? { box: event.box } : {}),
    ...(event.isolated === false ? { isolated: false } : {}),
    raw: [["tool", event.tool || "—"], ["status", event.status || "—"], ["gate", isRefusal(event) ? "refused" : event.allowed === 1 ? "allowed" : "no decision"], ["trace", event.trace_id]],
  };
}

function approvalRow(row: Approval, plugins: readonly Named[]): Row {
  const action = firstLine(summaryWords(row.preview?.action ? cardHeadline(row.preview.action, row.preview.tool || row.tool) : row.input_digest || row.sentence || ""), 72);
  const decided = row.decided_at != null;
  const verdict = cardVerdict(row);
  // WHOSE CARD, for a background task's — the thread's own label (`ApprovalCard`'s
  // `backgroundLabel`): its question is about work left running, not what was just asked.
  const task = row.parent_trace_id
    ? `${backgroundOf(row.run_title)} · ` : "";
  /* A card for an install, a task, an endpoint is named by what it asks (`askTitle`, the title every other page gives it), not by the column the row keeps: `plugin · {"job": …}` is not a name. */
  const call = !row.kind || row.kind === "plugin_tool" || row.kind === "other";
  return {
    key: `approval:${row.id}`, at: Number(decided ? row.decided_at : row.requested_at) || 0,
    kind: call ? "tool" : "card",
    what: call ? `${task}${toolTitle(row.tool, plugins, row.plugin)}${action ? ` · ${action}` : ""}` : `${task}${firstLine(askTitle(row, plugins), 90)}`,
    verdict, tone: !decided ? "signal" : row.decision === "approved" || cancelled(row) ? "neutral" : "stop",
    cost: null, trace: row.trace_id, decision: true, error: false, waiting: !decided,
    raw: [["tool", row.tool || "—"], ["card", String(row.id)], ["trace", row.trace_id || "—"]],
  };
}

export default function Stream() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const task = /^\/activity\/task\/([^/]+)/.exec(pathname)?.[1];
  const taskName = task ? decodeURIComponent(task) : null;
  const filter: Filter = (FILTERS.find((f) => f.to === pathname)?.key) ?? "runs";

  const runsRev = useRevision("runs");
  const eventsRev = useRevision("events");
  const approvalsRev = useRevision("approvals");
  const runs = useResource<Runs>(() => api<Runs>("/runs?limit=500"), [runsRev]);
  const tools = useResource<Events>(() => api<Events>("/events?kind=tool_call&limit=200"), [eventsRev]);
  /* Today's cost is the ledger's own sum over today's window, never a client-side sum.
     `days=0` means "the month" server-side, so the window never emits zero: the first 43 ms
     after midnight would otherwise round to "0.000000" and the month would draw as today. */
  const today = useResource<Ledger>(
    () => api<Ledger>(`/ledger?days=${sinceMidnight(Date.now())}`),
    [eventsRev]);
  const held = useResource<Approval[]>(() => api<Approval[]>("/approvals"), [approvalsRev]);
  const plugins = usePluginNames();
  const decided = useResource<HistoryPage>(
    () => api<HistoryPage>("/approvals?state=history&limit=100"), [approvalsRev]);

  const conversationOf = new Map((runs.data?.items || []).map((r) => [r.trace_id, r.conversation_id]));
  const opens = ({ trace, waiting }: Row) => opensTrace(conversationOf, trace, waiting);

  const cards = [...(held.data || []), ...(decided.data?.items || [])];
  const approvals = cards.map((card) => approvalRow(card, plugins));
  /* A CALL THAT PAUSED FOR THE OWNER'S CARD IS NOT A REFUSAL: the gate wrote it as a held call (allowed 0), and the card says how it ended. The card is the row; the call is not
     listed a second time as "refused". */
  const paused = new Set(cards.filter((card) => card.trace_id && card.span_id).map((card) => `${card.trace_id}:${card.span_id}`));
  const calls = (tools.data?.events || []).filter((event) => !((isRefusal(event) || isWait(event)) && event.span_id && paused.has(`${event.trace_id}:${event.span_id}`)));
  let rows: Row[] = [...(runs.data?.items || []).map(runRow),
    ...calls.map((event) => toolRow(event, plugins)), ...approvals];
  if (taskName) rows = rows.filter((r) => r.job === taskName);
  else if (filter === "errors") rows = rows.filter((r) => r.error);
  rows.sort((a, b) => b.at - a.at);
  const total = rows.length;
  rows = rows.slice(0, SHOWN);

  const failed = tools.error || held.error || decided.error;
  /* A tile claims a measurement only once the ledger has answered: a failed read (even one
     that follows an earlier good answer) and a read still in flight both say so instead of
     reading as a served empty day. */
  const ledger = today.error ? "failed" : today.data ? "read" : "loading";
  const spentToday = ledger === "read" ? today.data?.cost : undefined;
  const unread = ledger === "failed" ? "the log read failed, so nothing is shown"
    : "not measured yet";
  const { state: link } = useLink();

  return (
    <>
      <div className="grid gap-3 grid-cols-2 max-[900px]:grid-cols-1 mb-5" data-testid="honesty">
        <Tile value={runs.data ? num(runs.data.total) : "—"} unit="runs"
          name="Runs" tone="text-fg"
          says="chats and tasks your assistant started" />
        <Tile value={spentToday === undefined ? "—" : usd(spentToday)} unit="today"
          name="Today's cost" tone="text-fg" alert={ledger === "failed"}
          says={ledger !== "read" ? unread
            : spentToday ? "what today's calls cost on their endpoints"
            : "every call today was on a free endpoint; a metered one would show here"} />
      </div>
      <FilterNav current={taskName ? null : filter} taskName={taskName}
        /* The shell's one live stream (`GET /events/stream`, opened by `kernel/lib/stream`)
           moves the revisions these reads are keyed on, so rows arrive as they happen; the
           light says whether that stream is open. */
        live={<span className={`ml-auto font-mono text-meta ${link === "live" ? "text-live" : "text-fg-dimmer"}`}
          title={link === "live" ? "rows arrive as they happen" : `live updates: ${link}`}>
          {link === "live" ? "● live" : `○ ${link}`}
        </span>} />
      {/* The runs are what the room started, so their read is the one whose three states the screen wears; a failed side read
          (tools, approvals) is named above the rows. */}
      <Loaded resource={runs} skeleton={8}>
        {() => (!rows.length ? (
          <Empty kind={filter === "runs" && !taskName ? "first-run" : "filtered"}
            onClear={() => navigate("/activity/runs")}
            title={taskName ? `${taskName} has not run yet.` : "Nothing here yet."}
            hint={filter === "runs" && !taskName
              ? "A turn in Chat or a task firing is the first row." : undefined} />
        ) : (
          <>
            {failed ? (
              <p role="alert" className="m-0 mb-2 text-meta text-stop">
                part of the stream did not load: {failed}
              </p>
            ) : null}
            <StreamTable rows={rows} opens={opens} />
            <p className="mt-3 mb-0 text-meta text-fg-dimmer">
              {total > SHOWN ? `The newest ${SHOWN} of ${num(total)}. ` : ""}
              Open a row to see it in Chat. Details shows the names the system uses.
            </p>
          </>
        ))}
      </Loaded>
    </>
  );
}

/* The runs readings: every reading is a path. `current` is the chip that is on. */
function FilterNav({ current, taskName, live }: { current: Filter | null; taskName?: string | null; live?: ReactNode }) {
  const chip = (on: boolean) => `no-underline rounded-pill border px-2.5 py-0.5 font-mono text-meta
                          ${on ? "border-line-hi bg-surface-3 text-fg"
                               : "border-line text-fg-dim hover:text-fg hover:bg-surface-2"}`;
  return (
    <nav aria-label="filter" className="flex flex-wrap items-center gap-1.5 mb-3">
      {FILTERS.map((f) => (
        <Link key={f.key} to={f.to} aria-current={f.key === current ? "page" : undefined}
          className={chip(f.key === current)}>{f.label}</Link>
      ))}
      {taskName ? (
        <span className="rounded-pill border border-line-hi bg-surface-3 px-2.5 py-0.5
                         font-mono text-meta text-fg">task · {taskName}</span>
      ) : null}
      {live}
    </nav>
  );
}

function StreamTable({ rows, opens }: { rows: Row[]; opens: (row: Row) => string | null }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const flip = (key: string) => setOpen((was) => { const next = new Set(was); if (!next.delete(key)) next.add(key); return next; });
  return (
    <div className="scroll-x">
      <table className="w-full border-collapse text-meta" data-testid="stream">
        <thead>
          <tr className="text-left font-mono text-eyebrow uppercase text-fg-dimmer">
            <th className="font-normal pb-2 pr-4">when</th>
            <th className="font-normal pb-2 pr-4">what</th>
            <th className="font-normal pb-2 pr-4">result</th>
            <th className="font-normal pb-2 text-right">cost</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const to = opens(row);
            const shown = open.has(row.key);
            return (
              <Fragment key={row.key}>
                <tr onClick={to ? () => navigate(to) : undefined}
                  className={`border-t border-line align-top
                              ${to ? "cursor-pointer hover:bg-surface-2" : ""}`}>
                  <td className="py-1.5 pr-4 font-mono tnum text-fg-dim whitespace-nowrap">
                    {to ? (
                      <Link to={to} onClick={(e) => e.stopPropagation()}
                        className="text-fg-dim no-underline hover:underline">{clockSeconds(row.at)}</Link>
                    ) : clockSeconds(row.at)}
                  </td>
                  <td className="py-1.5 pr-4 text-fg [overflow-wrap:anywhere]">
                    <span className="mr-2 text-fg-dimmer">{KIND_WORDS[row.kind] ?? row.kind}</span>{row.what}
                    <span className="ml-2"><WhereChip box={row.box} isolated={row.isolated} /></span>
                    <button type="button" aria-expanded={shown} onClick={(e) => { e.stopPropagation(); flip(row.key); }}
                      className="ml-2 cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dimmer underline-offset-2 hover:text-fg hover:underline max-nav:min-h-11">
                      Details
                    </button>
                  </td>
                  <td className={`py-1.5 pr-4 ${TONE[row.tone]}`}>
                    {row.verdict}
                  </td>
                  <td className="py-1.5 text-right font-mono tnum text-fg-dim whitespace-nowrap">
                    {row.cost === null ? "—" : row.price === "local" || row.price === "unpriced" ? cost(row.cost, row.price) : usd(row.cost)}
                  </td>
                </tr>
                {shown ? (
                  <tr data-testid="run-details" className="bg-surface-2">
                    <td colSpan={4} className="px-3 py-2">
                      <dl className="m-0 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-0.5 font-mono text-micro text-fg-dim">
                        {row.raw.map(([label, value]) => (<Fragment key={label}><dt className="text-fg-dimmer">{label}</dt><dd className="m-0 break-all">{value}</dd></Fragment>))}
                      </dl>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Tile({ value, unit, name, says, tone, alert }: {
  value: string; unit: string; name: string; says: string; tone: string; alert?: boolean;
}) {
  return (
    <section aria-label={name} className="border border-line rounded p-3 bg-surface">
      <p className="m-0 flex items-baseline gap-2">
        <b className={`font-mono tnum text-num font-medium ${tone}`}>{value}</b>
        <span className="font-mono text-micro uppercase text-fg-dimmer">{unit}</span>
      </p>
      <p className="m-0 mt-1 text-meta">
        <span className="text-fg">{name}</span>
        <span className={alert ? "text-stop" : "text-fg-dim"}
          role={alert ? "alert" : undefined}>: {says}</span>
      </p>
    </section>
  );
}
