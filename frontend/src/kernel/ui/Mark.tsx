/* THE PRODUCT MARK, live: the "Window" (`docs/specs/6-interface.md`). A rounded square with one lit pane, a light on at home. Nine states, one drawing (`kernel/lib/markstate.ts` decides which):
 *
 *   rest      the lit pane rests in the lower right, in the brand blue
 *   heard     the pane pops once and stays a size larger
 *   thinking  the lit pane walks the four panes, slowly: the one loop the product has, and it replaces every generic spinner and set of reading dots
 *   working   the pane steps one quarter for each tool call and rests in the upper right
 *   waiting   the pane rests in amber: the run is waiting on you, and amber means nothing else
 *   done      the pane blinks once and the frame is drawn in the brand blue (green means only "stayed on your machine")
 *   noted     an outline square in the upper left pane, fading: something was kept in memory
 *   stopped   a filled square with a bar, in the stop red: it cannot be misread as a pane, at any size
 *   offline   a dashed frame and a grey pane: this page cannot reach the install
 *
 * Two shapes and no diagonals, so it stays crisp at 16px. `prefers-reduced-motion` (and the motion setting) stops every movement and holds each pane where its state rests, so every
 * state still reads by where the pane sits, how it is drawn and its colour, never by motion alone (`index.css`). The stroke thickens as the mark shrinks. The ink is `--fg`
 * through `currentColor`, the pane `--brand`, the same in both themes.
 */
import type { CSSProperties } from "react";

import type { MarkState } from "../lib/markstate";

export type { MarkState };

/** The stroke ladder, in the drawing's 24 units. */
const strokeOf = (size: number) => (size <= 16 ? 2.4 : size <= 24 ? 2.1 : 1.8);

/** The pane's quarter for the n-th tool call, clockwise from the upper right where it rests (the offsets of the four panes, as `markWalk` steps them). */
const QUARTERS = [["0px", "-5.5px"], ["0px", "0px"], ["-5.5px", "0px"], ["-5.5px", "-5.5px"]] as const;

export function Mark({ size = 24, state = "rest", beat = 0, className, title }: {
  /** Rendered edge, in CSS pixels. */
  size?: number;
  state?: MarkState;
  /** How many tool calls have ended in the run the mark shows: where the working pane stands. */
  beat?: number;
  className?: string;
  /** The accessible name. Without one the mark is decoration and hidden from assistive tech. */
  title?: string;
}) {
  const [x, y] = QUARTERS[beat % QUARTERS.length]!;
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      className={`oa-mark st-${state} ${className ?? ""}`}
      data-state={state}
      style={state === "working" ? { "--wx": x, "--wy": y } as CSSProperties : undefined}
      {...(title ? { role: "img", "aria-label": title } : { "aria-hidden": true })}
      focusable="false"
    >
      <g className="oa-nm">
        <rect className="oa-frame" x="3.5" y="3.5" width="17" height="17" rx="3" strokeWidth={strokeOf(size)} />
        <rect className="oa-pane" x="12" y="12" width="5.5" height="5.5" rx="1.2" />
      </g>
      <g className="oa-stop">
        <rect x="3" y="3" width="18" height="18" rx="4" />
        <rect className="oa-bar" x="7" y="10.8" width="10" height="2.4" rx=".5" />
      </g>
    </svg>
  );
}
