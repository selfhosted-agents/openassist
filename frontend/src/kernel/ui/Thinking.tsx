/* The thinking indicator: what a run that is alive looks like. A dedicated glyph animates and text never does: the label holds still, because it is the part a reader is trying to read.
 * The glyph is the product mark in its thinking state (the lit pane walking the four panes), which replaces the reading dots and every generic spinner. A live elapsed count rides beside it,
 * so movement is never the only signal a run is alive: under reduced motion the pane holds still and the seconds keep ticking.
 *
 * Two exports rather than one component, because the two halves have different lifetimes: the mark is pure CSS and costs nothing, and the count owns a timer. A caller that wants a still
 * glyph should not pay for an interval.
 */
import { useEffect, useState } from "react";

import { formatDuration } from "../lib/format";
import { Mark } from "./Mark";

/** The thinking mark. `aria-hidden` because it says exactly what `<Elapsed>` says, and a screen reader announcing a decorative glyph beside a live figure is noise. */
export function ThinkingMark({ size = 14 }: { size?: number }) {
  return <Mark size={size} state="thinking" className="thinking-mark" />;
}

/** A line that says what is being read or waited for, with the thinking mark before it: the product's loading state. */
export function Reading({ children, size = 16 }: { children: string; size?: number }) {
  return <p role="status" className="reading m-0 text-meta"><ThinkingMark size={size} />{children}</p>;
}

/** How long this run has been going, ticking.
 *
 *  One timer at 10Hz rather than a frame loop: the figure is rendered to a tenth of a second,
 *  so a frame loop would do several times the work for a digit nobody can see change. It
 *  clears on unmount, which is the only lifetime it has.
 *
 *  `startedAt` is a wall-clock stamp from the caller and never a duration this measures
 *  itself, because a component that counts its own mount time reports how long it has been
 *  on screen rather than how long the run has been going.
 *
 *  Not a live region, and hidden from the accessibility tree: the thread is a `role="log"` that reads text changes, and a figure rewritten ten times a second would be read
 *  ten times a second. The label beside it is held still, and is what a screen reader says. */
export function Elapsed({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    // A timer on purpose: this is a clock for a run that is alive, not a refresh the SSE stream
    // could drive. `window.setInterval` rather than the bare global is the idiom that passes
    // `no-restricted-globals` while the exception is named here.
    const id = window.setInterval(() => setNow(Date.now()), 100);
    return () => window.clearInterval(id);
  }, []);
  const s = Math.max(0, (now - startedAt) / 1000);
  return (
    <span className="tnum" aria-hidden="true">
      {formatDuration(s * 1000)}
    </span>
  );
}
