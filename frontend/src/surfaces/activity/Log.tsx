/* History's Tool calls tab (the Log): one row per tool call, newest first, from the gateway's own record. Each row says the time, the call and the plugin, the
 * turn and what it was about, the rule that decided it in a few words, the host it reached (when the gateway names one) and what became
 * of it; a tap opens the call's sheet (the verdict, the rule whole, the room, where it went, the ledger link), which is also the way on to
 * the plugin's switches and the turn's trace. The two readings and the plugin are the address (`/activity/asked`, `/activity/refused`,
 * `/activity/plugin/<name>`), so a refresh or a link lands on the same rows.
 *
 * Colour is the state and nothing else: amber while a card waits, red for refused, off, denied or expired, green only on a host that stayed
 * on this machine's network. THE PRODUCT'S OWN READS (an audit read, a room starting, a job's lookup) are kept off the owner's Log unless
 * "Include system" is on, and the line under the list counts what is held back. WHAT THE OWNER CHANGED on a plugin (`GET /plugin-changes`) stands among the calls in the
 * whole reading, so an override reads beside the calls it changed; Asked and Refused are about calls and list none. */
import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";

import type { PluginChange, PluginChangePage } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import type { Approval, HistoryPage } from "../../kernel/lib/approvaltypes";
import { whenExact } from "../../kernel/lib/format";
import { staysHere } from "../../kernel/lib/hostPlace";
import { visible } from "../../kernel/lib/visible";
import { pluginName } from "../../kernel/lib/pluginName";
import { plainWire } from "../../kernel/lib/words";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import { isRefused } from "../../kernel/lib/calls";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Pill, Seg } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Sheet } from "../../kernel/ui/Sheet";
import { Loaded } from "../../kernel/ui/State";
import type { Plugin } from "../plugins/types";
import { GrantChip } from "../../kernel/shell/decisionRecords";
import { deriveCalls, firstLine, granted, opensTrace, stamp, type Audit, type AuditLine, type Call, type Run, type Runs, type Show } from "./callRows";
import { LOG, ruleWords, SHEET, tagOf } from "./words";

export const SHOWN = 200;

export const callsPath = (plugin: string | null, show: Show) =>
  `/activity${plugin ? `/plugin/${encodeURIComponent(plugin)}` : ""}${show === "all" ? "" : `/${show}`}`;

/* Which decisions each reading needs from the gateway's log. The filter is the server's, so a rare kind is not lost in a window of
   ordinary calls: a refusal is a `deny` row, and a call you denied is a held one whose card says so. */
const DECISIONS: Record<Show, (string | null)[]> = { all: [null], asked: ["need_approval"], refused: ["deny", "need_approval"] };

const SEGS = LOG.segs.map((seg) => ({ key: seg.key as Show, label: seg.label }));

const EMPTY: Record<Show, { title: string; hint: string }> = {
  all: { title: "No calls yet.", hint: "A tool call in Chat is the first row." },
  asked: { title: "Nothing has asked you yet.", hint: "A call that stops on a card for you is listed here, whatever you decide." },
  refused: { title: "Nothing has been refused.", hint: "A call the gateway refuses, a tool you switched off, or a card you denied is listed here." },
};

const CHANGES_SHOWN = 200;

/** The owner's changes the whole reading draws among its calls, narrowed to the plugin on a plugin's address; none under Asked and Refused, which list calls only.
 *  `since` is the moment of the oldest call listed when the calls were cut short (0 when they were not): the changes are read for the stretch the calls cover. */
export async function readChanges(show: Show, plugin: string | null, since: number): Promise<{ items: PluginChange[]; more: boolean }> {
  if (show !== "all") return { items: [], more: false };
  const page = await api<PluginChangePage>(`/plugin-changes?limit=${CHANGES_SHOWN}${since ? `&since=${since}` : ""}${plugin ? `&plugin=${encodeURIComponent(plugin)}` : ""}`);
  return { items: page.items ?? [], more: page.next !== null && page.next !== undefined };
}

/** The console's own refusal of a call, as the loop wrote it on the call's event: "Denied by policy [rule]: why", or "Refused [rule]: why" (a run with nobody to ask). A call the critic sent
 *  back says "Not run. A reviewer challenged this call: why", which names no rule. */
const DENIED = /^(?:Denied by policy|Refused) \[([^\]]+)\]:\s*([\s\S]*)$/;
/** One row of `GET /events?refused=1` (`core/views/reads/charts.py`): `says` is the refusal in words (off `tool_outputs`). */
type RefusedEvent = { ts?: number; trace_id?: string | null; span_id?: string | null; tool?: string | null; ns?: string | null; says?: string | null; allowed?: number | null; status?: string | null };
const EVENTS_READ = 200;

/** `Audit`, and what could not be read for it: the console's own refusals, when `/events` failed (`missed` holds why). */
export type AuditRead = Audit & { missed?: string };

/** THE CALLS THE CONSOLE REFUSED, as lines of the log: a task name no one could file, a tool this chat was not offered, a connector whose room is down, a call nobody was awake to be asked about, a call the
 *  reviewer sent back. The gateway has no refusal of them, or only an "asked" line, yet the chat says "Refused" and the owner looks here: every call the chat calls refused (`isRefused`: `allowed = 0`,
 *  whatever the status, no wait) is read from the console's own ledger, asked of the server by that rule, and `deriveCalls` drops the ones a gateway line already shows (`withTheConsolesRefusals`). The
 *  connector and the window are the server's, so the cap of 200 is of the rows wanted, never of other connectors' newer ones. When the gateway's lines were cut short, only the events from the oldest line
 *  read on are asked for, so an older refusal the gateway did write is not counted as one it did not. `cut` is true when the events wanted were more than the 200 read. */
async function refusedBeforeTheGate(lines: AuditLine[], truncated: boolean, plugin: string | null): Promise<{ lines: AuditLine[]; cut: boolean }> {
  const stamps = lines.map((line) => Number(line.ts_ms || 0)).filter(Boolean);
  const floor = truncated && stamps.length ? Math.min(...stamps) : 0;
  /* EVERY CALL THE CHAT CALLS "REFUSED", asked of the server by that rule and not by one status. */
  const query = new URLSearchParams({ kind: "tool_call", refused: "1", limit: String(EVENTS_READ) });
  if (floor) query.set("since_ms", String(floor));
  if (plugin) query.set("plugin", plugin);
  const page = await api<{ events?: RefusedEvent[]; total?: number }>(`/events?${query}`);
  const events = (page.events ?? []).filter((event) => isRefused(event));
  return {
    cut: (page.total ?? 0) > (page.events ?? []).length,
    lines: events.filter((event) => event.span_id).map((event) => {
      const said = DENIED.exec(String(event.says ?? "").trim());
      return { ts_ms: event.ts, trace_id: event.trace_id, span_id: event.span_id, tool: event.tool, ns: event.ns, decision: "deny", known: true, fromEvents: true as const,
        rule: said?.[1] ?? "before-the-gate", plain: firstLine(plainWire(said ? said[2]! : String(event.says ?? "").replace(/^Not run\.\s*/, "")), 160) };
    }),
  };
}

export async function readAudit(show: Show, plugin: string | null): Promise<AuditRead> {
  const got = await Promise.all(DECISIONS[show].map((decision) => api<Audit>(
    `/audit?limit=${SHOWN}${decision ? `&decision=${decision}` : ""}${plugin ? `&plugin=${encodeURIComponent(plugin)}` : ""}`)));
  const lines = got.flatMap((g) => g.lines ?? []), truncated = got.some((g) => g.truncated);
  /* A call asked about on a card is listed whatever the owner decided; a call refused before the gate is a refusal, so it is read for every reading but Asked.
   * It is an addition to the gateway's record: when the events cannot be read, the gateway's own lines still show, and `missed` says the list may lack some. */
  if (show === "asked") return { lines, truncated };
  try {
    const before = await refusedBeforeTheGate(lines, truncated, plugin);
    return { lines: [...lines, ...before.lines], truncated: truncated || before.cut };
  } catch (error) {
    return { lines, truncated, missed: error instanceof Error ? error.message : String(error) };
  }
}

/* The host a call reached, and whether it stayed on this machine's network. A call that did not run reached nothing, so its chip says where
   it would have gone and never that anything left. */
function Where({ host, ran }: { host: string; ran: boolean | null }) {
  const here = staysHere(host);
  const title = ran === null ? `whether it ran is not in what was read; its host is ${here ? "on" : "off"} this machine's network`
    : ran ? (here ? "stayed on this machine's network" : "left this machine")
    : `did not run; it would have gone ${here ? "to a host on this machine's network" : "to a host off this machine's network"}`;
  return (
    <span data-testid="host-chip" data-where={here ? "here" : "sent"} data-ran={ran === null ? "unknown" : ran} title={title}
      className="inline-flex items-center gap-1 text-body text-fg-dimmer">
      <span className={here ? "text-here" : "text-sent"}><Icon name={here ? "home" : "external"} size={14} /></span>
      <span className="[overflow-wrap:anywhere]"><Shown text={host} /></span>
    </span>
  );
}

/* A grid, so the columns line up down the list: the time, the call, the host, the tag. On a phone the time and the tag share the first line
   and the call takes the whole width under them, with its host in the line beneath, so a long tool name wraps at its own width. */
function Row({ call, plugins, open }: { call: Call; plugins: Plugin[]; open: () => void }) {
  const tag = tagOf(call);
  const rule = ruleWords(call);
  return (
    <li data-testid="call" data-kind={call.kind} className="border-t border-line first:border-t-0">
      <button type="button" onClick={open} aria-haspopup="dialog"
        className="grid min-h-11 w-full cursor-pointer grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 border-0 bg-transparent px-4 py-3 text-left text-inherit
                   hover:bg-surface-2 active:bg-surface-3 sm:grid-cols-[4.5rem_minmax(0,1fr)_auto_auto]">
        <span className="text-body tnum text-fg-dimmer max-sm:order-1" title={whenExact(call.at)}>{stamp(call.at)}</span>
        <div className="min-w-0 max-sm:order-3 max-sm:col-span-2">
          <p className="m-0 flex flex-wrap items-baseline gap-x-2">
            <span className="font-mono text-ui font-medium text-fg [overflow-wrap:anywhere]"><Shown text={call.tool} /></span>
            {call.plugin ? <span className="text-body text-fg-dimmer"><Shown text={pluginName(call.plugin, plugins)} /></span> : null}
          </p>
          {/* TWO LINES, as the prototype draws a row: the call and its plugin, then what it was about with the rule that decided it as a small chip. */}
          {call.sub || rule ? (
            <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-body text-fg-dim">
              {call.sub ? <span className="[overflow-wrap:anywhere]"><Shown text={call.sub} /></span> : null}
              {rule ? <span className="inline-flex max-w-full rounded-sm bg-surface-3 px-1.5 py-0.5 text-meta text-fg-dim [overflow-wrap:anywhere]"><Shown text={rule} /></span> : null}
            </p>
          ) : null}
          {call.host ? <p className="m-0 mt-0.5 sm:hidden"><Where host={call.host} ran={call.ran} /></p> : null}
        </div>
        <span className="justify-self-end max-sm:hidden">{call.host ? <Where host={call.host} ran={call.ran} /> : null}</span>
        <span className="justify-self-end max-sm:order-2"><Pill tone={tag.tone}>{tag.words}</Pill></span>
      </button>
    </li>
  );
}

/* One call, read whole: the verdict, the rule that decided it in the gateway's own sentence, the room, where it went, what it was about and
   its place in the chain. The way on to the plugin's switches and to the turn's trace, where there is one. */
function Detail({ call, plugins, trace, close }: { call: Call; plugins: Plugin[]; trace: string | null; close: () => void }) {
  const tag = tagOf(call);
  const rule = ruleWords(call);
  const plugin = call.plugin ? pluginName(call.plugin, plugins) : null;
  const row = (label: string, body: React.ReactNode) => (
    <div className="grid grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-1 border-t border-line py-2.5 first:border-t-0">
      <dt className="text-body text-fg-dimmer">{label}</dt>
      <dd className="m-0 text-ui text-fg [overflow-wrap:anywhere]">{body}</dd>
    </div>
  );
  return (
    <Sheet title={call.tool} titleHidden onClose={close} width="w-[min(34rem,calc(100vw-2rem))]">
      <div className="flex flex-col gap-4 p-5">
        <div>
          <h2 className="m-0 font-mono text-lead font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={call.tool} /></h2>
          <p className="m-0 mt-1 text-body text-fg-dim"><Shown text={[plugin, call.sub.split(" · ")[0], whenExact(call.at)].filter(Boolean).join(" · ")} /></p>
        </div>
        <dl className="m-0">
          {/* A tap that wrote a grant opens it here, with Revoke: the call's verdict in the card's own words, as a button (`GrantChip`). */}
          {row(SHEET.verdict, <><Pill tone={tag.tone}>{tag.words}</Pill>
            {granted(call) ? <span className="ml-2"><GrantChip approvalId={call.approvalId} words={call.tag.words} call={call.sub || null} /></span> : null}</>)}
          {row(SHEET.rule, <>{call.plain ? <Shown text={call.plain} /> : rule ? <Shown text={rule} /> : "—"}
            {call.plain && rule ? <span className="mt-1 block text-meta text-fg-dimmer"><Shown text={rule} /></span> : null}</>)}
          {plugin ? row(SHEET.room, <Shown text={plugin} />) : null}
          {call.host ? row(SHEET.where, <><span className="font-mono"><Shown text={call.host} /></span>
            <span className="ml-2 text-body text-fg-dimmer">{staysHere(call.host) ? SHEET.here : SHEET.left}</span></>) : null}
          {call.sub ? row(SHEET.detail, <Shown text={call.sub.split(" · ").slice(plugin ? 1 : 0).join(" · ") || "—"} />) : null}
          {row(SHEET.ledger, <span className="font-mono text-body">{call.prev ? SHEET.chain(call.prev) : SHEET.genesis}</span>)}
        </dl>
        <div className="flex flex-wrap justify-end gap-2">
          {call.plugin ? <Button to={`/plugins/${encodeURIComponent(call.plugin)}`}>{SHEET.switches}</Button> : null}
          {trace ? <Button primary to={trace}>{SHEET.trace}</Button> : null}
        </div>
      </div>
    </Sheet>
  );
}

/* An owner's change on a plugin, among the calls: who it was on and what the owner did, in the time column's place. It opens nothing: the sentence is the whole of it. */
function ChangeRow({ change, plugins }: { change: PluginChange; plugins: Plugin[] }) {
  return (
    <li data-testid="change" className="grid min-h-11 grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 border-t border-line px-4 py-3 first:border-t-0 sm:grid-cols-[4.5rem_minmax(0,1fr)_auto]">
      <span className="text-body tnum text-fg-dimmer max-sm:order-1" title={whenExact(change.at)}>{stamp(change.at)}</span>
      <div className="min-w-0 max-sm:order-3 max-sm:col-span-2">
        <p className="m-0 text-body text-fg-dimmer"><Shown text={pluginName(change.plugin, plugins)} /></p>
        <p className="m-0 text-ui text-fg [overflow-wrap:anywhere]"><Shown text={change.says} /></p>
      </div>
      <span className="justify-self-end max-sm:order-2"><Pill tone="neutral">Changed</Pill></span>
    </li>
  );
}

/* The rows are their own read, keyed by the address's plugin and reading, so a plugin or a segment never shows the last one's rows
   under the next while they are read. */
function Rows({ show, plugin, plugins, cards, cardWindow, runs, failed }: {
  show: Show; plugin: string | null; plugins: Plugin[]; cards: Approval[]; cardWindow: { read: number; total: number } | null;
  runs: Run[]; failed: string;
}) {
  const [params, setParams] = useSearchParams();
  const system = params.get("system") === "1";
  const [opened, setOpened] = useState<string | null>(null);
  const eventsRev = useRevision("events");
  const approvalsRev = useRevision("approvals");
  const audit = useResource<AuditRead>(() => readAudit(show, plugin), [show, plugin, eventsRev, approvalsRev]);
  const conversationOf = new Map(runs.map((r) => [r.trace_id, r.conversation_id]));
  const all = audit.data ? deriveCalls({ lines: audit.data.lines ?? [], cards, runs, show }) : [];
  /* `?rule=` is a card's rule chip: the calls held or decided under that rule, in either spelling of it. */
  const rule = params.get("rule");
  const shown = system ? all : all.filter((c) => !c.system);
  const calls = shown.filter((c) => !rule || c.rule === rule || (c.rule ?? "").endsWith(`:${rule}`));
  const held = all.length - shown.length;
  /* THE CHANGES ARE READ FOR THE STRETCH THE CALLS COVER: when the gateway's log was cut short, from the oldest call listed, so no change sorts under calls that are not shown beside it. */
  const since = audit.data?.truncated && all.length ? Math.min(...all.map((c) => c.at)) : 0;
  const read = Boolean(audit.data);
  const changed = useResource<{ items: PluginChange[]; more: boolean } | null>(
    () => (read ? readChanges(show, plugin, since) : Promise.resolve(null)), [show, plugin, since, read, eventsRev]);
  const changes = changed.data?.items ?? [];
  const lost = [failed, changed.error ? `its changes: ${changed.error}` : ""].filter(Boolean).join(" · ");
  /* ONE LIST IN TIME ORDER: a change is a row among the calls, not a section after them. */
  const rows = [...calls.map((call) => ({ at: call.at, call })), ...changes.map((change) => ({ at: change.at, change }))].sort((a, b) => b.at - a.at);
  const filtered = show !== "all" || plugin !== null || rule !== null;
  /* WHAT WAS NOT READ, said on every reading and the empty one too: a window that cut off rows must not read as "nothing here". */
  const unread = [
    audit.data?.truncated ? LOG.newest(SHOWN, DECISIONS[show].length > 1) : "",
    changed.data?.more ? LOG.newestChanges(CHANGES_SHOWN) : "",
    cardWindow ? LOG.newestCards(cardWindow.read, cardWindow.total, show === "refused") : "",
  ].filter(Boolean).join(" · ");
  const who = plugin ? visible(pluginName(plugin, plugins)) : "";
  const current = calls.find((c) => c.key === opened) ?? null;
  const flip = () => setParams((p) => { const n = new URLSearchParams(p); if (system) n.delete("system"); else n.set("system", "1"); return n; }, { replace: true });
  return (
    <>
      {lost ? <p role="alert" className="m-0 text-meta text-stop">part of the stream did not load, so some rows lack their turn or their card: {visible(lost)}</p> : null}
      {audit.data?.missed ? <p role="alert" data-testid="refusals-unread" className="m-0 text-meta text-stop">{LOG.beforeGateUnread(visible(audit.data.missed))}</p> : null}
      <Loaded resource={audit} read="its calls" skeleton={8} skeletonShape="row" firstRun={!filtered && !held} filtered={filtered}
        isEmpty={() => !rows.length}
        empty={audit.data?.missed ? LOG.unsure : plugin ? { title: show === "all" ? `No calls from ${who} yet.` : `Nothing from ${who} in this reading.`, hint: EMPTY[show].hint } : EMPTY[show]}>
        {() => (
          <ul aria-label="calls" className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
            {rows.map((row) => "call" in row
              ? <Row key={row.call.key} call={row.call} plugins={plugins} open={() => setOpened(row.call.key)} />
              : <ChangeRow key={`change:${row.change.id}`} change={row.change} plugins={plugins} />)}
          </ul>
        )}
      </Loaded>
      {/* THE PROTOTYPE'S ONE NOTE, with the two things it does not draw as quiet words on the same line: the product's own reads (off) and where every turn and run is. */}
      <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-fg-dimmer">
        <span>{LOG.note}</span>
        <label className="inline-flex min-h-6 cursor-pointer items-center gap-1.5 text-fg-dimmer" title={LOG.systemHint}>
          <input type="checkbox" checked={system} onChange={flip} />{LOG.system}
        </label>
        {held && !system ? <span data-testid="system-held">{LOG.systemHidden(held)}</span> : null}
        <span>{LOG.runsLead} <Link to={LOG.runsTo} className="text-fg-dim hover:text-fg">{LOG.runs}</Link></span>
      </p>
      {audit.data && unread ? <p data-testid="window-note" className="m-0 text-meta text-fg-dimmer">{unread}</p> : null}
      {current ? <Detail call={current} plugins={plugins} close={() => setOpened(null)}
        trace={opensTrace(conversationOf, current.trace, current.waiting)} /> : null}
    </>
  );
}

export default function Log({ show }: { show: Show }) {
  const navigate = useNavigate();
  const plugin = useParams().plugin ?? null;
  const approvalsRev = useRevision("approvals");
  const runsRev = useRevision("runs");
  const plugins = useResource<Plugin[]>(() => api<Plugin[]>("/plugins"), [approvalsRev]);
  const waiting = useResource<Approval[]>(() => api<Approval[]>("/approvals"), [approvalsRev]);
  const decided = useResource<HistoryPage>(() => api<HistoryPage>("/approvals?state=history&limit=100"), [approvalsRev]);
  const runs = useResource<Runs>(() => api<Runs>("/runs?limit=500"), [runsRev]);
  const failed = [["its cards", waiting.error ?? decided.error], ["its turns", runs.error], ["its connectors", plugins.error]]
    .filter(([, error]) => error).map(([what, error]) => `${what}: ${error}`).join(" · ");
  const named = (answered(plugins) ?? []).map((p) => p.name);
  if (plugin && !named.includes(plugin)) named.push(plugin);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <label className="sr-only" htmlFor="activity-plugin">{LOG.plugin}</label>
        <select id="activity-plugin" className="input min-h-11 sm:min-h-0" value={plugin ?? ""}
          onChange={(e) => navigate(callsPath(e.target.value || null, show))}>
          <option value="">{LOG.allPlugins}</option>
          {named.map((name) => <option key={name} value={name}>{visible(pluginName(name, plugins.data ?? []))}</option>)}
        </select>
        <Seg label={LOG.outcome} options={SEGS} value={show} onChange={(next) => navigate(callsPath(plugin, next))} />
      </div>
      <Rows key={`${plugin}|${show}`} show={show} plugin={plugin} plugins={plugins.data ?? []} failed={failed}
        cards={[...(waiting.data ?? []), ...(decided.data?.items ?? [])]} runs={runs.data?.items ?? []}
        cardWindow={decided.data && decided.data.total > decided.data.items.length ? { read: decided.data.items.length, total: decided.data.total } : null} />
    </div>
  );
}
