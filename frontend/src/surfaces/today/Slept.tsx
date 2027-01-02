/* What the night left for the owner, in two sections. PARKED FOR YOU: the calls its tasks parked for a tap (the morning cards), under the local day each was parked on and then grouped by task (Allow once,
 * Deny, Details), in a heading that is true of every day under it. WHILE YOU SLEPT: what a task that delivers to Today said in the owner's local night, 22:00 to 07:00, when the clock ran it (a run started by hand is not the night's: `core/reads/slept.py`), the cards decided
 * since, the analyst's critical finding of that night and what the night refused (and never parked), one card each in a two-column grid that is one column on a phone; those are the night's own. A section with nothing to say is not drawn, because a quiet night has nothing to read,
 * and a read that failed says so in its section's place, so a silent failure is never mistaken for a quiet night. EVERY CARD THE LEDE COUNTS IS DRAWN: a day shows its first few and folds the rest behind "+n more". */
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { ParkedCard } from "../../contract/wire";
import { TAP } from "../../kernel/ui/kit";
import { DecidedCard, MorningCard } from "../../kernel/ui/MorningCard";
import { RefusedNote } from "../../kernel/ui/RefusedNote";
import type { Resource } from "../../kernel/lib/useResource";
import { Failed } from "../../kernel/ui/State";
import { BriefCard } from "./BriefCard";
import { FindingCard } from "./FindingCard";
import type { AnalystRead, Approval, NightRead, ParkedRead, Plugin } from "./types";
import { byDay, byTask, criticalFindings, decidedToday, dismissRun, MORNING, MORNING_MAX, nightBriefs, nightOf, nightRunOf, PATH, READS, SLEPT } from "./words";

/** One local day's cards: its first few, and the rest behind a tap that says how many. */
function Day({ day, cards, draw }: { day: string; cards: ParkedCard[]; draw: (held: ParkedCard[]) => ReactNode }) {
  const [all, setAll] = useState(false);
  const folded = cards.length > MORNING_MAX.day;
  const held = all || !folded ? cards : cards.slice(0, MORNING_MAX.day);
  return (
    <section aria-label={day} className="mb-4">
      <h3 className="m-0 mb-2 text-ui font-semibold text-fg-dim">{day}</h3>
      {draw(held)}
      {folded ? (
        <button type="button" aria-expanded={all} onClick={() => setAll(!all)}
          className={`cursor-pointer border-0 bg-transparent p-0 text-body text-brand hover:underline ${TAP}`}>
          {all ? MORNING.fewerCards : MORNING.moreCards(cards.length - MORNING_MAX.day)}
        </button>
      ) : null}
    </section>
  );
}

export function Slept({ analyst, briefs, parked, approvals, plugins, now }: {
  analyst: Resource<AnalystRead>; briefs: Resource<NightRead>; parked: Resource<ParkedRead>; approvals: Resource<Approval[]>; plugins: Resource<Plugin[]>; now: number;
}) {
  const found = criticalFindings(analyst.error ? null : analyst.data, briefs.error ? null : briefs.data);
  const ranAt = analyst.data?.run?.finished_ms;
  const finding = found.length > 0 && Boolean(ranAt);
  const night = nightOf(parked.error ? null : parked.data);
  const cards = night?.readable ? night.cards : [];
  /* A TASK WHOSE STEP IS PARKED HAS ITS CARD HERE: the brief that says "1 step parked · Open brief" about the same run is the card said twice, so it is left out while the card waits. */
  const [gone, setGone] = useState<string[]>([]);
  const dismiss = (trace: string) => { dismissRun(trace); setGone([...gone, trace]); };
  const said = nightBriefs(briefs.error ? null : briefs.data?.briefs ?? null).filter((b) => !gone.includes(b.run!.trace_id) && !(b.run?.parked_open && cards.some((card) => card.task === b.name)));
  const decided = night?.readable ? decidedToday(night.recent, now, false).slice(0, MORNING_MAX.decided) : [];
  const unreadable = night !== null && !night.readable;
  const refused = night?.refused ?? null;
  const unread = briefs.error ? [] : briefs.data?.unread ?? [];
  const asleep = analyst.error || briefs.error || unread.length || finding || said.length || decided.length || refused?.count;
  const waiting = parked.error || unreadable || cards.length;
  if (!asleep && !waiting) return null;
  /* "WHILE YOU SLEPT" ONLY WHEN IT IS TRUE of every task run drawn: a daytime run or a Run now makes it the runs since the owner last looked. */
  const title = said.some((b) => b.held) ? SLEPT.held : said.every((b) => b.overnight !== false) ? SLEPT.title : SLEPT.unseen;
  const named = plugins.data ?? [];
  const rowOf = (id: number | null) => (id === null ? null : approvals.data?.find((row) => row.id === id) ?? null);
  const draw = (held: ParkedCard[]): ReactNode => byTask(held).map((group) => (
    <div key={group.task} data-testid="morning-group" className="mb-4">
      <p className="m-0 mb-2 text-body font-semibold text-fg-dim [overflow-wrap:anywhere]">{MORNING.group(group.task, group.cards.length)}</p>
      <div className="grid grid-cols-1 gap-4">
        {group.cards.map((card) => (
          <MorningCard key={card.id} card={card} row={rowOf(card.approval_id)} plugins={named} now={now} onTapped={parked.reload} />
        ))}
      </div>
    </div>
  ));
  const heading = (title: string, first: boolean): ReactNode => (
    <h2 className="m-0 mb-3 flex items-center gap-2 text-title font-semibold">
      {title}
      {first ? <Link to={PATH.tasks} className={`ml-auto text-body font-medium text-brand no-underline hover:underline ${TAP}`}>{SLEPT.all}</Link> : null}
    </h2>
  );
  return (
    <>
      {waiting ? (
        <section aria-label={SLEPT.parked} className="mt-6">
          {heading(SLEPT.parked, true)}
          {parked.error ? <Failed error={parked.error} retry={parked.reload} read={READS.parked} /> : null}
          {unreadable ? <Failed error={night!.says} retry={parked.reload} read={READS.parked} /> : null}
          {byDay(cards, now).map((day) => <Day key={day.ago} day={day.day} cards={day.cards} draw={draw} />)}
        </section>
      ) : null}
      {asleep ? (
        <section aria-label={title} className="mt-6">
          {heading(title, !waiting)}
          {analyst.error ? <Failed error={analyst.error} retry={analyst.reload} read={READS.analyst} /> : null}
          {briefs.error ? <Failed error={briefs.error} retry={briefs.reload} read={READS.briefs} /> : null}
          {unread.map((one, i) => <Failed key={`${i}:${one.name}`} error={one.error} retry={briefs.reload} read={nightRunOf(one.name)} />)}
          {decided.length || said.length || finding ? (
            <div className="grid grid-cols-2 gap-4 max-nav:grid-cols-1">
              {decided.map((item) => <DecidedCard key={`${item.approval_id}:${item.run_trace}`} item={item} plugins={named} now={now} />)}
              {said.map((b) => <BriefCard key={b.run!.trace_id} brief={b} onDismiss={dismiss} />)}
              {finding ? <FindingCard finding={found[0]!} ranAt={ranAt!} others={found.length - 1} now={now} /> : null}
            </div>
          ) : null}
          <RefusedNote refused={refused} now={now} />
        </section>
      ) : null}
    </>
  );
}
