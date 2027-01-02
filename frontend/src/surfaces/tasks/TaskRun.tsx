/* ONE RUN OF A TASK, as its History row opens it: the task's own name, when it ran and how it ended, and what it said, open, before anything else. The trace
 * (the waterfall, the safety checks) is one link down, "See the work": a row of History is a question about the result, and the machinery is for the one who asks.
 * The page is the task's (the Tasks door stays lit and the way back is "Back to <the task>"), where the trace page is Advanced's. */
import { Link, useParams } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { MORNING, nightOf, parkedOfRun, taskTitle } from "../../kernel/lib/morning";
import { OUTCOME_TEXT, runOutcome } from "../../kernel/lib/runOutcome";
import { useResource } from "../../kernel/lib/useResource";
import { useRevision } from "../../kernel/lib/stream";
import { useParked } from "../../kernel/lib/useParked";
import { Icon } from "../../kernel/ui/Icon";
import { Markdown } from "../../kernel/ui/Markdown";
import { Button, Page } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import { TASK, dayOf, outcomeWhy, runCost } from "./words";
import type { Tasks } from "./useTasks";

type RunDetail = { trace_id?: string; status?: string; output?: string | null; conversation?: { id: string; title: string } | null };

export default function TaskRun({ tasks }: { tasks: Tasks }) {
  const { name: raw = "", trace: rawTrace = "" } = useParams<{ name: string; trace: string }>();
  const name = decodeURIComponent(raw);
  const trace = decodeURIComponent(rawTrace);
  const runs = useRevision("runs");
  const resource = useResource<RunDetail>(() => api<RunDetail>(`/runs/${encodeURIComponent(trace)}`), [trace, runs]);
  const night = nightOf(useParked().parked.data);
  const parts = parkedOfRun(night, trace);
  const occurrence = (tasks.schedule.data?.history ?? []).find((r) => r.trace_id === trace);
  const title = tasks.schedule.data?.jobs.find((j) => j.name === name)?.title ?? taskTitle(name);
  /* THE WORD THE LIST, HISTORY AND TODAY SAY of this run (`runOutcome`), and why in red or amber under it. */
  const ended = occurrence ? runOutcome({ status: occurrence.status, code: occurrence.code, tool_calls: occurrence.tool_calls }) : null;
  const kind = ended?.bar ?? null;
  const how = ended?.word ?? null;
  const why = ended && occurrence ? outcomeWhy(ended, occurrence.status, occurrence.reason, occurrence.code, occurrence.plugin) : null;
  const spent = occurrence ? runCost(tasks.schedule.data?.jobs.find((j) => j.name === name), occurrence) : null;
  const facts = [occurrence ? dayOf(occurrence.started_ts ?? occurrence.scheduled_for) : null, occurrence ? how : null, spent].filter(Boolean).join(" · ");
  return (
    <>
      <Link to={`/tasks/${encodeURIComponent(name)}`} data-testid="back-to-task"
        className="mb-2.5 inline-flex w-fit items-center gap-1 self-start text-body text-fg-dim no-underline hover:text-fg max-nav:min-h-11">
        <Icon name="chevron-left" size={14} />{TASK.backTo(title)}
      </Link>
      <Page title={title} subtitle={facts || undefined} tabs={false}>
        <Loaded resource={resource}
          isEmpty={(d) => !d || !d.trace_id}
          missing={{ title: TASK.runGone, hint: TASK.runGoneHint, action: <Button to={`/tasks/${encodeURIComponent(name)}`}>{TASK.backTo(title)}</Button> }}
          empty={{ title: TASK.runGone, hint: TASK.runGoneHint }}>
          {(run) => (
            <div className="mx-auto flex max-w-3xl flex-col gap-5">
              {parts.open ? (
                <p data-testid="run-parked" className="m-0 flex flex-wrap items-center gap-3 text-ui text-signal">
                  {MORNING.runLine(parts.open, parts.dealt)}
                  <Button primary size="xs" to="/today">{MORNING.seeCard}</Button>
                </p>
              ) : null}
              {kind === "failed" || kind === "unfinished" ? (
                <p role="status" data-testid="run-failed" className={`m-0 text-ui ${OUTCOME_TEXT[ended!.tone]}`}>
                  <Shown text={why || TASK.runNoReason} />
                </p>
              ) : null}
              <section aria-label={TASK.answer} data-testid="run-answer" className="card card-pad">
                <h2 className="m-0 mb-2 text-title font-semibold text-fg">{TASK.answer}</h2>
                {run.output?.trim() ? <div className="text-body text-fg"><Markdown source={run.output} /></div>
                  : run.conversation ? <p className="m-0 text-body text-fg-dim">{TASK.inChat} <Link to={`/chat/${encodeURIComponent(run.conversation.id)}`} className="text-brand no-underline hover:underline">{TASK.openChat}</Link></p>
                  : <p className="m-0 text-body text-fg-dim">{TASK.saidNothing}</p>}
              </section>
              <p className="m-0">
                <Link to={`/chat/run/${encodeURIComponent(trace)}`} data-testid="see-the-work" className="text-ui font-medium text-brand no-underline hover:underline">
                  {TASK.seeWork}
                </Link>
              </p>
            </div>
          )}
        </Loaded>
      </Page>
    </>
  );
}
