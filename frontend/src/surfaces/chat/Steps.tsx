/* THE STEPS BLOCK: one quiet line above an answer, "Used 5 tools · 4 s", that opens to each tool the
 * turn called and the gate's word on it. Live it reads "Reading a web page · 2 so far" (the words the mark says, `nowline.verbOf`, for the call under way, else the last that ended), with the thinking mark, and it NEVER OPENS ON
 * ITS OWN: a list growing above the answer pushed the words being read down with every call. It opens when the reader taps it, and stays
 * as they left it (`LiveLine`, the shared collapsed-live-line primitive).
 *
 * ONE COMPONENT, TWO SOURCES: a turn being watched holds `TraceStep[]` and a reopened message holds
 * the `work` spans its session read carried. Both are reduced to the same `Call` here, so a turn does
 * not reword itself when you walk away and come back. The receipt under the answer (`Timeline.tsx`)
 * and the full trace stay where they were; this is the part a reader scans.
 *
 * A TOOL'S NAME IS THE PLUGIN'S and its summary is the model's own arguments: both are untrusted, so both
 * are drawn through `Shown`, which writes out any character that acts.
 *
 * ASKED AND WAITING ARE DIFFERENT WORDS: a call that stopped on a card reads "Asked", and "Waiting"
 * (the one amber) only while that card is still pending. Allowed is a verdict, not a place, so it
 * wears no hue; Refused and Failed are the stop hue. EACH ROW'S OUTCOME IS THE SERVER'S (status, exit code, reason, run time), so a
 * model that over-claims sits beside a ✗ ("Failed · exit 1 · 0.4s"); a call that never ran says so. A REFUSED ROW SAYS WHY in the clause the model was given (`reasonOf`), never a rule's id,
 * and two reasons are two rows; "None of the steps ran" over an answer is counted from these same rows (`NoneRan.tsx`).
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { formatDuration } from "../../kernel/lib/format";
import { bareTool, outcomeOf, type Call, type Tone } from "../../kernel/lib/calls";
import { verbOf } from "../../kernel/lib/nowline";
import { LiveLine } from "../../kernel/ui/LiveLine";
import { Shown } from "../../kernel/ui/Shown";
import { KEY_REFUSED, replaceKeyPath } from "../../kernel/lib/keyRefused";

const TAG: Record<Tone, string> = {
  neutral: "bg-surface-3 text-fg-dim", signal: "bg-signal-soft text-signal", stop: "bg-stop-soft text-stop",
};

/** The plugin of a wire name, `github` for `mcp__github__get_me`; null for a built-in tool. */
const pluginOf = (tool: string): string | null => /^mcp__([^_].*?)__.+$/.exec(tool)?.[1] ?? null;

/** A call's summary, cut to one line until tapped, then whole: the server keeps a long line's tail (`toolsummary._clip`), and the row must not cut it again. */
function About({ text }: { text: string }) {
  const [whole, setWhole] = useState(false);
  return (
    <button type="button" aria-expanded={whole} onClick={() => setWhole(!whole)} data-testid="step-about"
      className={`min-w-0 max-w-full cursor-pointer border-0 bg-transparent p-0 text-left text-fg-dimmer ${whole ? "break-all" : "truncate"}`}>
      <Shown text={text} />
    </button>
  );
}

/** The answer's footer: what the run did, in the server's words from its ledger ("ran a shell command ×3, 1 failed"), never the model's. */
export function DidLine({ lines }: { lines?: readonly string[] }) {
  return lines?.length ? <p data-testid="did" className="m-0 mt-2 text-meta text-fg-dimmer"><Shown text={lines.join(" · ")} /></p> : null;
}

/** Repeats fold into one row ("search_gmail_messages ×2"); a different verdict is its own row. */
function grouped(calls: Call[], waiting: boolean) {
  const rows = new Map<string, { call: Call; n: number; word: string; tone: Tone; note?: string; took?: string }>();
  calls.forEach((call, i) => {
    /* only the newest held call can be the one still pending */
    const pending = waiting && i === calls.length - 1;
    const said = outcomeOf(call, pending);
    const key = `${call.tool}|${said.word}${said.word === "Refused" ? `|${said.note}` : ""}`;               // two reasons are two rows
    const seen = rows.get(key);
    if (seen) seen.n += 1; else rows.set(key, { call, n: 1, ...said });
  });
  return [...rows.values()];
}

export function Steps({ calls, live = false, going, waiting = false, ms }: {
  calls: Call[];
  /** The turn is running now: the line says so and wears the live mark; it still opens only when tapped. */
  live?: boolean;
  /** The call under way, which the live line names as the mark does; none between calls, and then the line names the last that ended. */
  going?: { tool: string; doing?: string };
  /** A card is pending: the last held call reads "Waiting", not "Asked". */
  waiting?: boolean;
  /** How long the turn took, when the server said. */
  ms?: number | null;
}) {
  if (!calls.length) return null;
  const took = ms != null && ms > 0 ? ` · ${formatDuration(ms)}` : "";
  const last = calls[calls.length - 1]!;
  const verb = going ? verbOf(going.tool, going.doing) : verbOf(last.tool, last.doing);
  const label = live ? <>{verb.bare ? <span className="font-mono"><Shown text={verb.words} /></span> : <Shown text={verb.words} />} · {calls.length} so far</>
    : `Used ${calls.length} tool${calls.length === 1 ? "" : "s"}${took}`;
  return (
    <LiveLine testId="steps" className="mb-3" live={live} label={label}>
      <ul className="m-0 grid list-none gap-1.5 border-l-2 border-line-hi py-1 pl-3.5 text-body text-fg-dim">
        {grouped(calls, waiting).map(({ call, n, word, tone, note, took }) => (
          <li key={`${call.tool}|${word}|${note ?? ""}`} className="flex flex-wrap items-center gap-2">
            <span className="font-mono"><Shown text={bareTool(call.tool)} />{n > 1 ? ` ×${n}` : ""}</span>
            {n === 1 && call.about ? <About text={call.about} /> : null}
            <span className={`rounded-in px-2 py-0.5 text-meta font-medium ${TAG[tone]}`}>
              <span aria-hidden="true">{tone === "stop" ? "✗ " : word === "Allowed" || word === "Ran" ? "✓ " : ""}</span>{word}
            </span>
            {/* a folded row's time would be its first call's alone */}
            {note || (n === 1 && took) ? <span className="text-meta text-fg-dimmer tnum">{[note, n === 1 ? took : null].filter(Boolean).join(" · ")}</span> : null}
            {word === KEY_REFUSED.tag && pluginOf(call.tool) ? (
              <Link to={replaceKeyPath(pluginOf(call.tool)!)} className="text-meta font-medium text-brand no-underline hover:underline">{KEY_REFUSED.replace}</Link>
            ) : null}
          </li>
        ))}
      </ul>
    </LiveLine>
  );
}
