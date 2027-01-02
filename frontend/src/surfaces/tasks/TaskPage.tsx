/* One task, as a page you can read in one look: its name and the one sentence of what it does, Run now and the switch beside the name, four cells for what it touches, when it
 * runs (changed in place: `ScheduleEditor.tsx`), for a task the owner wrote its settings, the last runs each with how it ended and what it cost, and "How it works" shut under
 * them, which holds the whole account word for word. A task the owner wrote can be deleted; a job the product ships can only be switched and run. The budget per run is the amount the
 * owner agrees to with the switch: it is a field beside the switch, so the tap that turns a task on is a tap on an amount the owner can see and change. */
import { lazy, Suspense, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { MORNING, nightOf, parkedOfRun } from "../../kernel/lib/morning";
import { OUTCOME_TEXT, runOutcome, type OutcomeTone } from "../../kernel/lib/runOutcome";
import { useParked } from "../../kernel/lib/useParked";
import { AUTO_MODEL, groupOf, useModelChoices } from "../../kernel/lib/modelchoice";
import { ModelMenu, shortModel } from "../../kernel/ui/ModelMenu";
import { Toggle } from "../../kernel/ui/Field";
import { Button, GroupHeader, Page } from "../../kernel/ui/kit";
import { Tile } from "../../kernel/ui/SettingRow";
import { Shown } from "../../kernel/ui/Shown";
import { Empty, Loaded } from "../../kernel/ui/State";
import { Touches, type Touch } from "../../kernel/ui/Touches";
import { NoModel } from "./NoModel";
import { OFF_WORDS, RunNow, RunProgress, type Phase } from "./RunNow";
import { ScheduleRows } from "./ScheduleEditor";
import { TASK, budgetOf, dayOf, deliverWords, outcomeWhy, runCost, whenWords, type Bar, type Job, type Occurrence } from "./words";
import { useOwnerZone, type Tasks } from "./useTasks";

/* Radix rides the sheet's chunk (the lazy rule `ui/Sheet.tsx` states). */
const DeleteTaskSheet = lazy(() => import("./DeleteTaskSheet"));

const DOT: Record<Bar, string> = { ok: "bg-fg-dim", failed: "bg-stop", unfinished: "bg-signal-solid", parked: "bg-signal-solid", skipped: "bg-line-hi" };
const RECENT_RUNS = 5;

/** What a run came to, in a line: its word (`runOutcome`, the word the Tasks list and Today say) and why, or the first line of what it said. */
function outcome(run: Occurrence, parkedLine?: string | null): { line: string; tone: OutcomeTone; bar: Bar } {
  const ended = runOutcome({ status: run.status, code: run.code, tool_calls: run.tool_calls });
  /* A RUN THAT PARKED A STEP IS SAID BY THE RECORD'S LINE ALONE ("Finished · 1 step parked for you"): its `reason` is the run's own sentence of the same fact
     (`core/reads/parked.says`), and beside the line it only says the count twice. */
  if (ended.bar === "ok" && parkedLine) return { line: parkedLine, tone: ended.tone, bar: ended.bar };
  const said = outcomeWhy(ended, run.status, run.reason, run.code, run.plugin) ?? (ended.bar === "ok" ? (run.reason || "").split("\n").find((l) => l.trim())?.trim().slice(0, 120) : null);
  return { line: said ? `${ended.word}: ${said}` : ended.word, tone: ended.tone, bar: ended.bar };
}

function Row({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
      <div className="min-w-0 flex-1"><div className="text-ui text-fg">{label}</div>{hint ? <div className="text-body text-fg-dim">{hint}</div> : null}</div>
      <span className="max-w-[55%] shrink-0 text-right text-body text-fg-dim [overflow-wrap:anywhere]">{children}</span>
    </div>
  );
}

/** The model a task runs on: the same menu the composer uses, Auto being the owner's chain. The pick is written at once (`PUT /schedule/tasks/{name}/model`) and the page reads it back; a
 *  cloud model also lets the task use models that bill you, which the Cloud models row below shows. */
function ModelRow({ job, tasks }: { job: Job; tasks: Tasks }) {
  const choices = useModelChoices();
  const listed = choices.models.data?.data ?? [];
  const value = job.model || AUTO_MODEL;
  const row = listed.find((m) => m.id === value);
  const hint = value === AUTO_MODEL ? TASK.modelHint : !row ? TASK.modelHint : groupOf(row) === "Local" ? TASK.modelLocal : TASK.modelMore;
  return (
    <Row label={TASK.model} hint={hint}>
      <ModelMenu value={value} onChange={(id) => { if (id !== value) void tasks.setModel(job.name, id === AUTO_MODEL ? "" : id); }} models={listed} chain={choices.chain.data}
        label={value === AUTO_MODEL ? "Auto" : shortModel(value)} title={TASK.modelTitle} />
    </Row>
  );
}

/** The amount as a field holds it: "0.50", "2.00", and more places only where the figure needs them. */
const budgetField = (usd: number): string => (Math.abs(usd * 100 - Math.round(usd * 100)) < 1e-9 ? usd.toFixed(2) : String(usd));

/** The four cells under the head, from the job's own facts: what it reads and writes as the card or the kind says, what leaves the machine (purple), and where its model runs. */
function touchesOf(job: Job): Touch[] {
  const { reads, writes, sends } = job.touches;
  const model: Touch = !job.asks_model ? { label: TASK.model, value: TASK.modelNone }
    : job.model_use === "unset" ? { label: TASK.model, value: TASK.modelUnset }
    : job.model_use === "cloud" ? { label: TASK.model, value: TASK.modelCloud, tone: "sent" } : { label: TASK.model, value: TASK.modelHere, tone: "here" };
  return [
    { label: TASK.reads, value: reads || TASK.nothing }, { label: TASK.writes, value: writes || TASK.nothing },
    sends.length ? { label: TASK.sends, value: sends.join(", "), tone: "sent" }
      : job.authored && job.asks_model ? { label: TASK.sends, value: TASK.sendsAsk } : { label: TASK.sends, value: TASK.nothing },
    model,
  ];
}

/** What a task the owner wrote will do, word for word: what they said (when they said it), then its instructions with their own line breaks (a script is monospace). */
function Said({ job, label }: { job: Job; label: string }) {
  return (
    <>
      {job.said ? (
        <div>
          <p className="m-0 font-semibold">{TASK.youSaid}</p>
          <p className="m-0 mt-1 text-head text-fg [overflow-wrap:anywhere]">“<Shown text={job.said} />”</p>
          {job.made_in ? <p className="m-0 mt-1.5 text-meta text-fg-dimmer"><Shown text={job.made_in} /></p> : null}
        </div>
      ) : null}
      <div>
        <p className="m-0 font-semibold">{label}</p>
        {job.kind === "script" ? <pre className="m-0 mt-1 whitespace-pre-wrap font-mono text-meta [overflow-wrap:anywhere]"><Shown text={job.instructions || "—"} lines /></pre>
          : <p className="m-0 mt-1 whitespace-pre-wrap text-fg [overflow-wrap:anywhere]"><Shown text={job.instructions || "—"} lines /></p>}
      </div>
    </>
  );
}

function Detail({ job, tasks }: { job: Job; tasks: Tasks }) {
  const navigate = useNavigate();
  const [on, setOn] = useState<boolean | null>(null);
  const shown = on ?? job.enabled;
  /* The amount on the page: the owner's draft while they are typing, else the route's. A task with no amount from the route (a job the product ships) draws no row. */
  const budgeted = job.authored && job.budget_usd !== undefined;
  const [draft, setDraft] = useState<string | null>(null);
  /* THE AMOUNT READS AS THE PROTOTYPE'S ROW and is changed one tap in (a task's own lower budget is the owner's to set). */
  const [editing, setEditing] = useState(false);
  const [asking, setAsking] = useState(false);
  const [how, setHow] = useState(false);
  const tapped = job.trigger === "tap";
  const field = draft ?? (job.budget_usd === undefined ? "" : budgetField(job.budget_usd));
  const typed = budgeted ? budgetOf(field) : null;
  const changed = typed !== null && typed !== job.budget_usd;
  const runs = (tasks.schedule.data?.history ?? []).filter((r) => r.job === job.name).slice(0, RECENT_RUNS);
  /* A run that finished with steps parked says so, from the sentinel's own list: the dot is amber while one still waits for the owner. */
  const night = nightOf(useParked().parked.data);
  const partsOf = (run: Occurrence) => parkedOfRun(night, run.trace_id);
  /* A reminder shows its words and runs nothing (`core/jobs/scheduler/reminder.py`), so no row about a model, its spend or its approvals is drawn. */
  const reminds = job.kind === "reminder";
  /* The zone a task on `owner` follows, named on its schedule row (Settings › You). */
  const ownerZone = useOwnerZone();
  /* A RUN GOING, OR ONE THAT WENT WHILE THE PAGE WAS OPEN: the bar under the head is quiet before any, pulses while one goes, and is full after with what it came to. */
  const running = tasks.busy(job.name);
  /* A RUN IS SEEN ONCE THE ROUTE HAS MADE IT, not while the press is on its way: a press the route refuses made none, so the bar returns to quiet rather than to a full one
     that says "Finished", and a press clears what an earlier run left until its own is made. */
  const starting = tasks.starting(job.name);
  const [saw, setSaw] = useState(false);
  useEffect(() => { if (running && !starting) setSaw(true); }, [running, starting]);
  const phase: Phase = running ? "running" : saw ? "done" : "idle";
  const ended = runs[0] ? outcome(runs[0]) : null;
  const off = !shown && !tapped;
  useEffect(() => { tasks.opened.current = job.name; }, [tasks.opened, job.name]);
  return (
    <Page title={job.title} eyebrow={job.authored ? undefined : TASK.builtIn} lead={<Tile icon={job.icon} big off={off} />} subtitle={job.summary}
      actions={<span className="flex items-center gap-3">
        <RunNow phase={phase} onPress={() => { if (!running) setSaw(false); tasks.run(job); }} off={off} />
        {tapped ? null : (
          <Toggle label={job.title} labelHidden checked={shown} disabled={!shown && (!!job.no_model || (budgeted && typed === null))} disabledReason={job.no_model || TASK.budgetBad} reasonShown={!job.no_model}
            onChange={(next) => { setOn(next); void tasks.enable(job.name, next, budgeted && typed !== null ? typed : undefined).then((took) => { if (!took) setOn(null); }); }} />
        )}
      </span>}>
      <div className="mx-auto flex max-w-3xl flex-col gap-6">
        {tasks.failed ? <p role="alert" className="m-0 text-body text-stop">{tasks.failed}</p> : null}
        {job.no_model ? <NoModel why={job.no_model} /> : null}
        {off ? <p className="m-0 text-meta text-signal">{OFF_WORDS}</p> : null}
        <RunProgress phase={phase} line={ended?.bar === "failed" || ended?.bar === "unfinished" ? ended.line : TASK.finished} bad={ended?.tone === "stop" && phase === "done"} />
        <Touches items={touchesOf(job)} label={TASK.touches} />
        {/* BEFORE THE SWITCH THE WORDS ARE IN THE OPEN: what the owner agrees to by turning a task on is what it says, so it is not behind a fold until it is on. */}
        {job.authored && !shown ? (
          <section aria-label={TASK.willDo}>
            <h2 className="m-0 mb-3 text-title font-semibold text-fg">{TASK.willDo}</h2>
            <div className="card card-pad grid gap-3 text-body text-fg-dim"><Said job={job} label={job.kind === "script" ? TASK.script : reminds ? TASK.shows : TASK.instructions} /></div>
          </section>
        ) : null}
        <section aria-label={TASK.schedule}>
          <h2 className="m-0 mb-3 text-title font-semibold text-fg">{TASK.schedule}</h2>
          <div className="overflow-hidden rounded-card bg-surface shadow-rest">
            {tapped ? <Row label={TASK.runsAt}><Shown text={whenWords(job)} /></Row> : <ScheduleRows job={job} ownerZone={ownerZone} reread={tasks.schedule.reload} Row={Row} />}
          </div>
        </section>
        {job.authored ? (
          <section aria-label={TASK.settings}>
            <h2 className="m-0 mb-3 text-title font-semibold text-fg">{TASK.settings}</h2>
            <div className="overflow-hidden rounded-card bg-surface shadow-rest">
              <Row label={TASK.delivers}><Shown text={deliverWords(job)} /></Row>
              {job.space ? <Row label={TASK.space}><Link to={`/spaces/${encodeURIComponent(job.space)}`} className="text-fg">{job.space}</Link></Row> : null}
              {job.kind === "script" || reminds ? null : <ModelRow job={job} tasks={tasks} />}
              {budgeted ? (
                <Row label={TASK.budget} hint={editing ? (shown ? TASK.budgetOn : TASK.budgetOff) : undefined}>
                  {editing ? (
                    <span className="inline-flex items-center justify-end gap-1.5">
                      <span aria-hidden className="text-fg-dim">$</span>
                      <input aria-label={TASK.budgetLabel} aria-invalid={typed === null || undefined} inputMode="decimal" autoComplete="off" autoFocus
                        className="input h-8 w-20 tnum max-sm:h-11" value={field} onChange={(e) => setDraft(e.target.value)} />
                      {/* On, the new amount is written at once (`setBudget` agrees to it). Off, it is held and goes with the tap that switches the task on. */}
                      {shown
                        ? <Button disabled={!changed} onClick={() => { if (typed !== null) void tasks.setBudget(job.name, typed).then(() => { setDraft(null); setEditing(false); }); }}>{TASK.save}</Button>
                        : <Button disabled={typed === null} onClick={() => setEditing(false)}>{TASK.done}</Button>}
                      <Button ghost onClick={() => { setDraft(null); setEditing(false); }}>{TASK.cancel}</Button>
                    </span>
                  ) : (
                    <span className="inline-flex items-center justify-end gap-2">
                      <span className="tnum">{`$${typed !== null && draft !== null ? field : budgetField(job.budget_usd!)}`}</span>
                      <Button ghost size="xs" label={TASK.changeBudget} onClick={() => setEditing(true)}>{TASK.change}</Button>
                    </span>
                  )}
                </Row>
              ) : null}
              {reminds ? null : <Row label={TASK.asks}>{job.manual_approve ? TASK.asksOn : TASK.asksOff}</Row>}
            </div>
          </section>
        ) : null}
        {/* HISTORY ONLY WHERE THERE ARE RUNS; a task that has not run says so in one quiet line and draws no heading over nothing. */}
        <section aria-label={runs.length ? TASK.runs : undefined}>
          {runs.length ? <h2 className="m-0 mb-3 text-title font-semibold text-fg">{TASK.runs}</h2> : null}
          {runs.length ? (
            <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
              {runs.map((run) => {
                const done = outcome(run, MORNING.runLine(partsOf(run).open, partsOf(run).dealt));
                const line = (
                  <>
                    <span aria-hidden className={`size-2 shrink-0 rounded-full ${DOT[partsOf(run).open ? "parked" : done.bar]}`} />
                    <div className="min-w-0 flex-1">
                      <div className="text-ui text-fg">{dayOf(run.started_ts ?? run.scheduled_for)}</div>
                      <div className={`text-body text-fg-dim [overflow-wrap:anywhere] ${OUTCOME_TEXT[done.tone]}`}><Shown text={done.line} /></div>
                    </div>
                    <span className="shrink-0 text-body tnum text-fg-dim">{runCost(job, run) ?? "—"}</span>
                  </>
                );
                const row = "flex min-h-11 items-center gap-3 px-4 py-3 text-inherit no-underline";
                return (
                  <li key={run.id} data-testid="run" className="border-t border-line first:border-t-0">
                    {run.trace_id ? <Link to={`/tasks/${encodeURIComponent(job.name)}/runs/${encodeURIComponent(run.trace_id)}`} className={`${row} hover:bg-surface-2`}>{line}</Link>
                      : <div className={row}>{line}</div>}
                  </li>
                );
              })}
            </ul>
          ) : <p className="m-0 text-body italic text-fg-dimmer">{TASK.never}</p>}
        </section>
        {/* THE WHOLE ACCOUNT, SHUT: what the owner said and what it does, or the card's text word for word, and the rules every task follows. */}
        <section aria-label={TASK.howWorks}>
          <GroupHeader label={TASK.howWorks} open={how} onToggle={() => setHow(!how)} />
          {how ? (
            <div className="card card-pad grid gap-3 text-body text-fg-dim">
              {job.authored ? (
                <>
                  {shown ? <Said job={job} label={job.kind === "script" ? TASK.script : reminds ? TASK.shows : job.said ? TASK.instructions : TASK.willDo} /> : null}
                  {reminds ? null : (
                    <ul aria-label={TASK.rules} className="m-0 grid list-none gap-0.5 p-0 pl-4 text-meta text-fg-dimmer">
                      {TASK.rule.map((line) => <li key={line} className="list-disc">{line}</li>)}
                    </ul>
                  )}
                </>
              ) : (
                <>
                  <p className="m-0 max-w-[70ch]"><Shown text={job.how ?? ""} /></p>
                  <p className="m-0 font-mono text-meta text-fg-dimmer">{TASK.source(job.name)}</p>
                </>
              )}
            </div>
          ) : null}
        </section>
        {job.authored ? (
          <p className="m-0">
            {/* ASKED FIRST, as a chat's delete is; then the task goes, the list opens and says so. Its runs stay in Activity. */}
            <Button tone="stop" onClick={() => setAsking(true)}>{TASK.deleteTask}</Button>
            {asking ? (
              <Suspense fallback={null}>
                <DeleteTaskSheet title={job.title} onClose={() => setAsking(false)}
                  onDelete={() => tasks.remove(job.name).then((gone) => { if (gone) navigate("/tasks"); else setAsking(false); })} />
              </Suspense>
            ) : null}
          </p>
        ) : null}
      </div>
    </Page>
  );
}

export default function TaskPage({ tasks }: { tasks: Tasks }) {
  const name = decodeURIComponent(useParams().name ?? "");
  return (
    <Loaded resource={tasks.schedule} skeleton={4} skeletonShape="row">
      {(data) => {
        const job = data.jobs.find((j) => j.name === name);
        return job ? <Detail key={job.name} job={job} tasks={tasks} />
          : <Empty title={TASK.gone} hint={TASK.gonePage} action={<Button to="/tasks">{TASK.open}</Button>} />;
      }}
    </Loaded>
  );
}
