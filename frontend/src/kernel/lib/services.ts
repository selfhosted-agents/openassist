/* What the product says when a part of it is not answering, from `GET /health`'s `reachable` (the console's own probe of the sentinel, the key holder, the agent, the runner as the
 * agent reports it, the rooms broker and the channels service; a deployment that has fewer lists fewer). `true` is answering, `false` is not, and a part that is not listed is not asked about.
 *
 * THE READ SAYS ONLY WHAT IT KNOWS: a read that failed or has not come back draws nothing (a console that does not answer is the live-stream mark's to say), and a failed re-read
 * leaves nothing of the answer before it, so a part that was away is never shown as away on old news. The runner is reached through the agent, so one listed beside a silent agent
 * is that silence's consequence and is not a second line. */
import { useEffect, useRef, useState } from "react";

import { api } from "./api";
import { usePoll } from "./poll";
import { useResource } from "./useResource";

/** One part that does not answer: `title` says which and what it stops, `effect` what waits for it. */
export type Away = { key: string; title: string; effect: string };

/** The parts in the order they matter: what a turn needs first. */
const PARTS: readonly (readonly [key: string, title: string, effect: string])[] = [
  ["sentinel", "The safety check is not answering", "Nothing can run until it is back."],
  ["vault", "The key holder is not answering", "Models and sign-ins that need a key cannot be reached until it is back."],
  ["agent", "The assistant is not answering", "Messages and tasks wait until it is back."],
  ["runner", "Commands cannot run", "The place they run is not answering."],
  ["rooms", "Connectors cannot start", "The service that runs them is not answering."],
  ["channels", "Chat channels are offline", "Messages sent to the bot wait until it is back."],
];

/** The parts `reachable` says do not answer, or none for anything that is not that map. */
export function awayOf(reachable: unknown): Away[] {
  if (typeof reachable !== "object" || reachable === null) return [];
  const said = reachable as Record<string, unknown>;
  return PARTS
    .filter(([key]) => said[key] === false && !(key === "runner" && said.agent === false))
    .map(([key, title, effect]) => ({ key, title, effect }));
}

/** The parts away in BOTH of the last two reads: one missed probe is a hop that was slow under load, not a part that is down. A part away in one
 *  read and back in the next is never said; one that is still away fifteen seconds later is, so a real outage is said one read later and never hidden. */
export function confirmedAway(before: readonly Away[] | null, now: readonly Away[]): Away[] {
  if (!before) return [];
  const was = new Set(before.map((part) => part.key));
  return now.filter((part) => was.has(part.key));
}

/** How soon a part seen away once is asked about again, to confirm it before the banner says so. */
export const CONFIRM_MS = 2_000;

export function useAway(): Away[] {
  const read = useResource<{ reachable?: unknown }>(() => api<{ reachable?: unknown }>("/health"), []);
  usePoll(read);
  const { reload } = read;
  /* THE LAST SETTLED READ, and what is said from the last two: a failed read clears both, so nothing is said on old news. */
  const last = useRef<Away[] | null>(null);
  const [shown, setShown] = useState<Away[]>([]);
  useEffect(() => {
    if (read.loading) return undefined;
    if (read.error) { last.current = null; setShown([]); return undefined; }
    const found = awayOf(read.data?.reachable);
    const said = confirmedAway(last.current, found);
    last.current = found;
    setShown(said);
    /* A PART SEEN AWAY ONCE IS ASKED ABOUT AGAIN SOON, not at the next quarter minute: a real outage is said a moment later. */
    if (said.length === found.length) return undefined;
    const again = window.setTimeout(reload, CONFIRM_MS);
    return () => window.clearTimeout(again);
    // Each settled read counts once: `read.data` is a new object on each read, and `loading` goes up and down around it.
  }, [read.loading, read.error, read.data, reload]);
  return read.error ? [] : shown;
}
