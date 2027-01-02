/* One task: what the owner said, how it runs, and how its last firings went. The head has Run now and the switch; below it the owner's
 * own words, the rows that say when it runs (changed in place: `ScheduleEditor.tsx`) and its next run, where its output goes, and the history, each run with how it ended and what it cost,
 * opening the run itself. A task the owner wrote can be deleted; a job the product ships can only be switched and run, and the page says
 * it is reviewed in a diff. A row says only what a read does: "Cloud models" and "Before each run" are the task's own flags, and a row
 * whose fact nothing here reads (a list of steps) is not drawn. The budget per run is the amount the owner agrees to with the switch: it
 * is a field beside the switch, so the tap that turns a task on is a tap on an amount the owner can see and change. */
import { lazy, Suspense, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { MORNING, nightOf, parkedOfRun } from "../../kernel/lib/morning";
import { OUTCOME_TEXT, runOutcome, type OutcomeTone } from "../../kernel/lib/runOutcome";
import { useParked } from "../../kernel/lib/useParked";
import { AUTO_MODEL, groupOf, useModelChoices } from "../../kernel/lib/modelchoice";
import { ModelMenu, shortModel } from "../../kernel/ui/ModelMenu";
import { Toggle } from "../../kernel/ui/Field";
import { Button, Page } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Empty, Loaded } from "../../kernel/ui/State";
import { NoModel } from "./NoModel";
import { RunNow } from "./RunNow";
import { ScheduleRows } from "./ScheduleEditor";
import { TASK, budgetOf, dayOf, deliverWords, humanName, outcomeWhy, runCost, whenWords, type Bar, type Job, type Occurrence } from "./words";
import type { Tasks } from "./useTasks";

/* Radix rides the sheet's chunk (the lazy rule `ui/Sheet.tsx` states). */
const DeleteTaskSheet = lazy(() => import("./DeleteTaskSheet"));

const DOT: Record<Bar, string> = { ok: "bg-fg-dim", failed: "bg-stop", unfinished: "bg-signal-solid", parked: "bg-signal-solid", skipped: "bg-line-hi" };
const HISTORY_ROWS = 10;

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
  const hint = value === AUTO_MODEL ? TASK.modelHint : !row ? TASK.modelHint : groupOf(row) === "Local" ? TASK.modelLocal : TASK.modelCloud;
  return (
    <Row label={TASK.model} hint={hint}>
      <ModelMenu value={value} onChange={(id) => { if (id !== value) void tasks.setModel(job.name, id === AUTO_MODEL ? "" : id); }} models={listed} chain={choices.chain.data}
        label={value === AUTO_MODEL ? "Auto" : shortModel(value)} title={TASK.modelTitle} />
    </Row>
  );
}

/** The amount as a field holds it: "0.50", "2.00", and more places only where the figure needs them. */
const budgetField = (usd: number): string => (Math.abs(usd * 100 - Math.round(usd * 100)) < 1e-9 ? usd.toFixed(2) : String(usd));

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
  const field = draft ?? (job.budget_usd === undefined ? "" : budgetField(job.budget_usd));
  const typed = budgeted ? budgetOf(field) : null;
  const changed = typed !== null && typed !== job.budget_usd;
  const runs = (tasks.schedule.data?.history ?? []).filter((r) => r.job === job.name).slice(0, HISTORY_ROWS);
  /* A run that finished with steps parked says so, from the sentinel's own list: the dot is amber while one still waits for the owner. */
  const night = nightOf(useParked().parked.data);
  const partsOf = (run: Occurrence) => parkedOfRun(night, run.trace_id);
  /* A reminder shows its words and runs nothing (`core/jobs/scheduler/reminder.py`), so no row about a model, its spend or its approvals is drawn. */
  const reminds = job.kind === "reminder";
  const said = job.said || (job.kind === "script" ? "" : job.instructions) || "";
  /* The zone a task on `owner` follows, named on its schedule row (Settings › You). */
  const levers = useResource<{ settings?: { key: string; value?: unknown }[] }>(() => api("/settings"), []);
  const ownerZone = String(levers.data?.settings?.find((s) => s.key === "assistant.tz")?.value ?? "");
  return (
    <Page title={humanName(job.name)} subtitle={`${whenWords(job)}${job.space ? ` · ${job.space}` : ""}`}
      actions={<span className="flex items-center gap-3">
        <RunNow busy={tasks.busy(job.name)} onPress={() => tasks.run(job)} off={!shown} big />
        <Toggle label={shown ? TASK.on : TASK.off} checked={shown} disabled={!shown && (!!job.no_model || (budgeted && typed === null))} disabledReason={job.no_model || TASK.budgetBad} reasonShown={!job.no_model}
          onChange={(next) => { setOn(next); void tasks.enable(job.name, next, budgeted && typed !== null ? typed : undefined).then((took) => { if (!took) setOn(null); }); }} />
      </span>}>
      <div className="mx-auto flex max-w-3xl flex-col gap-6">
        {tasks.failed ? <p role="alert" className="m-0 text-body text-stop">{tasks.failed}</p> : null}
        {job.no_model ? <NoModel why={job.no_model} /> : null}
        {job.authored && said ? (
          /* "You said" only over the owner's own sentence (`said`, the New task form's): a task made in chat holds the model's instructions, which are what it will do. */
          <section className="card card-pad" aria-label={job.said ? TASK.youSaid : TASK.willDo}>
            <p className="m-0 text-body font-semibold text-fg-dim">{job.said ? TASK.youSaid : TASK.willDo}</p>
            <p className="m-0 mt-1 text-head text-fg [overflow-wrap:anywhere]">“<Shown text={said} />”</p>
            {job.made_in ? <p className="m-0 mt-1.5 text-meta text-fg-dimmer"><Shown text={job.made_in} /></p> : null}
          </section>
        ) : !job.authored ? <p className="m-0 text-body text-fg-dim">{job.how ? <Shown text={job.how} /> : null} {TASK.system}</p> : null}
        <section aria-label={TASK.howItRuns}>
          <h2 className="m-0 mb-3 text-title font-semibold text-fg">{TASK.howItRuns}</h2>
          <div className="overflow-hidden rounded-card bg-surface shadow-rest">
            {job.trigger === "tap" ? <Row label={TASK.schedule}><Shown text={whenWords(job)} /></Row> : <ScheduleRows job={job} ownerZone={ownerZone} reread={tasks.schedule.reload} Row={Row} />}
            {job.authored ? <Row label={TASK.delivers}><Shown text={deliverWords(job)} /></Row> : null}
            {job.kind === "script" ? <Row label={TASK.script}><pre className="m-0 whitespace-pre-wrap text-left font-mono text-meta [overflow-wrap:anywhere]"><Shown text={job.instructions || "—"} /></pre></Row>
              : job.authored ? <Row label={reminds ? TASK.shows : TASK.instructions}><Shown text={job.instructions || "—"} /></Row> : null}
            {job.authored && job.kind !== "script" && !reminds ? <ModelRow job={job} tasks={tasks} /> : null}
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
            {reminds ? null : <Row label={TASK.cloud}>{job.allow_cloud ? TASK.cloudOn : TASK.cloudOff}</Row>}
            {job.authored && !reminds ? <Row label={TASK.asks}>{job.manual_approve ? TASK.asksOn : TASK.asksOff}</Row> : null}
          </div>
          {job.authored && !reminds ? (
            <ul aria-label={TASK.rules} className="m-0 mt-2.5 grid list-none gap-0.5 p-0 pl-4 text-meta text-fg-dimmer">
              {TASK.rule.map((line) => <li key={line} className="list-disc">{line}</li>)}
            </ul>
          ) : null}
        </section>
        {/* THE PROTOTYPE DRAWS HISTORY ONLY WHERE THERE ARE RUNS; a task that has not run says so in one quiet line and draws no heading over nothing. */}
        <section aria-label={runs.length ? TASK.history : undefined}>
          {runs.length ? <h2 className="m-0 mb-3 text-title font-semibold text-fg">{TASK.history}</h2> : null}
          {runs.length ? (
            <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
              {runs.map((run) => {
                const ended = outcome(run, MORNING.runLine(partsOf(run).open, partsOf(run).dealt));
                const line = (
                  <>
                    <span aria-hidden className={`size-2 shrink-0 rounded-full ${DOT[partsOf(run).open ? "parked" : ended.bar]}`} />
                    <div className="min-w-0 flex-1">
                      <div className="text-ui text-fg">{dayOf(run.started_ts ?? run.scheduled_for)}</div>
                      <div className={`text-body text-fg-dim [overflow-wrap:anywhere] ${OUTCOME_TEXT[ended.tone]}`}><Shown text={ended.line} /></div>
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
        {job.authored ? (
          <p className="m-0">
            {/* ASKED FIRST, as a chat's delete is; then the task goes, the list opens and says so. Its runs stay in History. */}
            <Button tone="stop" onClick={() => setAsking(true)}>{TASK.deleteTask}</Button>
            {asking ? (
              <Suspense fallback={null}>
                <DeleteTaskSheet title={humanName(job.name)} onClose={() => setAsking(false)}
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
