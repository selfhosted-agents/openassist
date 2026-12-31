/* Memory › Held: what the curator would not decide alone, one row each, with the three things the owner can do about it. Nothing here is used
 * until it is kept. Keep and Discard write now, one claim at a time, and are told on the toast with Undo; Not now writes nothing (the
 * line stays held) and only marks the row until the page is read again. The words are the plain ones ("Hold" beside "Keep" and "Drop"
 * read as three ways of saying one thing); the wire's `hold` and `drop` decisions are the server's and stay.
 *
 * KEEP IS REFUSED WHERE THE CLAIM IS UNTRUSTED. A line built from outside content is never kept on its own, so it waits in a closed fold under one Discard all;
 * a held strike is judged when upkeep next runs, so its Keep is drawn and off, saying so. A held supersede asks "Replace the old fact with the new one?": Keep strikes the old line, Discard keeps it. */
import { useState } from "react";

import { api, ApiError } from "../../kernel/lib/api";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { Button, Fold } from "../../kernel/ui/kit";
import { Loaded } from "../../kernel/ui/State";

import { fromOutside, useMemory, type Held, type HeldRead } from "./context";
import { LabelTag, Plate, PlateRow } from "../../kernel/ui/claims/parts";
import { dayWords } from "./words";

type Choice = "keep" | "hold" | "drop";

/** Why a line waited, in a sentence. The kind is the line's own word for what upkeep wanted to do. */
export function whyHeld(h: Pick<Held, "kind" | "lineage" | "posture">): string {
  if (h.kind.startsWith("person ")) {
    const who = h.kind.split(" ")[1] ?? "someone";
    if (h.posture === "curation") return `Upkeep wanted to file this under ${who}, and it waited for you.`;
    return h.posture && h.posture !== "clean"
      ? `A chat that had read outside content tried to write this about ${who}.` : `A chat tried to write this about ${who}; it waited for you.`;
  }
  if (h.kind.startsWith("import ")) return "It came in with an import and waited for you: it read like an instruction, or it is a note's question.";
  if (h.kind.startsWith("area ")) return `Filing it under the ${h.kind.split(" ")[1]} area waited for you.`;
  if (h.kind === "supersede") return "Upkeep thinks a newer fact replaces this one, and left the call to you.";
  if (h.kind === "strike") return "You struck its source, and upkeep wants to strike this copy too.";
  if (h.kind === "review-due") return "Its note is due for review: is it still true?";
  if (h.kind.includes("private value")) return "It holds a number like an ID, a card or an account, so it waited for you.";
  return h.lineage === "tainted-derived" || h.kind.includes("tainted")
    ? "Built from something read outside, so it waited for you." : "Upkeep ran with nobody watching, so this waited for you.";
}

/** Whether a Keep from here is something the product does: a promotion, a replacement, a write to a person or an imported line. */
const judgeable = (h: Held) => h.kind === "supersede" || h.kind.startsWith("promote") || h.kind.startsWith("person ") || h.kind.startsWith("import ");

/** How much of a fact a supersede's question quotes before it breaks off at a word: the old one by its start, the new one by its end, where the two differ. */
const QUOTED = 40;
const head = (text: string) => (text.length > QUOTED ? `${text.slice(0, QUOTED + 1).replace(/\s+\S*$/, "") || text.slice(0, QUOTED)} …` : text);
const tail = (text: string) => (text.length > QUOTED ? `… ${text.slice(-(QUOTED + 1)).replace(/^\S*\s+/, "") || text.slice(-QUOTED)}` : text);

/** What a row asks: a supersede reads "Replace “Mira's dentist is Dr. Hale …” with “… Dr. Park”?", anything else is the claim itself. */
export const askOf = (h: Pick<Held, "kind" | "claim" | "by">): string =>
  h.kind === "supersede" && h.by ? `Replace “${head(h.claim)}” with “${tail(h.by)}”?` : h.claim;

export default function HeldTab() {
  const { version, changed, say } = useMemory();
  const revision = useRevision("memory");
  const held = useResource<HeldRead>(() => api<HeldRead>("/memory/pending"), [revision, version]);
  const [held2, setHeld2] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState<number | null>(null);

  async function decide(lines: Held[], choice: Choice) {
    const first = lines[0];
    if (!first) return;
    if (choice === "hold") { setHeld2((s) => new Set(s).add(first.line)); say({ text: "Left for later." }); return; }
    setBusy(first.line);
    try {
      const done = await api<{ trace_id: string }>("/memory/pending/decide", {
        method: "POST", body: { decisions: lines.map((h) => ({ line: h.line, text: h.claim, decision: choice })) } });
      say({ text: choice === "keep" ? (first.kind === "supersede" ? "Replaced." : "Kept. It's in About you.") : lines.length > 1 ? `Discarded ${lines.length}.` : "Discarded.", trace: done.trace_id });
      changed();
    } catch (e) {
      say({ text: e instanceof ApiError ? e.message : "could not reach the server", bad: true });
      held.reload();
    } finally { setBusy(null); }
  }

  return (
    <div>
      <p className="m-0 mb-4 text-ui text-fg-dim">These are guesses. Keep the ones that are right. Nothing here is used until it is kept.</p>
      <Loaded resource={held} skeleton={3} skeletonShape="row" read="what is held" firstRun
        isEmpty={(d) => !d.held.length} empty={{ title: "Nothing is held.", hint: "A fact an unattended run will not write waits here." }}>
        {(d) => {
          const mine = d.held.filter((h) => !fromOutside(h));
          const outside = d.held.filter(fromOutside);
          return (
            <>
              {mine.length ? (
                <Plate label="held facts">
                  {mine.map((h) => (
                    <PlateRow key={h.line}>
                      <Line h={h} />
                      {held2.has(h.line) ? (
                        <span className="inline-flex h-5.5 items-center rounded-sm bg-signal-soft px-2 text-meta font-medium text-signal">Not now</span>
                      ) : (
                        <div className="flex shrink-0 flex-wrap gap-1.5 max-nav:w-full">
                          <Button primary size="xs" busy={busy === h.line} disabled={!judgeable(h)} label={h.kind === "supersede" && h.by ? `Keep: ${askOf(h)}` : `Keep “${h.claim}”`}
                            title={judgeable(h) ? undefined : "Judged when memory upkeep next runs, from Tasks"}
                            onClick={() => void decide([h], "keep")}>Keep</Button>
                          <Button size="xs" line label={`Not now “${h.claim}”`} onClick={() => void decide([h], "hold")}>Not now</Button>
                          <Button ghost size="xs" busy={busy === h.line} label={`Discard “${h.claim}”`} onClick={() => void decide([h], "drop")}>Discard</Button>
                        </div>
                      )}
                    </PlateRow>
                  ))}
                </Plate>
              ) : <p className="m-0 text-body text-fg-dim">Nothing to check.</p>}
              {/* NEVER KEPT, SO NOT ASKED: a line built from outside has one outcome, and it waits closed under one Discard all. */}
              {outside.length ? (
                <Fold label={`Read from outside — not kept · ${outside.length}`} className="mt-4">
                  <p className="m-0 mt-2 text-body text-fg-dim">Instruction-like text from outside is never kept on its own.</p>
                  <Plate label="facts from outside">
                    {outside.map((h) => <PlateRow key={h.line}><Line h={h} /></PlateRow>)}
                  </Plate>
                  <div className="mt-2"><Button size="xs" busy={busy === outside[0]!.line} onClick={() => void decide(outside, "drop")}>Discard all</Button></div>
                </Fold>
              ) : null}
            </>
          );
        }}
      </Loaded>
    </div>
  );
}

function Line({ h }: { h: Held }) {
  return (
    <div className="min-w-0 flex-1">
      <p className="m-0 break-words text-lead text-fg">{askOf(h)}</p>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-fg-dimmer">
        <LabelTag label={h.lineage} />
        <span className="font-mono">{h.source_path}</span>
        {h.day ? <span>· {dayWords(h.day)}</span> : null}
        <span>· {whyHeld(h)}</span>
      </div>
    </div>
  );
}
