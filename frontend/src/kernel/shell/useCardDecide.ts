/* AN APPROVAL CARD'S DECIDE: the tap, the hold, the POST and what each answer does to the card.
 *
 * A tap is held for four seconds before it is posted (`lib/decidehold.ts`): the card is recorded and gone at the tap and Undo inside the
 * time sends nothing. `always` and a password allow post at the tap with no hold: each is recorded only when the server says it landed,
 * because `always` can be answered by a warning and a password can be wrong. An approve resumes the turn on `/runs/{trace}/stream`, which
 * `onDecided` hands to the caller as the POST goes. A deny ends the run inside the same request (`close_denied_run`).
 */
import { useRef, useState } from "react";

import { api, ApiError } from "../lib/api";
import { holdDecide, isHeld, sendNow, type Outcome } from "../lib/decidehold";
import { answerLost, readBack } from "../lib/decideread";
import type { Named } from "../lib/pluginName";
import type { Approval, DecideResult } from "../lib/approvaltypes";
import { declined, notSaved, saidOf } from "../ui/feedback";
import { asksPassword, PRESENCE_CODES } from "../ui/PasswordStep";
import { DECIDE_BODY } from "./cardVerbs";
import { isHostCard } from "./cardWords";
import { DEAD_STATUSES, forget, heldWords, leftUnresolved, recordOf, remember, setDraftEdit, setNotice, whatOf,
  type DecisionRecord, type Verb } from "./decisionRecords";
import { mailOf, sameAmendment, snapshotOf, WHO } from "./mailfields";

/** Said while a tap whose answer never came is read back, and after, by what the read found. */
const CHECKING = "sent; no answer yet, checking that it landed";
const NOT_SENT = "(Nothing was recorded; the card is still waiting.)";
const UNREAD = "Sent, but no answer came back and the card could not be read. Reload to see whether it landed.";
const CLOSED_FIRST = "This card was closed before your tap landed.";
const STILL_PAUSED = "recorded; the run is still paused";

type Amended = Record<string, unknown>;

export function useCardDecide(row: Approval, { plugins = [], onDecided, onTap }: {
  plugins?: readonly Named[];
  onDecided?: (verb: Verb, answered: Promise<DecideResult>) => void;
  onTap?: (verb: Verb, outcome: Promise<Outcome>) => void;
}) {
  const [busy, setBusy] = useState<Verb | null>(null);
  // The warning an `always` tap was answered with: nothing is decided until the second tap, so the other verbs are held meanwhile.
  const [warning, setWarning] = useState<{ posture: string; reason: string } | null>(null);
  // The password step, open on the verb it would allow; `asked` is a card the server said asks though its `password_for` did not;
  // `lastPassword` is the one an `always` that answered a warning re-sends with its confirm.
  const [asking, setAsking] = useState<{ verb: Verb; amended?: Amended } | null>(null);
  const [asked, setAsked] = useState(false);
  const lastPassword = useRef<string | undefined>(undefined);
  /** Set by a tap, so the card can move focus to the record line that replaces its verbs. */
  const tapped = useRef(false);
  const needsPassword = (verb: Verb) => verb !== "deny" && (asked || asksPassword(row, verb));
  const mail = mailOf(row);
  const forgetTap = () => { if (row.trace_id) forget(row.trace_id, row.id); };

  /** The record a tap leaves: for an email, with the email it was about (and the owner's words, when the tap carried an edit). */
  const recordFor = (verb: Verb, at: number, amended?: Amended): DecisionRecord => ({
    id: row.id, verb, at, landed: Date.now(), what: whatOf(row, plugins), ...(isHostCard(row) ? { stands: true as const } : {}),
    ...(mail && verb !== "always" ? { mail: snapshotOf(mail, row.tool ?? "", amended?.body as string | undefined) } : {}) });

  function decide(verb: Verb, confirm = false, amended?: Amended, password?: string) {
    // A second tap on a card already held, or whose post is on its way in any copy of the card, decides nothing.
    if (isHeld(row.id)) return;
    if (password === undefined && confirm && verb === "always") password = lastPassword.current;
    // A high-stakes verb with no password yet opens the field and decides nothing.
    if (password === undefined && needsPassword(verb)) {
      setNotice(row.id, null);
      setAsking({ verb, ...(amended ? { amended } : {}) });
      return;
    }
    lastPassword.current = password;
    tapped.current = true;
    setBusy(verb);
    setNotice(row.id, null);
    setWarning(null);
    const at = Date.now();
    const waits = verb === "always" || password !== undefined;
    // Recorded, and the card gone, at the tap: the next render has no buttons, so no tap can land a second decision.
    if (row.trace_id && !waits) remember(row.trace_id, recordFor(verb, at, amended));
    if (waits) { sendNow(row.id, post(verb, confirm, at, amended, row.content_sha256, false, password)); return; }
    // Held, not sent. An edited approve is held like any other: the words and the fingerprint seen are taken at the tap.
    const sha = row.content_sha256;
    const outcome = holdDecide({
      id: row.id, at, words: heldWords(verb, row),
      what: mail ? `${WHO[mail.kind]} to ${mail.to}${amended ? " (edited)" : ""}` : whatOf(row, plugins),
      post: ({ keepalive }) => post(verb, confirm, at, amended, sha, keepalive),
      back: () => { setBusy(null); forgetTap(); },
    });
    if (outcome) onTap?.(verb, outcome);
  }

  /** The POST itself, and what its answer does to the card. */
  function post(verb: Verb, confirm: boolean, at: number, amended?: Amended,
                sha = row.content_sha256, keepalive = false, password?: string): Promise<unknown> {
    const waits = verb === "always" || password !== undefined;
    // An edited approve is handed on only once the server took the edit: it can refuse it (`amendment_refused`).
    const confirms = waits || amended !== undefined;
    // The tap binds what this card showed: its fingerprint goes back with the decision, and an edit in the same body. A tap sent as the
    // page leaves goes with `keepalive`.
    const answered = api<DecideResult>(`/approvals/${row.id}/decide`,
      { method: "POST", ...(keepalive ? { keepalive: true } : {}),
        body: { ...DECIDE_BODY[verb],
                ...(confirm ? { confirm: true } : {}),
                ...(amended ? { amended_input: amended } : {}), ...(password !== undefined ? { password } : {}), content_sha256: sha } });
    if (!confirms) onDecided?.(verb, answered);
    // Settled when the tap's fate is known, not when the request is: the hold keeps the card's id (`isHeld`) until then.
    const settled = answered
      .then((out) => {
        setBusy(null);
        setAsking(null);
        if (out.decided !== false) lastPassword.current = undefined;
        if (confirms) {
          if (out.decided === false) {
            forgetTap();
            if (out.warning) setWarning({ posture: out.posture ?? "ask", reason: out.warning.reason });
            else setNotice(row.id, { failed: "Not saved: the card was not decided." });
            return;
          }
          if (waits && row.trace_id) remember(row.trace_id, recordFor(verb, at));
          onDecided?.(verb, answered);
        }
        setDraftEdit(row.id, null);
        // A 200 that did not land (withdrawn, a lost race, the turn process unreachable): the record stays and is corrected in place with
        // the server's sentence (`note`, else `output`; never `error`, the raw exception). An executed grant answers `resumed: false` on
        // success and keeps its record. A deny that `failed` stays tappable (`retry`).
        if (out.resumed === false && row.trace_id && DEAD_STATUSES.has(out.status || "")) {
          remember(row.trace_id, { ...recordFor(verb, at, amended), dead: (out.note ?? out.output) || STILL_PAUSED,
                                   ...(verb === "deny" && out.status === "failed" ? { retry: true } : {}) });
        }
      })
      .catch((error: unknown) => {
        setBusy(null);
        // A sheet the owner cancelled is the owner's answer: "Not saved: <the act>", and the field is not opened again.
        if (declined(error)) { forgetTap(); setAsking(null); setNotice(row.id, { failed: notSaved(error) }); return; }
        // The password, asked for or wrong: nothing was decided, the field stays open with the server's sentence.
        if (error instanceof ApiError && PRESENCE_CODES.has(error.code ?? "")) {
          forgetTap();
          lastPassword.current = undefined;
          if (error.code === "presence_required") setAsked(true);
          setAsking({ verb, ...(amended ? { amended } : {}) });
          setNotice(row.id, error.code === "presence_required" ? null : { failed: error.message });
          return;
        }
        if (error instanceof ApiError && error.code === "presence_unavailable") {
          forgetTap();
          setAsking(null);
          setNotice(row.id, { failed: error.message });
          return;
        }
        // Tapped before the run parked (`not_paused`) or the card changed since shown (`changed`): nothing was decided, so the record is
        // undone and the verbs come back with the server's sentence. An `unreadable` call is Deny only from then on.
        if (error instanceof ApiError && error.status === 409 && error.code === "not_paused") {
          forgetTap();
          setNotice(row.id, { note: error.message });
          return;
        }
        if (error instanceof ApiError && error.status === 409 && error.code === "unreadable") {
          forgetTap();
          setNotice(row.id, { failed: error.message, denyOnly: true });
          return;
        }
        if (error instanceof ApiError && error.status === 409 && error.code === "changed") {
          forgetTap();
          setNotice(row.id, { note: error.message });
          return;
        }
        // An already-withdrawn card: its reason replaces the record and the verbs do not come back. Not for `always`, whose other 409 is
        // the posture write's own refusal: the card is still pending.
        if (error instanceof ApiError && error.status === 409 && row.trace_id && (!waits || error.code === "expired")) {
          remember(row.trace_id, { ...recordFor(verb, at, amended), dead: error.message });
          return;
        }
        // An answer that never came says nothing about the card: the verbs stay away until it is read back (`lib/decideread.ts`), since
        // a second tap on a decided card is a second decision. An `always` met by a bare 409 (another tab decided first) is the same.
        const notPending = waits && error instanceof ApiError && error.status === 409 && !error.code;
        if (error instanceof Error && (notPending || answerLost(error))) {
          const mine = recordFor(verb, at, amended);
          if (row.trace_id) remember(row.trace_id, { ...mine, dead: CHECKING });
          return readBack(row.id).then((now) => {
            if (now.kind === "pending") {
              forgetTap();
              setNotice(row.id, { failed: `${confirms ? notSaved(error) : saidOf(error)} ${NOT_SENT}` });
              return;
            }
            // What landed, in the server's words: the tap's email stays only when the server took the same verb and the same words, and a
            // run that is still paused says so.
            const decided = now.kind === "decided" ? now.row : null;
            const landed = decided ? recordOf(decided) : null;
            const sameWay = decided !== null && landed !== null && (landed.verb === "deny") === (verb === "deny") && sameAmendment(decided, amended);
            if (row.trace_id) {
              remember(row.trace_id, landed
                ? { ...landed, ...(sameWay && mine.mail ? { mail: mine.mail, landed: mine.landed } : {}),
                    ...(decided?.run_status === "needs_approval" ? { dead: STILL_PAUSED } : {}) }
                : { ...mine, dead: decided ? CLOSED_FIRST : UNREAD });
              /* NEITHER THE TAP NOR THE CARD COULD BE READ: it stands as answered until the next read of the approvals says whether the card still waits (`decisionRecords.reconcile`). */
              if (!decided) leftUnresolved(row.id);
            }
            if (landed) setDraftEdit(row.id, null);
            if (confirms && landed) onDecided?.(verb, answered);
          });
        }
        // Anything else can be retried, so the verbs come back.
        setNotice(row.id, { failed: confirms ? notSaved(error) : saidOf(error) });
        forgetTap();
      });
    return settled;
  }

  return {
    busy, warning, asking, tapped, needsPassword, decide,
    /** Escape or Keep on the warning: nothing is decided and the password it would re-send is dropped. */
    keep: () => { lastPassword.current = undefined; setWarning(null); },
    clearWarning: () => setWarning(null),
    cancelAsking: () => setAsking(null),
  };
}
