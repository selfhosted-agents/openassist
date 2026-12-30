/* Activity's Usage tab: what it costs. Today against the day's cap, the last seven days, how much of the prompt came from cache and what a
 * task costs, then the fortnight as bars, the week by model and the cost of each task. EVERY FIGURE IS THE LEDGER'S, priced per call
 * from the price book (`GET /ledger`, `/ledger/days`) and drawn by the product's one cost rule; a figure whose read failed is not drawn,
 * and a model or an agent says what its figure may by the server's price state (`core/cost/pricestate.py`): "local" when it ran on this machine, which is the
 * point, and "not priced" when its calls went to an endpoint declared free of charge, never a $0 nobody priced. */
import { api } from "../../kernel/lib/api";
import { cost } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { answered, useResource } from "../../kernel/lib/useResource";
import type { Ledger, LedgerAgent, LedgerPlugin, LedgerTask, Price } from "../../contract/wire";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { Shown } from "../../kernel/ui/Shown";
import { Cap, CAP_KEY } from "./Cap";
import { sinceMidnight } from "../../kernel/ui/clock";
import { USAGE } from "./words";

type Days = { days: { start_ms: number; end_ms: number; cost: number }[] };
type Levers = { settings: { key: string; value: unknown }[] };

const usd = (n: number | null | undefined): string => (n === null || n === undefined ? "—" : cost(n, "priced") ?? "—");
/** A model's or an agent's week by its price state: "local", "not priced", or its dollars. */
const spent = (n: number, price: Price | undefined): string => (price === "local" || price === "unpriced" ? cost(n, price) ?? "—" : usd(n));

/** Local midnights from the first of the window's days to the one after the last: 15 marks name 14 days, the last of them today. */
function boundsOf(now: number): number[] {
  const marks: number[] = [];
  for (let back = USAGE.days - 1; back >= -1; back--) {
    const day = new Date(now);
    day.setHours(0, 0, 0, 0);
    day.setDate(day.getDate() - back);
    marks.push(day.getTime());
  }
  return marks;
}

function Stat({ value, label }: { value: string; label: string }) {
  return (
    <div className="card p-4">
      <div className="text-[1.625rem] font-bold leading-tight text-fg tnum">{value}</div>
      <div className="text-body text-fg-dim">{label}</div>
    </div>
  );
}

/** The fortnight as columns, each as tall as its day's cost against the dearest day, today's the full brand and the others quieter. */
function Fortnight({ days }: { days: Days["days"] }) {
  const top = Math.max(...days.map((d) => d.cost), 0);
  return (
    <section className="card card-pad" aria-label={USAGE.fortnight}>
      <h3 className="m-0 text-ui font-semibold text-fg">{USAGE.fortnight}</h3>
      <div className="mt-3 flex h-28 items-end gap-1.5" role="img" aria-label={USAGE.fortnightChart(days.map((d) => usd(d.cost)))}>
        {days.map((d, i) => (
          <div key={d.start_ms} title={`${new Date(d.start_ms).toLocaleDateString(undefined, { month: "short", day: "numeric" })}: ${usd(d.cost)}`}
            style={{ height: `${top > 0 ? Math.max((d.cost / top) * 100, d.cost > 0 ? 3 : 0) : 0}%` }}
            className={`min-w-0 flex-1 rounded-t-sm bg-brand ${i === days.length - 1 ? "" : "opacity-60"}`} />
        ))}
      </div>
      <div className="mt-1 flex gap-1.5 text-meta text-fg-dimmer" aria-hidden>
        {days.map((d, i) => <span key={d.start_ms} className="min-w-0 flex-1 text-center tnum">{i % 2 ? "" : new Date(d.start_ms).getDate()}</span>)}
      </div>
    </section>
  );
}

function ByModel({ ledger }: { ledger: Ledger }) {
  const total = ledger.by_model.reduce((sum, m) => sum + m.cost, 0) || 1;
  return (
    <section className="card card-pad" aria-label={USAGE.byModel}>
      <h3 className="m-0 text-ui font-semibold text-fg">{USAGE.byModel}</h3>
      {ledger.by_model.length === 0 ? <p className="m-0 mt-3 text-body text-fg-dimmer">{USAGE.noModels}</p> : (
        <ul className="m-0 mt-3 grid list-none gap-3 p-0">
          {ledger.by_model.map((m) => (
            <li key={m.model} className="grid grid-cols-[minmax(0,11rem)_minmax(0,1fr)_4.5rem] items-center gap-3 text-body max-sm:grid-cols-[7rem_minmax(0,1fr)_3.5rem]">
              <span className="min-w-0 font-mono text-meta [overflow-wrap:anywhere]"><Shown text={m.model} /></span>
              <span className="flex h-3 overflow-hidden rounded-sm bg-surface-3"><b className="block h-full bg-brand" style={{ width: `${(m.cost / total) * 100}%` }} /></span>
              <span className="text-right tnum text-fg-dim">{spent(m.cost, m.price)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Who spent it: one bar of the week's spend split by agent, then each with its spend (local or not priced by its state) and how much of its prompt came from cache,
 *  said as cached: a bare percentage beside a share of spend read as the share, and the column added to 185%. */
function ByAgent({ agents }: { agents: LedgerAgent[] }) {
  const total = agents.reduce((sum, a) => sum + a.cost, 0);
  return (
    <section className="card card-pad" aria-label={USAGE.byAgent}>
      <h3 className="m-0 text-ui font-semibold text-fg">{USAGE.byAgent}</h3>
      {agents.length === 0 ? <p className="m-0 mt-3 text-body text-fg-dimmer">{USAGE.noAgents}</p> : (
        <ul className="m-0 mt-3 grid list-none gap-3 p-0">
          {agents.map((a) => (
            <li key={a.agent} className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)_4.5rem_5.5rem] items-center gap-3 text-body max-sm:grid-cols-[6rem_minmax(0,1fr)_3.5rem_4.5rem]">
              <span className="min-w-0 text-ui text-fg [overflow-wrap:anywhere]"><Shown text={a.label} />
                {typeof a.thought === "number" ? <span className="block text-meta text-fg-dimmer" title="of its output was hidden thinking">{USAGE.thought(a.thought)}</span> : null}</span>
              <span className="flex h-3 overflow-hidden rounded-sm bg-surface-3"><b className="block h-full bg-brand" style={{ width: `${total > 0 ? (a.cost / total) * 100 : 0}%` }} /></span>
              <span className="text-right tnum text-fg-dim">{spent(a.cost, a.price)}</span>
              <span className="text-right tnum text-fg-dimmer" title="of its prompt came from cache">{a.cache_efficiency === null ? "—" : USAGE.cached(Math.round(a.cache_efficiency * 100))}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ByPlugin({ plugins }: { plugins: LedgerPlugin[] }) {
  return (
    <section className="section" aria-label={USAGE.byPlugin}>
      <h2 className="mb-3 mt-0 text-title font-semibold text-fg">{USAGE.byPlugin}</h2>
      {plugins.length === 0 ? <p className="m-0 text-body text-fg-dimmer">{USAGE.noPlugins}</p> : (
        <div className="card overflow-x-auto">
          <table className="w-full border-collapse text-body">
            <thead><tr className="text-left text-meta text-fg-dimmer"><th className="px-4 py-2 font-medium">Connector</th><th className="px-4 py-2 text-right font-medium">Calls</th><th className="px-4 py-2 text-right font-medium">Failed or refused</th><th className="px-4 py-2 text-right font-medium">Tokens back to the model</th></tr></thead>
            <tbody>
              {plugins.map((p) => (
                <tr key={p.plugin} className="border-t border-line">
                  <td className="px-4 py-2 font-medium text-fg"><Shown text={p.plugin} /></td>
                  <td className="px-4 py-2 text-right tnum">{p.calls}</td>
                  <td className="px-4 py-2 text-right tnum">{p.failed + p.refused}</td>
                  <td className="px-4 py-2 text-right tnum">{p.tokens_back > 0 ? `about ${p.tokens_back.toLocaleString("en-US")}` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="m-0 mt-2 text-body italic text-fg-dimmer">{USAGE.pluginNote}</p>
    </section>
  );
}

function PerTask({ tasks }: { tasks: LedgerTask[] }) {
  return (
    <section className="section" aria-label={USAGE.perTask}>
      <h2 className="mb-3 mt-0 text-title font-semibold text-fg">{USAGE.perTask}</h2>
      {tasks.length === 0 ? <p className="m-0 text-body text-fg-dimmer">{USAGE.noTasks}</p> : (
        <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
          {tasks.map((t) => (
            <li key={t.name} className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
              <span className="min-w-0 flex-1 text-ui font-medium text-fg [overflow-wrap:anywhere]"><Shown text={t.name} /></span>
              <span className="shrink-0 font-mono text-body tnum text-fg-dim">{cost(t.cost_usd, t.price) ?? "—"}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export default function Usage() {
  const rev = useRevision("ledger");
  const day = useResource<Ledger>(() => api<Ledger>(`/ledger?days=${sinceMidnight(Date.now())}`), [rev]);
  const week = useResource<Ledger>(() => api<Ledger>(`/ledger?days=${USAGE.week}`), [rev]);
  const days = useResource<Days>(() => api<Days>(`/ledger/days?bounds=${boundsOf(Date.now()).join(",")}`), [rev]);
  const settings = useResource<Levers>(() => api<Levers>("/settings"), []);
  const cap = answered(settings)?.settings.find((s) => s.key === CAP_KEY)?.value;
  const w = answered(week);
  const priced = (w?.by_task ?? []).filter((t) => t.price === "priced" && t.cost_usd !== null).map((t) => t.cost_usd as number).sort((a, b) => a - b);
  const median = priced.length ? (priced[Math.floor((priced.length - 1) / 2)]! + priced[Math.ceil((priced.length - 1) / 2)]!) / 2 : null;
  return (
    <div className="flex flex-col gap-4">
      {day.data === null && day.error === null ? <Skeleton lines={2} shape="card" /> : (
        <div className="grid grid-cols-4 gap-4 max-nav:grid-cols-2">
          {answered(day) ? <Stat value={usd(answered(day)!.cost)} label={typeof cap === "number" ? USAGE.today(usd(cap)) : USAGE.todayOnly} /> : null}
          {w ? <Stat value={usd(w.cost)} label={USAGE.last7} /> : null}
          {w?.cache_efficiency != null ? <Stat value={`${Math.round(w.cache_efficiency * 100)}%`} label={USAGE.cache} /> : null}
          {median !== null ? <Stat value={usd(median)} label={USAGE.median} /> : null}
        </div>
      )}
      {day.error ? <Failed error={day.error} retry={day.reload} read={USAGE.reads.today} /> : null}
      {week.error ? <Failed error={week.error} retry={week.reload} read={USAGE.reads.week} /> : null}
      {typeof cap === "number" ? <Cap value={cap} saved={settings.reload} /> : null}
      {settings.error ? <Failed error={settings.error} retry={settings.reload} read={USAGE.reads.cap} /> : null}
      <div className="grid grid-cols-2 gap-4 max-nav:grid-cols-1">
        {answered(days) ? <Fortnight days={answered(days)!.days} /> : null}
        {w ? <ByModel ledger={w} /> : null}
      </div>
      {w?.by_agent ? <ByAgent agents={w.by_agent} /> : null}
      {days.error ? <Failed error={days.error} retry={days.reload} read={USAGE.reads.days} /> : null}
      {w ? <PerTask tasks={w.by_task ?? []} /> : null}
      {w?.by_plugin ? <ByPlugin plugins={w.by_plugin} /> : null}
      {w ? (
        <p className="m-0 text-body italic text-fg-dimmer">
          {USAGE.note}{w.pricebook_stale ? ` ${USAGE.stale(w.pricebook_age_days)}` : ""}
        </p>
      ) : null}
    </div>
  );
}

