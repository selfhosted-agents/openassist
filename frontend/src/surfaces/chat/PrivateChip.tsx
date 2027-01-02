/* WHAT CHANGED FOR THE OWNER, by the composer: "Private · writes and sends ask first in this chat"; what it read since Start clean is in its tooltip, worded here from the sentinel's codes
 * (`GET /sessions/{id}/private`, `policy.SessionPrivateCodes`, held to `contracts/private-sources.vectors.json`) with the reason (the page reader's rule is `core/agent/pagereader.py` `for_private`) and Start clean one tap away. It decides nothing: the sentinel
 * holds the posture whatever this draws, so a chat that read nothing private, or a sentinel that could not be asked (`null`, or a failed read), draws no chip.
 *
 * ONE LINE UNDER THE CHIP SAYS WHY AND WHAT START CLEAN DOES, in view: the reason was only in the tooltip, which a phone never shows, and "Start clean" meant nothing before it was tapped. */
import { api } from "../../kernel/lib/api";
import { START_CLEAN_DOES, useStartClean } from "../../kernel/lib/startClean";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { TAP } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";

/** A record of reads the sentinel could not load is not a thing the chat read, and only a gateway restart lifts it, so it gets a sentence of its own. */
const RECORD_LOST = "record_lost";
const LOST = "The record of what this chat read could not be trusted, so it asks before it writes or sends until the gateway restarts.";

/** The sentinel's code for each kind of read, in words that read plainly after "It read"; `connector:<server>` names a plugin's server, and a code a newer sentinel sends reads as something private. */
const WORDS: Record<string, string> = { notes: "your notes or mail", recalled: "notes of yours that a search found", shell: "a shell's output" };
const CONNECTOR = "connector:";
const plain = (code: string) => (code.startsWith(CONNECTOR) ? `the ${code.slice(CONNECTOR.length)} connector` : (WORDS[code] ?? "something private"));

const listed = (read: string[]) => (read.length < 2 ? read.join("") : `${read.slice(0, -1).join(", ")} and ${read[read.length - 1]}`);

/** Why writes and sends ask here, and what Start clean does about it, in one line: the owner's own notes are not "something from outside" (`START_CLEAN_DOES` and the tooltip carry the rest). */
const whyLine = (words: string[]) => `It read ${listed(words)}, so it asks before it writes or sends. Start clean drops that; memory stays.`;

export function PrivateChip({ session, onClean }: { session: string; onClean?: () => void }) {
  const runs = useRevision("runs");
  const cards = useRevision("approvals");                    // Start clean from the menu or another tab moves this one
  const read = useResource<{ private: string[] | null }>(() => api(`/sessions/${encodeURIComponent(session)}/private`), [session, runs, cards]);
  const { go: clean, busy, failed: said } = useStartClean(session, () => { read.reload(); onClean?.(); });
  const codes = read.error ? [] : (read.data?.private ?? []);       // a failed read keeps its last data, which is no answer
  if (!codes.length) return null;
  const lost = codes.includes(RECORD_LOST), sources = codes.map(plain);
  const why = lost ? LOST : `Private: this chat read ${sources.join("; ")}. Until Start clean, its sends and writes ask first, and a page is read with your question only on this chat's own provider: another provider gets a fixed question, or this machine's model reads it.`;
  return (
    <span className="inline-flex max-w-full flex-col items-start gap-1">
      <span data-testid="private-chip" title={why} className="inline-flex items-center gap-1.5 rounded-pill bg-signal-soft px-2 py-0.5 text-meta text-fg">
        <Shown text="Private · writes and sends ask first in this chat" />
        <span aria-hidden="true" className="text-fg-dimmer">·</span>
        <button type="button" disabled={busy} onClick={clean} title={START_CLEAN_DOES}
          className={`cursor-pointer border-0 bg-transparent p-0 text-meta font-medium text-brand hover:underline disabled:opacity-60 ${TAP}`}>Start clean</button>
        {said ? <span role="alert" className="text-stop"><Shown text={said} /></span> : null}
      </span>
      <span data-testid="private-why" className="text-meta text-fg-dim"><Shown text={lost ? LOST : whyLine(sources)} /></span>
    </span>
  );
}
