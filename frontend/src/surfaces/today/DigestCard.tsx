/* What I learned, what I let go: what memory changed in the night, as at most five lines, each with the two acts that take it back. Undo puts the claim as it was; That's wrong does the
 * same and tells memory not to learn it again. An act writes as the owner, answers with the trace that undoes it, and the line then says what happened with "Undo that" for as long as the
 * page is open; read again later, it says its state alone, and Memory › Changes keeps the undo. A claim a later change touched is not acted on: the server refuses it and the line says so.
 * The card is the night's: it draws from the first line until the next night begins, and a close hides that night's card in this browser. A night with nothing in it draws nothing, and a
 * read that failed says so in the card's place, so a failure is never taken for a quiet night. */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../../kernel/lib/api";
import { FORGET } from "../../kernel/ui/claims/words";
import { errorText } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button, TAP } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Failed } from "../../kernel/ui/State";
import type { Resource } from "../../kernel/lib/useResource";
import type { Digest, DigestAct, DigestDone, DigestLine } from "./types";
import { actName, DIGEST, ICON, ICON_NOTE, PATH, READ, READS } from "./words";

function Line({ line, reload }: { line: DigestLine; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  /* What "Undo that" reverts: the trace the act answered with, none when it wrote nothing. */
  const [trace, setTrace] = useState<string | null>(null);
  /* Where a struck claim's words still are, as the answer counted them. */
  const [remains, setRemains] = useState("");
  const [lost, setLost] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(call: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try { await call(); reload(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }
  const act = (what: DigestAct) => run(async () => {
    try {
      const done = await api<DigestDone>(READ.digestAct, { method: "POST", body: { line: line.id, act: what } });
      setTrace(done.trace_id);
      setRemains(done.remains ? FORGET.done(done.remains) : "");
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 409 && e.code === "changed")) throw e;
      setLost(true);
    }
  });
  const undoThat = () => run(async () => {
    await api(READ.revert(trace!), { method: "POST" });
    setTrace(null);
    setRemains("");
  });

  const state = lost ? "changed" : line.state;
  const said = DIGEST.said[state];
  return (
    <li data-testid="digest-line" className="border-t border-line px-4 py-3 first:border-t-0">
      <p className="m-0 text-body [overflow-wrap:anywhere]">
        <span className="mr-2 font-semibold text-fg-dim">{DIGEST.kinds[line.kind]}</span>
        <Shown text={line.text} />
      </p>
      {line.was ? <p className="m-0 text-body text-fg-dim [overflow-wrap:anywhere]"><Shown text={DIGEST.was(line.was)} /></p> : null}
      {line.claim_id !== null ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {state === "open" ? (
            <>
              <Button size="xs" label={actName("undo", line)} busy={busy} onClick={() => act("undo")}>{DIGEST.undo}</Button>
              <Button size="xs" label={actName("wrong", line)} busy={busy} onClick={() => act("wrong")}>{DIGEST.wrong}</Button>
            </>
          ) : null}
          <span role="status" className="text-body text-fg-dim">
            {state === "changed" ? <Link to={PATH.memoryChanges} className={`text-brand no-underline hover:underline ${TAP}`}>{said}</Link> : said}
          </span>
          {trace ? <Button size="xs" ghost busy={busy} onClick={undoThat}>{DIGEST.undoThat}</Button> : null}
        </div>
      ) : null}
      {remains ? <p className="m-0 mt-1 text-meta text-fg-dim">{remains}</p> : null}
      {error ? <p role="alert" className="m-0 mt-1 text-body text-stop">{error}</p> : null}
    </li>
  );
}

export function DigestCard({ read, shown, close }: { read: Resource<Digest>; shown: Digest | null; close: () => void }) {
  if (!read.error && !shown) return null;
  return (
    <section aria-label={DIGEST.title} data-testid="digest" className="mt-6">
      <h2 className="m-0 mb-3 flex items-center gap-2 text-title font-semibold">
        {DIGEST.title}
        {shown ? (
          <button type="button" aria-label={DIGEST.close} onClick={close}
            className={`ml-auto grid size-8 cursor-pointer place-items-center rounded-sm border-0 bg-transparent text-fg-dimmer hover:bg-surface-2 hover:text-fg max-nav:size-11`}>
            <Icon name={ICON.close} size={ICON_NOTE} />
          </button>
        ) : null}
      </h2>
      {read.error ? <Failed error={read.error} retry={read.reload} read={READS.digest} /> : null}
      {shown ? (
        <>
          <ul className="card m-0 list-none overflow-hidden p-0">
            {shown.lines.map((line) => <Line key={line.id} line={line} reload={read.reload} />)}
          </ul>
          <p className="m-0 mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-body text-fg-dim">
            {shown.held > 0 ? <Link to={PATH.memoryHeld} className={`text-brand no-underline hover:underline ${TAP}`}>{DIGEST.held(shown.held)}</Link> : null}
            {shown.agreement ? <span>{DIGEST.last(shown.agreement.days, shown.agreement.learned, shown.agreement.wrong)}</span> : null}
            {shown.more > 0 ? <Link to={PATH.memoryChanges} className={`text-brand no-underline hover:underline ${TAP}`}>{DIGEST.more(shown.more)}</Link> : null}
          </p>
        </>
      ) : null}
    </section>
  );
}
