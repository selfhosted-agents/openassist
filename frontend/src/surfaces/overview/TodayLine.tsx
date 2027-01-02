/* THE TODAY LINE, in the chip's place when nothing waits and nothing runs: the day in a few figures, and the way into the report of what crossed the walls. ONE WINDOW: every figure is
 * from local midnight (`facts.today`, `facts.reached`, `spend.spent`), never the last 24 hours the other `facts` hold. A figure the read could not give is left out. */
import { Link } from "react-router-dom";

import type { OverviewLive } from "../../contract/wire";
import { Icon } from "../../kernel/ui/Icon";
import { TODAY } from "./words";

const B = ({ children, title }: { children: string; title?: string }) => <b className="font-semibold text-fg" title={title}>{children}</b>;

export default function TodayLine({ read, open }: { read: OverviewLive; open: () => void }) {
  const f = read.facts;
  const today = f.today;
  const nothing = f.runs === 0 && f.last_run_ts === null;
  return (
    <div data-block="today" className="flex items-center border-t border-line">
      <button type="button" onClick={open} aria-label={TODAY.open} data-testid="today-line" className="block min-w-0 flex-1 cursor-pointer border-0 bg-transparent px-[18px] py-2.5 text-left text-meta leading-normal text-fg-dim hover:text-fg max-nav:px-3">
        {TODAY.lead}: <B>{TODAY.runs(today.runs)}</B> · <B>{TODAY.refused(today.refused)}</B>
        {" · "}<B title={f.reached_partial ? TODAY.partial : undefined}>{`${TODAY.hosts(f.reached.length)}${f.reached_partial ? "+" : ""}`}</B>
        {read.spend.spent !== null ? <> · <B>{TODAY.spend(read.spend.spent)}</B></> : null}
        <Icon name="chevron-right" size={12} className="ml-1 inline align-[-1px]" />
      </button>
      {nothing ? <Link to="/chat" className="mr-[18px] flex-none text-meta font-medium text-brand no-underline hover:underline max-nav:mr-3">{TODAY.ask}</Link> : null}
    </div>
  );
}
