/* The warning before an Allow on a tool that is not a read, the same words and the same two taps wherever the Allow is asked for: a
 * plugin tool's switch on its page and a card's "always" on the Approvals page. The server writes nothing until the second, confirmed
 * tap, and the sentence after the fixed line is the server's own reason for this tool. */
import { lazy, Suspense } from "react";

import { Button } from "./kit";
import { Shown } from "./Shown";

const AllowSheet = lazy(() => import("./AllowSheet"));

export const cap = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

/** What the warning says first; the server's reason follows it. */
export const WARNING_LINE = "Runs without asking you. Your Send setting still applies, and what one connector read is still checked before another connector gets it.";
export const reasonSentence = (reason: string) => (/[.!?]$/.test(reason) ? cap(reason) : `${cap(reason)}.`);

export function AllowWarning({ tool, posture, reason, onConfirm, onKeep, sheet }: {
  tool: string; posture: string; reason: string; onConfirm: () => void; onKeep: () => void;
  /** Drawn as a sheet over the page (the Approvals card's) rather than in the row it follows (a plugin tool's). */
  sheet?: boolean;
}) {
  if (sheet) return <Suspense fallback={null}><AllowSheet tool={tool} posture={posture} reason={reason} onConfirm={onConfirm} onKeep={onKeep} /></Suspense>;
  /* The group follows the switch in the page, so Tab from Allow reaches it. */
  return (
    <div role="group" aria-label={`${tool}: confirm Allow`} className="mt-2 border-l-2 border-signal pl-3">
      <p className="m-0 max-w-[62ch] text-meta text-fg">{WARNING_LINE} <Shown text={reasonSentence(reason)} /></p>
      <div className="mt-2 flex gap-2">
        <Button size="xs" onClick={onKeep}>Keep {cap(posture)}</Button>
        <Button size="xs" label={`Allow ${tool} without asking`} onClick={onConfirm}>Allow</Button>
      </div>
    </div>
  );
}
