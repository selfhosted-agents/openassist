/* The quiet line: what the day came to in one row, and the way to the pages behind it. How many things left this machine's network
 * (not the total of calls: that count held the product's own background reads, which History leaves out), what the day's calls cost,
 * then History and the memory changes. One line and no more, because a day that went well has nothing to
 * read. Every figure is the owner's local day, and each is a read's own (`GET /audit`, `/ledger`, `/settings`,
 * `/memory/changes/summary`).
 *
 * A READ THAT FAILED IS NOT A READ THAT ANSWERED. `useResource` keeps the last answer when a re-read fails, so the line draws
 * a figure only from a read whose `error` is clear: an old number never sits above "Could not read…" looking current. The
 * failure is said under the line, naming what failed and nothing else, and the figures that did answer still draw. */
import { Fragment } from "react";
import { Link } from "react-router-dom";

import { Icon } from "../../kernel/ui/Icon";
import { TAP } from "../../kernel/ui/kit";
import { answered, type Resource } from "../../kernel/lib/useResource";
import { Failed, Skeleton } from "../../kernel/ui/State";
import type { Levers, MemoryChanges, RanRead, Spent } from "./types";
import { capOf, changesLabel, ICON, ICON_NOTE, NOTE_LINES, PATH, QUIET, quietFacts, READS } from "./words";

type Reads = {
  ran: Resource<RanRead>; ledger: Resource<Spent>; levers: Resource<Levers>; changes: Resource<MemoryChanges>;
  /** Whether the digest card is drawn (null: its read has not answered). A night with a card has its changes in it, so the line leaves its own count out. */
  carded: boolean | null;
};

export function Quiet({ ran, ledger, levers, changes, carded }: Reads) {
  const settled = [ran, ledger, levers, changes].every((read) => read.data !== null || read.error !== null) && carded !== null;
  if (!settled) return <Skeleton lines={NOTE_LINES} />;
  const spent = answered(ledger);
  const facts = quietFacts(answered(ran), spent ? spent.cost : null, capOf(answered(levers)));
  return (
    <>
      <p className="m-0 mt-3 flex flex-wrap items-center gap-x-2.5 gap-y-1 px-4 py-3 text-ui tnum text-fg-dimmer">
        <Icon name={ICON.activity} size={ICON_NOTE} />
        {facts.length ? (
          <span>
            {facts.map((fact, i) => (
              <Fragment key={fact.text}>{i ? QUIET.join : null}<span title={fact.title}>{fact.text}</span></Fragment>
            ))}
          </span>
        ) : null}
        <Link to={PATH.activity} className={`text-brand no-underline hover:underline ${TAP}`}>{QUIET.activity}</Link>
        {carded ? null : (
          <>
            <span aria-hidden>{QUIET.dot}</span>
            <Link to={PATH.memoryChanges} className={`text-brand no-underline hover:underline ${TAP}`}>{changesLabel(answered(changes))}</Link>
          </>
        )}
      </p>
      {ran.error ? <Failed error={ran.error} retry={ran.reload} read={READS.ran} /> : null}
      {ledger.error ? <Failed error={ledger.error} retry={ledger.reload} read={READS.spend} /> : null}
      {levers.error ? <Failed error={levers.error} retry={levers.reload} read={READS.cap} /> : null}
      {changes.error && !carded ? <Failed error={changes.error} retry={changes.reload} read={READS.changes} /> : null}
    </>
  );
}
