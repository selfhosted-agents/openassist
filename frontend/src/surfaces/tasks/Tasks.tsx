/* Tasks: standing and scheduled work, as a calm list. Your own tasks first, then the jobs the product ships in four groups that fold; one row each (`SettingRow`): a name, one
 * line, when it runs, a switch. The line is what the job does until something needs saying: a failure says why, a step waiting on the owner says so. The schedule is a button
 * that opens its form under the row. Every figure is `GET /schedule`'s: a dead scheduler says so above the rows instead of printing times nobody will keep. A row opens the
 * task's page; nothing here can approve a held action, it waits for the owner. */
import { useEffect, useRef, useState } from "react";
import { Link, Route, Routes } from "react-router-dom";

import { since } from "../../kernel/lib/format";
import { useNarrow } from "../../kernel/lib/useNarrow";
import { Icon } from "../../kernel/ui/Icon";
import { Toggle } from "../../kernel/ui/Field";
import { Button, GroupHeader, Page } from "../../kernel/ui/kit";
import { SettingRow } from "../../kernel/ui/SettingRow";
import { Shown } from "../../kernel/ui/Shown";
import { Empty, Loaded } from "../../kernel/ui/State";
import { Toast } from "../../kernel/ui/Toast";
import { NewTask } from "./NewTask";
import { NoModel } from "./NoModel";
import { DecidedFold, Parked, useNight } from "./Parked";
import { SCHEDULE, ScheduleForm } from "./ScheduleEditor";
import TaskPage from "./TaskPage";
import TaskRun from "./TaskRun";
import { useOwnerZone, useTasks } from "./useTasks";
import type { Tasks as TasksState } from "./useTasks";
import { counts, rowState, whenSaid, whenShort, TASKS, type Dot, type Job } from "./words";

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

/** The dot of a row's schedule: grey for fine, a hollow ring for not run yet, red for a failure, amber for a step waiting, a pulse for a run going. Off and no clock keep the room and draw nothing. */
const DOTS: Record<Dot, string> = {
  ok: "bg-fg-dimmer opacity-60", failed: "bg-stop", wait: "bg-signal-solid", never: "border-[1.5px] border-line-ctl", running: "working-pulse bg-brand", off: "invisible", none: "invisible",
};
function StateDot({ dot }: { dot: Dot }) {
  return <span aria-hidden="true" title={TASKS.dot[dot] ? TASKS.dot[dot][0]!.toUpperCase() + TASKS.dot[dot].slice(1) : undefined} className={`inline-block size-2 shrink-0 rounded-full ${DOTS[dot]}`} />;
}

/** The form under a row, for the schedule its button opens: Escape closes it. It reads the owner's zone only once it is open. */
function InlineSchedule({ job, title, close, saved }: { job: Job; title: string; close: () => void; saved: () => void }) {
  const ownerZone = useOwnerZone();
  return (
    <li className="border-t border-line bg-surface-2 px-3.5 py-3.5">
      <div role="group" aria-label={`Schedule for ${title}`} onKeyDown={(e) => { if (e.key === "Escape") close(); }}>
        <ScheduleForm job={job} ownerZone={ownerZone} onCancel={close} onSaved={saved} />
      </div>
    </li>
  );
}

function TaskRow({ job, tasks, waiting }: { job: Job; tasks: TasksState; waiting: number }) {
  const narrow = useNarrow();
  const [on, setOn] = useState<boolean | null>(null);
  const [editing, setEditing] = useState(false);
  const chipRef = useRef<HTMLButtonElement>(null);
  const shown = on ?? job.enabled;
  const tapped = job.trigger === "tap";
  const title = job.title;
  const state = rowState({ ...job, enabled: shown }, tasks.busy(job.name), waiting);
  const short = whenShort(job);
  const close = () => { setEditing(false); chipRef.current?.focus(); };
  /* A PHONE HAS NO ROOM FOR A BUTTON BESIDE THE NAME: the schedule is words in the line, and is changed from the task's page. */
  const line = narrow ? <><StateDot dot={state.dot} /> {short} · <Shown text={state.line} /></> : <Shown text={state.line} />;
  const chip = narrow ? null : tapped ? <span className="shrink-0 text-meta text-fg-dimmer">{short}</span> : (
    <button ref={chipRef} type="button" aria-expanded={editing} aria-label={TASKS.chip(title, TASKS.dot[state.dot], whenSaid(job))} onClick={() => setEditing(!editing)}
      className={`relative z-10 inline-flex h-7 shrink-0 cursor-pointer items-center gap-1.5 rounded-pill border-0 bg-transparent px-2.5 text-meta tabular-nums hover:bg-surface-3 hover:text-fg
        ${shown ? "text-fg-dim" : "text-fg-dimmer"}`}>
      <StateDot dot={state.dot} />{short}
    </button>
  );
  const control = tapped ? (
    <span className="relative z-10"><Button ghost size="xs" label={TASKS.runNow(title)} title="Run now" disabled={tasks.busy(job.name)} onClick={() => tasks.run(job)}><Icon name="play" size={14} /></Button></span>
  ) : (
    <Toggle label={title} labelHidden className="relative z-10" checked={shown} disabled={!shown && !!job.no_model} disabledReason={job.no_model} reasonShown={false}
      onChange={(next) => { setOn(next); void tasks.enable(job.name, next, job.budget_usd).then((took) => { if (!took) setOn(null); }); }} />
  );
  return (
    <>
      <SettingRow icon={job.icon} name={title} to={`/tasks/${encodeURIComponent(job.name)}`} line={line} lineTitle={narrow ? `${short} · ${state.line}` : state.line} tone={state.tone} off={!shown && !tapped}
        chip={chip} control={control} note={job.no_model ? <NoModel why={job.no_model} /> : undefined} attrs={{ "data-testid": "task", "data-task": job.name }} />
      {editing && !narrow ? <InlineSchedule job={job} title={title} close={close} saved={() => { close(); tasks.say(SCHEDULE.saved); tasks.schedule.reload(); }} /> : null}
    </>
  );
}

/** A group of rows that folds: its header says how many are on when it is shut, and how many failed whether or not it is. */
function Group({ label, jobs, open, toggle, tasks, waitingFor }: { label: string; jobs: Job[]; open: boolean; toggle: () => void; tasks: TasksState; waitingFor: (name: string) => number }) {
  const { on, total, failed } = counts(jobs);
  const meta = failed.length ? TASKS.failed(failed.length) : open ? undefined : TASKS.status(on, total);
  return (
    <section aria-label={label} className="mt-5 first:mt-0">
      <GroupHeader label={label} meta={meta} bad={failed.length > 0} open={open} onToggle={toggle} />
      {open ? (
        <ul className="m-0 list-none overflow-hidden rounded-card bg-surface p-0 shadow-rest">
          {jobs.map((job) => <TaskRow key={job.name} job={job} tasks={tasks} waiting={waitingFor(job.name)} />)}
        </ul>
      ) : null}
    </section>
  );
}

function TaskList({ tasks }: { tasks: TasksState }) {
  const { schedule } = tasks;
  /* How many cards each task has waiting, from the sentinel's list: the line of its row says so, and the section above holds the cards. */
  const state = useNight();
  const { night } = state;
  const waitingFor = (name: string) => (night?.readable ? night.cards.filter((c) => c.task === name).length : 0);
  const [adding, setAdding] = useState(false);
  const [shut, setShut] = useState<Record<string, boolean>>({});
  const fold = (key: string) => () => setShut((was) => ({ ...was, [key]: !was[key] }));
  const jobs = schedule.data?.jobs ?? [];
  const mine = jobs.filter((j) => j.authored);
  const counted = counts(jobs);
  /* BACK FROM A TASK'S PAGE lands on its row, once the rows are there, and only where focus was lost with the page (the way back was on it): a list reached from the rail keeps focus
     on the rail. The way back is a link (a push), so the navigation type cannot tell the two apart. */
  useEffect(() => {
    const name = tasks.opened.current;
    if (!name || !schedule.data) return;
    tasks.opened.current = null;
    if (document.activeElement && document.activeElement !== document.body) return;
    Array.from(document.querySelectorAll<HTMLElement>('[data-testid="task"]')).find((row) => row.getAttribute("data-task") === name)?.querySelector("a")?.focus();
  }, [schedule.data, tasks.opened]);
  const dead = schedule.data?.scheduler?.alive === false;
  const clock = schedule.data?.scheduler;
  const stalled = !dead && (clock?.failed_ticks ?? 0) > 0 && clock?.tick_error ? clock : null;
  /* THE HEADER'S ONE LINE: how many are on, and the first that failed one tap away. */
  const first = counted.failed[0];
  const says = schedule.data ? (
    <>{TASKS.status(counted.on, counted.total)}{first ? <> · <Link to={`/tasks/${encodeURIComponent(first.name)}`} className="font-semibold text-stop no-underline hover:underline">{TASKS.failed(counted.failed.length)}</Link></> : null}</>
  ) : undefined;
  return (
    <Page title={TASKS.title} subtitle={says}
      actions={<Button primary onClick={() => setAdding(true)}><span className="inline-flex items-center gap-1.5"><Icon name="plus" size={14} />{TASKS.newTask}</span></Button>}>
      {dead ? <p role="alert" className="m-0 mb-4 text-body text-stop">{TASKS.dead}</p> : null}
      {stalled ? <p role="alert" className="m-0 mb-4 text-body text-stop">{TASKS.stalled(stalled.tick_error ?? "", stalled.last_ok_ms ? since(Date.now() - stalled.last_ok_ms) : null)}</p> : null}
      {schedule.data?.error ? <p role="alert" className="m-0 mb-4 text-body text-stop">{TASKS.fileFailed(schedule.data.error)}</p> : null}
      {tasks.failed ? <p role="alert" className="m-0 mb-4 text-body text-stop">{tasks.failed}</p> : null}
      <Parked now={Date.now()} state={state} />
      <Loaded resource={schedule} skeleton={4} skeletonShape="row">
        {(data) => (
          <>
            {mine.length ? <Group label={TASKS.yours} jobs={mine} open={!shut.mine} toggle={fold("mine")} tasks={tasks} waitingFor={waitingFor} /> : (
              <section aria-label={TASKS.yours}>
                <h2 className="m-0 mb-1.5 px-1 py-1.5 text-lead font-semibold text-fg">{TASKS.yours}</h2>
                <p className="m-0 card px-4 py-6 text-center text-body text-fg-dim">{TASKS.none}</p>
              </section>
            )}
            <DecidedFold now={Date.now()} state={state} />
            <section aria-label={TASKS.builtIn} className="mt-7">
              <p className="m-0 mb-2 ml-1 text-eyebrow font-semibold uppercase text-fg-dimmer">{TASKS.builtIn}</p>
              {(data.groups ?? []).map((group) => {
                const own = jobs.filter((j) => !j.authored && j.group === group.key);
                return own.length ? <Group key={group.key} label={group.label} jobs={own} open={!shut[group.key]} toggle={fold(group.key)} tasks={tasks} waitingFor={waitingFor} /> : null;
              })}
            </section>
          </>
        )}
      </Loaded>
      {adding ? <NewTask close={() => setAdding(false)} tasks={tasks} /> : null}
    </Page>
  );
}
