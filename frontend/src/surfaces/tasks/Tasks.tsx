/* Tasks: standing and scheduled work. The owner's own tasks as rows (a switch, the name, when it runs and where it delivers, how the last
 * firing ended, a bar of the last twelve, Run now), the product's own jobs folded under one heading, and a sheet to say a new task in a
 * sentence. Every figure is `GET /schedule`'s: a dead scheduler says so above the rows instead of printing times nobody will keep, and a
 * failed last run says why on its row. A row opens the task's page; nothing here can approve a held action, it waits for the owner. */
import { useState } from "react";
import { Link, Route, Routes } from "react-router-dom";

import { since } from "../../kernel/lib/format";
import { MORNING } from "../../kernel/lib/morning";
import { OUTCOME_TEXT } from "../../kernel/lib/runOutcome";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Page } from "../../kernel/ui/kit";
import { Toggle } from "../../kernel/ui/Field";
import { Shown } from "../../kernel/ui/Shown";
import { Empty, Loaded } from "../../kernel/ui/State";
import { Toast } from "../../kernel/ui/Toast";
import { NewTask } from "./NewTask";
import { NoModel } from "./NoModel";
import { DecidedFold, Parked, useNight } from "./Parked";
import { RunNow } from "./RunNow";
import TaskPage from "./TaskPage";
import TaskRun from "./TaskRun";
import { useTasks } from "./useTasks";
import type { Tasks as TasksState } from "./useTasks";
import { barOf, budgetWords, deliverWords, fixOf, humanName, lastOutcome, lastParts, whenInZone, whenWords, TASKS, type Bar, type Job } from "./words";

export default function Tasks() {
  const tasks = useTasks();
  return (
    <>
      <Routes>
        <Route index element={<TaskList tasks={tasks} />} />
        <Route path=":name" element={<TaskPage tasks={tasks} />} />
        <Route path=":name/runs/:trace" element={<TaskRun tasks={tasks} />} />
        <Route path="*" element={<Empty title={TASKS.noPage} hint={TASKS.noPageHint} />} />
      </Routes>
      {tasks.toast ? <Toast message={tasks.toast} onGone={tasks.clearToast} /> : null}
    </>
  );
}

const BAR: Record<Bar, string> = { ok: "bg-fg-dim", failed: "bg-stop", unfinished: "bg-signal-solid", parked: "bg-signal-solid", skipped: "bg-line-hi" };

/** The last twelve firings, oldest first, one thin bar each: neutral for a run that finished, red for one that failed, amber for one
 *  waiting on the owner, faint for one the clock did not make. `recent` is newest first. */
export function HistoryBar({ recent, newest }: { recent: string[]; newest?: Bar }) {
  /* The strip carries statuses alone; the newest firing's bar is its row's outcome (a refusal is red however its status reads), so the bar and the word beside it agree. */
  const kinds = [...recent].reverse().map(barOf).map((kind, i, all) => (newest && i === all.length - 1 ? newest : kind));
  return (
    <span aria-label={TASKS.barLabel(kinds)} role="img" className="inline-flex h-4 items-end gap-0.5">
      {kinds.map((kind, i) => <i key={i} className={`block h-full w-1 rounded-sm ${BAR[kind]}`} />)}
    </span>
  );
}

function Row({ job, tasks, waiting }: { job: Job; tasks: TasksState; waiting: number }) {
  const [on, setOn] = useState<boolean | null>(null);
  const shown = on ?? job.enabled;
  const fix = fixOf(job);
  /* THE WORD IN ITS COLOUR, so a refused or failed run reads red where the strip is not drawn (a phone). */
  const last = lastParts(job);
  return (
    <li data-testid="task" data-task={job.name} className="flex flex-wrap items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
      <Toggle label={`${humanName(job.name)} on`} labelHidden checked={shown} disabled={!shown && !!job.no_model} disabledReason={job.no_model} reasonShown={false}
        onChange={(next) => { setOn(next); void tasks.enable(job.name, next, job.budget_usd).then((took) => { if (!took) setOn(null); }); }} />
      <Link to={`/tasks/${encodeURIComponent(job.name)}`} className="min-w-0 flex-1 text-inherit no-underline">
        <span className="flex flex-wrap items-center gap-2 text-ui font-semibold text-fg">
          <Shown text={humanName(job.name)} />
          {job.space ? <Link to={`/spaces/${encodeURIComponent(job.space)}`} onClick={(e) => e.stopPropagation()}
            className="rounded-pill bg-surface-3 px-2 py-0.5 text-meta font-medium text-fg-dim no-underline"><Shown text={job.space} /></Link> : null}
        </span>
        <span className="mt-0.5 flex items-start gap-1.5 text-body text-fg-dim [overflow-wrap:anywhere]">
          <Icon name="clock" size={14} />
          <span><Shown text={`${whenWords(job)} · ${deliverWords(job)} · `} />{!shown && job.budget_usd !== undefined ? <Shown text={`${TASKS.whenOn(budgetWords(job.budget_usd, job.allow_cloud))} · `} /> : null}<span className="text-fg-dimmer"><Shown text={last.when} /><span data-testid="task-outcome" className={OUTCOME_TEXT[last.tone]}><Shown text={last.said} /></span>{waiting ? ` · ${MORNING.parkedCount(waiting)}` : ""}</span></span>
        </span>
      </Link>
      <span className="max-sm:hidden">{job.recent?.length ? <HistoryBar recent={job.recent} newest={job.recent[0] === job.last_status ? lastOutcome(job).bar : undefined} /> : null}</span>
      {fix ? <Button size="xs" to={fix.to} label={`${fix.label} ${humanName(job.name)}`}>{fix.label}</Button> : null}
      {/* A task that is off does not run, so there is nothing to press: the button is not drawn (a greyed one asks what it is for). */}
      {shown ? <RunNow busy={tasks.busy(job.name)} onPress={() => tasks.run(job)} /> : null}
      {job.no_model ? <NoModel why={job.no_model} className="basis-full sm:pl-14" /> : null}
    </li>
  );
}

/** The tasks that are switched off, folded under one heading (collapsed): they do not run, so they do not take the page. A switch on a row turns it on and it joins the list above. */
function OffTasks({ jobs, tasks, waitingFor }: { jobs: Job[]; tasks: TasksState; waitingFor: (name: string) => number }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="mt-5" aria-label={TASKS.offGroup(jobs.length)}>
      <h2 className="m-0 mb-3 text-title font-semibold text-fg">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
          className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-inherit sm:min-h-0">
          <Icon name={open ? "chevron-down" : "chevron-right"} size={14} />{TASKS.offGroup(jobs.length)}
        </button>
      </h2>
      {open ? (
        <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
          {jobs.map((job) => <Row key={job.name} job={job} tasks={tasks} waiting={waitingFor(job.name)} />)}
        </ul>
      ) : null}
    </section>
  );
}

function SystemJobs({ jobs }: { jobs: Job[] }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="mt-7" aria-label={TASKS.systemJobs}>
      <h2 className="m-0 mb-3 text-title font-semibold text-fg">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
          className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-inherit sm:min-h-0">
          <Icon name={open ? "chevron-down" : "chevron-right"} size={14} />{TASKS.systemJobs} · {jobs.length}
        </button>
      </h2>
      {open ? (
        <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
          {jobs.map((job) => (
            <li key={job.name} className="flex items-center gap-3 border-t border-line px-4 py-3 first:border-t-0">
              <div className="min-w-0 flex-1">
                <Link to={`/tasks/${encodeURIComponent(job.name)}`} className="text-ui text-fg no-underline"><Shown text={humanName(job.name)} /></Link>
                {job.how ? <p className="m-0 text-body text-fg-dim"><Shown text={job.how} /></p> : null}
              </div>
              <span className="shrink-0 text-body text-fg-dimmer"><Shown text={job.trigger === "tap" ? whenWords(job) : job.enabled ? whenInZone(job) : TASKS.off} /></span>
            </li>
          ))}
        </ul>
      ) : <p className="m-0 text-body italic text-fg-dimmer">{TASKS.systemNote}</p>}
    </section>
  );
}

function TaskList({ tasks }: { tasks: TasksState }) {
  const { schedule } = tasks;
  /* How many cards each task has waiting, from the sentinel's list: the words on its row say so, and the section above holds the cards. */
  const state = useNight();
  const { night } = state;
  const waitingFor = (name: string) => (night?.readable ? night.cards.filter((c) => c.task === name).length : 0);
  const [adding, setAdding] = useState(false);
  const jobs = schedule.data?.jobs ?? [];
  const mine = jobs.filter((j) => j.authored && j.enabled);
  const off = jobs.filter((j) => j.authored && !j.enabled);
  const system = jobs.filter((j) => !j.authored);
  const dead = schedule.data?.scheduler?.alive === false;
  const clock = schedule.data?.scheduler;
  const stalled = !dead && (clock?.failed_ticks ?? 0) > 0 && clock?.tick_error ? clock : null;
  return (
    <Page title={TASKS.title} subtitle={TASKS.sub}
      actions={<Button primary onClick={() => setAdding(true)}><span className="inline-flex items-center gap-1.5"><Icon name="plus" size={14} />{TASKS.newTask}</span></Button>}>
      {dead ? <p role="alert" className="m-0 mb-4 text-body text-stop">{TASKS.dead}</p> : null}
      {stalled ? <p role="alert" className="m-0 mb-4 text-body text-stop">{TASKS.stalled(stalled.tick_error ?? "", stalled.last_ok_ms ? since(Date.now() - stalled.last_ok_ms) : null)}</p> : null}
      {schedule.data?.error ? <p role="alert" className="m-0 mb-4 text-body text-stop">{TASKS.fileFailed(schedule.data.error)}</p> : null}
      {tasks.failed ? <p role="alert" className="m-0 mb-4 text-body text-stop">{tasks.failed}</p> : null}
      <Parked now={Date.now()} state={state} />
      <Loaded resource={schedule} skeleton={4} skeletonShape="row">
        {() => (
          <>
            <section aria-label={TASKS.yours}>
              <h2 className="m-0 mb-3 text-title font-semibold text-fg">{TASKS.yours}</h2>
              {mine.length ? (
                <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
                  {mine.map((job) => <Row key={job.name} job={job} tasks={tasks} waiting={waitingFor(job.name)} />)}
                </ul>
              ) : <p className="m-0 card px-4 py-6 text-center text-body text-fg-dim">{off.length ? TASKS.noneOn : TASKS.none}</p>}
            </section>
            {off.length ? <OffTasks jobs={off} tasks={tasks} waitingFor={waitingFor} /> : null}
            <DecidedFold now={Date.now()} state={state} />
            {system.length ? <SystemJobs jobs={system} /> : null}
          </>
        )}
      </Loaded>
      {adding ? <NewTask close={() => setAdding(false)} tasks={tasks} /> : null}
    </Page>
  );
}
