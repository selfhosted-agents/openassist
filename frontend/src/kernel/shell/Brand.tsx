/* The brand: the Window mark and the wordmark, "OpenAssist" in the system font (`docs/specs/6-interface.md`; the masters are `core/ui/static/brand/`). The mark rests in
 * the brand blue and THINKS while a chat is reading or answering or anything else is running, so the one living thing in the rail says that something is going on. It leads to Today and carries a real accessible
 * name, because an unlabelled link is uncrawlable. `ui/Mark` is the same drawing, live, in every other place a state is shown. */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { useStream } from "../lib/stream";
import { Mark } from "../ui/Mark";

export function Brand({ className = "", plain = false }: { className?: string; plain?: boolean }) {
  /* `plain` is the drawing alone, for a page that shows the wordmark as its subject (the Brand page): there it is a picture, not a second way home. */
  const Wrap = plain ? PlainWrap : HomeLink;
  /* THINKING while anything is in flight (the live stream's `busy`: runs, operations and jobs), as the rail has always said that something is working. */
  const busy = Number(useStream().counts.busy || 0) > 0;
  return (
    <Wrap className={`flex items-center gap-2.5 text-fg no-underline ${className}`}>
      <Mark size={22} state={busy ? "thinking" : "rest"} />
      <span className="text-[1.0625rem] font-semibold tracking-normal text-fg">OpenAssist</span>
    </Wrap>
  );
}

const HomeLink = ({ className, children }: { className: string; children: ReactNode }) => (
  <Link to="/today" aria-label="OpenAssist, Today" title="OpenAssist" className={className}>{children}</Link>
);
const PlainWrap = ({ className, children }: { className: string; children: ReactNode }) => (
  <span role="img" aria-label="OpenAssist" className={className}>{children}</span>
);
