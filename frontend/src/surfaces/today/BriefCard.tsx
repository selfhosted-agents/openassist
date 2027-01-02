/* A task's newest output as a card on Today: its name, when it ran and what it cost, how it ended, the first of what it said, and the way
 * into the run in full and into the task. The words are the task's own, drawn through `Shown`: a task's output is text a model wrote. */
import { Link } from "react-router-dom";

import { Icon } from "../../kernel/ui/Icon";
import { Button, TAP } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { TaskWays } from "../../kernel/ui/TaskWays";
import { Tag } from "../../kernel/ui/Tag";
import type { Brief } from "./types";
import { BRIEF, BRIEF_STOP, briefSaid, briefSub, briefTag, briefTitle, briefTools, ICON, ICON_ROW, PATH, stays } from "./words";

export function BriefCard({ brief, onDismiss }: { brief: Brief; onDismiss: (trace: string) => void }) {
  const run = brief.run!;
  const tag = briefTag(run);
  const title = briefTitle(brief.name);
  const failed = tag.tone === BRIEF_STOP;
  return (
    <article aria-label={title} className="card card-pad flex min-w-0 flex-col gap-2.5" data-testid="brief">
      <div className="flex items-center gap-2.5 text-body text-fg-dimmer">
        <span aria-hidden className="grid size-9 shrink-0 place-items-center rounded-m bg-brand-soft text-brand"><Icon name={ICON.brief} size={ICON_ROW} /></span>
        <div className="min-w-0 flex-1">
          <b className="block text-ui font-semibold text-fg"><Shown text={title} /></b>
          <span className="block tnum">{briefSub(run)}</span>
        </div>
        <Tag tone={tag.tone}>{brief.reminder && !failed ? BRIEF.reminder : tag.words}</Tag>
      </div>
      <p className="m-0 text-ui text-fg-dim [overflow-wrap:anywhere]"><Shown text={briefSaid(run)} /></p>
      <div className="flex flex-wrap items-center gap-2">
        {/* A FAILED RUN OFFERS THE WAY OUT the chat's red card does: the plugin whose tools filled the window, when the room said which; its own page says the rest. */}
        {failed && run.refusal?.plugin ? <Button to={PATH.plugin(run.refusal.plugin)}>{briefTools(run.refusal.plugin)}</Button> : null}
        {failed && run.refusal?.plugin ? <TaskWays task={brief.name} plugin={run.refusal.plugin} /> : null}
        <Button to={PATH.run(run.trace_id)}>{failed ? BRIEF.why : BRIEF.open}</Button>
        {stays(brief) ? <Button ghost label={BRIEF.dismissOne(title)} onClick={() => onDismiss(run.trace_id)}>{BRIEF.dismiss}</Button> : null}
        {brief.more ? <Link to={PATH.task(brief.name)} data-testid="brief-more" className={`text-meta text-fg-dim no-underline hover:underline ${TAP}`}>{BRIEF.more(brief.more)}</Link> : null}
        <Link to={PATH.task(brief.name)} className={`ml-auto text-meta text-fg-dimmer no-underline hover:underline ${TAP}`}>{BRIEF.task}</Link>
      </div>
    </article>
  );
}
