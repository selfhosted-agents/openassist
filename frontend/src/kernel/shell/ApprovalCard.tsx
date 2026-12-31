/* THE APPROVAL CARD IN THE THREAD: the held mark and "Waiting for you", the tool's name as the heading, the EXACT action in mono (never a
 * category), where it would happen, and the verbs its `scopes` list, Y T N while the card has focus. Allow once spends the tap on this
 * call; Allow for this task lets the same call repeat for the rest of THIS run; Always allow (a plugin tool's card only) also sets the tool
 * to Allow and may answer a warning first (`AllowWarning`); Deny refuses the call and ends the run.
 *
 * Every value is drawn as text (`Shown`). An approve verb waits until the end of the action box has been seen (`useBoxSeen`). A tap is held
 * for Undo and posted by `useCardDecide`; what a decided card leaves is `./decisionRecords`. A background task's card says whose it is
 * (`backgroundLabel`). The approvals screen keeps its own `DecisionCard`; this is the thread's smaller door.
 */
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { api } from "../lib/api";
import { useHeld, type Outcome } from "../lib/decidehold";
import { EXPIRED_WORDS, useExpiry } from "../lib/expiry";
import { useSingleKeys } from "../lib/singlekeys";
import { CONTINUES_WORDS, COVERED_TITLE, COVERED_WORDS, UNSEEN_WORDS, useBoxSeen } from "../lib/boxseen";
import { liftedScratchDir, plainOpener, splitContinues, withoutFrame, withoutScratchDir } from "../lib/cardframe";
import { WorkingFolder } from "../ui/WorkingFolder";
import { maskedLike } from "../lib/boxmask";
import { clock } from "../ui/clock";
import { AllowWarning } from "../ui/AllowWarning";
import { Icon } from "../ui/Icon";
import { HELD_FRAME, HELD_RING } from "../ui/heldCard";
import { Tag } from "../ui/Tag";
import { Mark } from "../ui/Mark";
import { Shown } from "../ui/Shown";
import { visible } from "../lib/visible";
import { unclearLine } from "../lib/askTitle";
import { beyondBox, cardHead } from "../lib/cardTitle";
import { shortTool } from "../lib/pluginName";
import type { Approval, DecideResult } from "../lib/approvaltypes";
import { ActionBox, CallFields, EditPairBox, LookalikeLine, useBodyLift } from "./CallBox";
import { CardDetails, CardLines, CriticFlag, ShortDetails } from "./CardDetails";
import { CardFoot } from "./CardFoot";
import { editPair, exactAction } from "./cardEdit";
import { verbsFor } from "./cardVerbs";
import { backgroundLabel, heldBy, isFetchedCode, isInstallCard, leftOutLine, passwordLine, riskWords, showsWhole, UNBOUND, whereLine } from "./cardWords";
import { DenyAgain, RecordWords, setDraftEdit, setNotice, useCardNotice, useDecisionRecords, useDraftEdit, DecisionRecords,
  type Verb } from "./decisionRecords";
import { MailSection, type Edit } from "./MailCard";
import { HELD, mailOf, MOVED_HOLD_MS } from "./mailfields";
import { ParkedNote } from "./ParkedNote";
import { PasswordStep } from "../ui/PasswordStep";
import { isPrivate, privateOf, privateTitle } from "./words";
import { PrivateBlocks } from "./PrivateBlocks";
import { useCardDecide } from "./useCardDecide";
import { flowOf, readOutside, WallSays } from "./WallSays";

/** Said where a compact card's verbs would be when its call is longer than its line: the full card has the box that scrolls. */
const CRAMPED_WORDS = "Too long for this line";
/** Said when the card moved under an open editor: the words were written for another card, and nothing was decided. */
const DROPPED = "This card changed while you were editing, so the edit was dropped. Nothing was decided.";

export function ApprovalCard({ row, onDecided, onTap, flat, compact, lead, onCramped, plugins = [] }: {
  row: Approval;
  /** The plugins' titles, so a card names "GitHub" and not its slug. */
  plugins?: readonly { name: string; title?: string | null }[];
  /** Drawn inside the caller's frame (the Approvals page's detail): no border of its own, and the verbs sit under the card's text. */
  flat?: boolean;
  /** A line on a strip (the Overview's chip): the caller's `lead`, the exact call in a box of one line (`chip`) or two (`row`), Allow once
   *  and Deny, and nothing else, and no verb while the call is longer than its box. Measured and held like the full card; a held or decided
   *  one draws nothing. A card with no compact shape (an email, a private-data call, an edit, one that asks the password, fetched code, which
   *  leads with the task) is drawn in full. */
  compact?: "chip" | "row";
  /** What a compact card says above the call (the caller draws any server's words through `Shown`). */
  lead?: ReactNode;
  /** Told whether a compact card's call is longer than its box, as measured: such a card offers no verb, so its caller offers the full card. */
  onCramped?: (cramped: boolean) => void;
  /** Told when the decide POST goes, after the hold; `answered` is that request. Never told of a tap that was undone. */
  onDecided?: (verb: Verb, answered: Promise<DecideResult>) => void;
  /** Told at the tap, while the decide is held; `outcome` settles when the hold ends. Not told of `always`, which is not held. */
  onTap?: (verb: Verb, outcome: Promise<Outcome>) => void;
}) {
  const { busy, warning, asking, tapped, needsPassword, decide, keep, clearWarning, cancelAsking } = useCardDecide(row, { plugins, onDecided, onTap });
  const [moreOpen, setMoreOpen] = useState(false);
  const bare = useSingleKeys();
  // A mail card's body open for editing is this card's only while the card is unchanged (`content_sha256`).
  const editing = useDraftEdit(row.id);
  const edit = editing && editing.sha === row.content_sha256 ? editing : null;
  // When the card moves under the editor, no key or tap decides it for `MOVED_HOLD_MS`: a letter meant for the field must not approve a
  // card the words were not written for. `stale` is derived in render so there is no gap before the effect runs.
  const [dropped, setDropped] = useState(false);
  const [holding, setHolding] = useState(false);
  const stale = editing !== null && edit === null;
  const standing = holding || stale;
  useEffect(() => {
    if (!editing || edit) return;
    setDraftEdit(row.id, null); setDropped(true); setHolding(true);
    setTimeout(() => setHolding(false), MOVED_HOLD_MS);
  }, [editing, edit, row.id]);
  // Tapped before its run parked (`409 not_paused`) is a transient note, not a failure: the buttons stay live.
  const notice = useCardNotice(row.id);
  const { failed, note: noted } = notice;
  // A call nobody can read (`Approval.unreadable`) is Deny only from its first draw, and says why.
  const denyOnly = notice.denyOnly || Boolean(row.unreadable);
  const note = noted ?? ((!failed && row.unreadable) || (dropped || stale ? DROPPED : undefined));
  const kept = useDecisionRecords(row.trace_id);
  const mine = kept.find((r) => r.id === row.id);
  const held = useHeld(row.id);
  // Withdrawn where it stands when it closes unanswered (`expiry.ts`): the server closes it then too.
  const expiry = useExpiry(row.expires_at);
  // After a tap the verbs are gone, so focus goes to the record line that took their place.
  const recordRef = useRef<HTMLParagraphElement | null>(null);
  useEffect(() => {
    if (tapped.current && recordRef.current) { tapped.current = false; recordRef.current.focus(); }
  });
  // WHAT THE ACTION BOX HOLDS, AND WHETHER ALL OF IT HAS BEEN SEEN: the box is measured as drawn, and an approve verb waits until
  // its end has been reached. An edit pair's whole call is behind a fold that must have been opened while the gateway says it continues.
  const action = exactAction(row);
  // One redaction for the card (`boxmask`): what its box hides, its fields and its password heading hide too.
  const mask = maskedLike(row);
  const pair = editPair(row);
  const { continues: saidSo, rest: framed } = splitContinues(action);
  const shownAction = plainOpener(withoutScratchDir(framed, row.tool, row.preview?.cwd), row,
    isPrivate(row) ? privateTitle(row) : cardHead(row, plugins).question);
  // The folder the box no longer says: one tap away under it, since the fingerprint a tap signs binds it.
  const workingFolder = liftedScratchDir(framed, row.tool, row.preview?.cwd);
  const boxRef = useRef<HTMLElement | null>(null);
  const verbsRef = useRef<HTMLElement | null>(null);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const [foldOpened, setFoldOpened] = useState(false);
  // The short card's Details as the owner set it; null is its default (open when the What line does not say the call whole).
  const [shownDetails, setShownDetails] = useState<boolean | null>(null);
  // A compact card's verbs sit beside its box, so they cover none of it.
  const box = useBoxSeen(boxRef, `${row.id}\n${row.content_sha256 ?? ""}\n${shownAction}`, compact ? undefined : verbsRef);
  useBodyLift({ body: bodyRef, box: boxRef, verbs: verbsRef }, box, Boolean(flat || compact));
  // The notice is about the box as drawn; the gateway's row counts only for the edit pair, whose fold holds the whole call.
  const continues = pair ? saidSo || box.overflows : box.overflows;
  // A COMPACT BOX THAT CANNOT HOLD ITS CALL OFFERS NO VERB: it neither scrolls nor grows, so its end could never be read there. Measured, not
  // guessed from the window; the verbs keep their room, so the box does not widen into a fit and back.
  // Only a card DRAWN compact can be cramped: one with no compact shape is drawn in full, with a box that scrolls.
  const compactShape = Boolean(compact) && !isPrivate(row) && !pair && !needsPassword("once") && !isFetchedCode(row);
  const cramped = compactShape && box.overflows;
  useLayoutEffect(() => { if (compact) onCramped?.(cramped); }, [compact, cramped, onCramped]);

  if ((mine || held) && !failed) {
    if (compact) return null;
    const dead = mine?.dead;
    return (
      <p ref={recordRef} tabIndex={-1} data-testid={dead ? "approval-dead" : "approval-record"}
        className={`${mine?.retry ? "m-0 mt-2 text-body tnum text-fg" : "m-0 mt-2 text-meta tnum text-fg-dimmer"} outline-none`}>
        {dead ? <Shown text={dead} /> : held ? held.words : mine ? <RecordWords record={mine} /> : null} · {clock((mine ?? held)!.at)}
        {mine?.retry && row.trace_id ? <DenyAgain traceId={row.trace_id} record={mine} /> : null}
      </p>
    );
  }
  if (row.decided_at) {
    if (compact) return null;
    return (
      <p data-testid="approval-record" className="m-0 mt-2 text-meta tnum text-fg-dimmer">
        <Shown text={row.decision === "approved" ? "allowed" : row.decision || "decided"} /> · {clock(row.decided_at)}
      </p>
    );
  }
  if (expiry.expired) {
    if (compact) return null;
    return <p data-testid="approval-expired" role="status" className="m-0 mt-2 text-meta tnum text-fg-dimmer">{EXPIRED_WORDS} · {clock(row.expires_at!)}</p>;
  }
  // AN INSTALL IS DECIDED ON ITS OWN PAGE AND NOWHERE ELSE: that page draws what a tap signs, so this card is its title and the way there,
  // with no verb. The link is by the card's own id: the row's trace is the agent container's to rewrite.
  if (isInstallCard(row)) {
    return (
      <section data-testid="approval-card" aria-label={HELD} tabIndex={-1} style={flat ? undefined : HELD_RING}
        className={`outline-none ${flat ? "" : `${HELD_FRAME} px-4 py-3`}`}>
        <p className="m-0 flex items-center gap-2.5">
          <Mark size={20} state="waiting" />
          <span className="min-w-0 flex-1 text-ui font-semibold text-fg [overflow-wrap:anywhere]" data-testid="approval-install"><Shown text={action} /></span>
          <Tag tone="signal">Waiting for you</Tag>
        </p>
        <Link to={`/plugins/install/${row.id}`}
          className="mt-2 inline-flex items-center gap-1 text-ui font-semibold text-brand no-underline hover:underline">
          {row.rule === "PLUGIN:update" ? "Open the update card" : "Open the install card"}<Icon name="chevron-right" size={12} />
        </Link>
      </section>
    );
  }
  // A card whose text is not bound to its action can only be denied: the words would not be the call a tap signs.
  const unbound = row.preview_verified === false;
  // THE SHORT CARD is drawn where the wire carries the Guard's line, for any call but a private-data card's or a note edit's. Its Details
  // hold the exact call closed only when the What line says that call whole; otherwise Details opens itself and Allow waits (invariant 4).
  const short = Boolean(row.recommendation) && !isPrivate(row) && !pair;
  const question = cardHead(row, plugins).question;
  const what = (row.sentence ?? "").trim() || question;
  const callRows = withoutFrame(shownAction).split("\n").map((r) => r.trim()).filter((r) => r && r !== question.replace(/\?$/, ""));
  const sayable = short && callRows.length === 1 && what.includes(callRows[0]!) && showsWhole(row);
  // A card with the server's four lines draws the exact call on its face, under the title; Details holds the rest.
  const faceCall = short && Boolean(row.lines);
  const detailsOpen = shownDetails ?? (faceCall ? false : !sayable);
  const unread = short && !faceCall && !sayable && !detailsOpen;
  const unseen = (pair ? saidSo && !foldOpened : false) || unread || !box.atEnd;
  const approvable = Boolean(action) && !unbound && !unseen && !cramped;
  const whyNot = unbound ? UNBOUND : !action ? "an action that cannot be shown cannot be allowed"
    : unread ? "open Details and read the exact call first" : unseen ? (continues || !box.covered ? UNSEEN_WORDS : COVERED_TITLE) : undefined;
  // WHY ALLOW WAITS, said in the foot beside the dimmed verbs on every width: a phone shows no hover title, and the body may hide it.
  const waits = unbound || !action ? null : unread ? { id: "approval-unread", words: "Open Details and read the exact call before you allow it." }
    : !unseen ? null : continues ? { id: "approval-continues", words: CONTINUES_WORDS } : box.covered ? { id: "approval-covered", words: COVERED_WORDS } : null;
  // A private-data card's blocks, only while the guard's tag covers them.
  const private_ = privateOf(row);
  const privateCard = isPrivate(row);
  // The chat's reads are why it waits: Start clean is offered in the foot.
  const cleanOffer = readOutside(row) && Boolean(row.session_id) && (short || !private_);
  // Whose card this is, unless the wall's From already says it. The title is the model's: a text node.
  const background = private_ || !flowOf(row) ? backgroundLabel(row) : null;
  const whose = background ? <p data-testid="approval-background" className="m-0 mb-1 text-body text-fg break-words"><Shown text={background} /></p> : null;
  const verbs = verbsFor(row, plugins).filter((v) => !denyOnly || v.verb === "deny").map((v) => ({ ...v, key: bare ? v.key : undefined }));
  const passwordSays = passwordLine(row, verbs);
  const held_ = busy !== null || warning !== null || standing;
  // THE KEYCAPS, while focus is inside the card: a plain lowercase press only, never from a field, on repeat, while a warning, an editor,
  // the password step or any dialog is open, or for a disabled verb. Escape is Keep on a warning.
  function onKey(e: KeyboardEvent<HTMLElement>) {
    if (warning && e.key === "Escape") { e.stopPropagation(); clearWarning(); return; }
    if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey || e.getModifierState("CapsLock") || e.nativeEvent.isComposing
      || e.repeat || held_ || cramped || edit !== null || asking || document.querySelector("[role='dialog']")) return;
    const t = e.target as HTMLElement;
    if (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
    const hit = verbs.find((v) => v.key && v.key.toLowerCase() === e.key.toLowerCase());
    if (!hit || (hit.approves && !approvable)) return;
    // Handled here: a plan card's window listener must not also see this Y or N.
    e.preventDefault();
    e.stopPropagation();
    decide(hit.verb);
  }
  const step = asking ? (
    <PasswordStep verbLabel={verbs.find((v) => v.verb === asking.verb)?.label ?? "Allow"} busy={busy !== null}
      act={mask(row.password_acts?.[asking.verb === "each" || asking.verb === "deny" ? "once" : asking.verb] ?? "") || null}
      error={failed ?? null} onCancel={() => { cancelAsking(); setNotice(row.id, null); }}
      onSubmit={(password) => decide(asking.verb, false, asking.amended, password)} />
  ) : null;
  // An email is drawn as the email when the card's text and its arguments are of one call (`mailOf`).
  const mail = mailOf(row);
  if (mail) {
    return (
      <MailSection row={row} mail={mail} flat={flat} busy={busy ?? (standing ? "hold" : null)} onKey={onKey}
        box={{ ref: boxRef, overflows: box.overflows || box.covered, covered: box.covered && !continues, cover: verbsRef }} approvable={approvable} whyNot={whyNot}
        keys={{ once: verbs.find((v) => v.verb === "once")?.key, deny: verbs.find((v) => v.verb === "deny")?.key }}
        decide={(verb, amended) => decide(verb, false, amended)} edit={edit}
        setEdit={(next: Edit | null) => { setDropped(false); setDraftEdit(row.id, next); if (!next) cancelAsking(); }}
        failed={asking ? undefined : failed} asking={step} note={note} />
    );
  }
  if (compactShape) {
    return (
      <section data-testid="approval-card" aria-label={HELD} tabIndex={-1} onKeyDown={onKey} className="flex min-w-0 flex-1 items-center gap-2.5 outline-none">
        <div className="min-w-0 flex-1">
          {lead}
          <ActionBox boxRef={boxRef} text={action} shown={shownAction} overflows={box.overflows} compact={compact} />
          {unbound ? <p role="alert" data-testid="approval-unbound" className="m-0 text-meta text-stop">{UNBOUND}</p> : null}
          {failed ? <p role="alert" className="m-0 text-meta text-stop"><Shown text={failed} /></p> : null}
          {note ? <p role="status" data-testid="approval-transient-note" className="m-0 text-meta text-fg-dim"><Shown text={note} /></p> : null}
        </div>
        <div className="relative flex-none">
          <div data-testid="approval-verbs" ref={(el) => { verbsRef.current = el; }} className="flex items-center gap-1.5"
            style={cramped ? { visibility: "hidden" } : undefined} aria-hidden={cramped || undefined} inert={cramped}>
            {verbs.filter((v) => v.verb === "once" || v.verb === "deny").map(({ verb, label, approves, key }, i) => (
              <button key={verb} type="button" onClick={() => decide(verb)}
                disabled={held_ || (approves && !approvable)}
                title={approves ? whyNot : undefined} aria-busy={busy === verb || undefined} aria-keyshortcuts={key}
                className={i === 0
                  ? "inline-flex h-7 cursor-pointer items-center rounded-sm border border-brand bg-brand px-2.5 text-meta font-semibold text-brand-ink hover:enabled:border-brand-2 hover:enabled:bg-brand-2 active:enabled:scale-[0.98] disabled:cursor-default disabled:opacity-40 max-nav:h-9"
                  : "inline-flex h-7 cursor-pointer items-center rounded-sm border border-line-hi bg-transparent px-2.5 text-meta font-semibold text-fg hover:enabled:bg-surface-3 active:enabled:scale-[0.98] disabled:cursor-default disabled:opacity-40 max-nav:h-9"}>
                {label}
              </button>
            ))}
          </div>
          {cramped ? <p data-testid="approval-cramped" className="absolute inset-0 m-0 flex items-center justify-end overflow-hidden whitespace-nowrap text-meta text-fg-dim">{CRAMPED_WORDS}</p> : null}
        </div>
      </section>
    );
  }
  // The first line: a question in the product's words with the tool's own name beside it, never a value of the call (`cardHead`).
  const head = privateCard ? { question: privateTitle(row), tool: row.tool ? shortTool(row.tool, row.plugin) : null, fields: [] } : cardHead(row, plugins);
  // The title is the What line as a question where the server wrote the four lines.
  const title = !privateCard && row.lines?.what ? `${row.lines.what}?` : head.question;
  const fields = beyondBox(head.fields.map((field) => ({ ...field, value: mask(field.value) })), shownAction);
  const callNode = <><CallFields fields={fields} /><ActionBox boxRef={boxRef} text={action} shown={shownAction} overflows={box.overflows} /></>;
  const unclear = unclearLine(row);
  const unclearNode = unclear ? <p data-testid="approval-unclear" className="m-0 mb-1 text-meta text-fg-dim">{unclear}</p> : null;
  const parked = row.parked ? <ParkedNote parked={row.parked} /> : null;
  const risk = riskWords(row);
  const leftOutSays = leftOutLine(row);
  return (
    <section data-testid="approval-card" aria-label={HELD} tabIndex={-1} onKeyDown={onKey}
      style={flat ? undefined : HELD_RING} className={`outline-none ${flat ? "flex flex-col" : HELD_FRAME}`}>
      {/* The card's own head, on the thread only: the Approvals page frames the card with the same facts above it. */}
      {flat ? (
        <h3 className="sr-only"><Shown text={head.tool ? `${title} ${head.tool}` : title} /></h3>
      ) : (
        <header className="flex shrink-0 items-start gap-2.5 border-b border-line px-4 py-3">
          <span className="mt-0.5 shrink-0"><Mark size={20} state="waiting" /></span>
          <div className="min-w-0 flex-1">
            <h3 data-testid="approval-title" className="m-0 text-ui font-semibold text-fg [overflow-wrap:anywhere]">
              <span data-testid={privateCard ? "private-title" : undefined}><Shown text={title} /></span>
              {head.tool ? <>{" "}<code data-testid="approval-tool-name" className="rounded-sm bg-surface-2 px-1.5 py-0.5 font-mono text-meta font-normal text-fg-dim"><Shown text={head.tool} /></code></> : null}
            </h3>
            <div className="mt-0.5 flex items-center gap-2">
              <span data-testid="approval-expires" className="flex-1 text-meta tnum text-fg-dimmer">{expiry.words}</span>
              <Tag tone="signal">Waiting for you</Tag>
            </div>
          </div>
        </header>
      )}
      <div data-testid="approval-body" ref={bodyRef} tabIndex={!flat && box.covered ? 0 : undefined} aria-label={!flat && box.covered ? "the card, to scroll" : undefined}
        className={`flex flex-1 flex-col ${flat ? "min-h-0" : "min-h-24 overflow-y-auto px-4 py-3"}`}>
        {short ? (<>
        {whose}
        {faceCall ? <div data-testid="approval-face-call">{callNode}</div> : null}
        <CardLines row={row} what={what} risk={risk ?? (row.risk === "contained" ? "Stays in the sandbox; no network" : heldBy(row))} />
        <LookalikeLine fields={head.fields} shown={shownAction} />
        {unclearNode}
        {parked}
        <ShortDetails row={row} open={detailsOpen} onOpenChange={setShownDetails} plugins={plugins}
          call={faceCall ? null : callNode}
          rule={<WallSays row={row} plugins={plugins} part="why" />}
          where={<><p className="m-0"><Shown text={whereLine(row, plugins)} /></p>
            {leftOutSays ? <p data-testid="approval-left-out" className="m-0"><Shown text={leftOutSays} /></p> : null}
            <WallSays row={row} plugins={plugins} part="flow" /><WorkingFolder path={workingFolder} /></>} />
        </>) : (<>
        {/* What the wall decided and why, first (`WallSays`); a private-data card's From, To and What leaves are its own. */}
        {private_ ? <PrivateBlocks block={private_} tool={row.tool} plugin={row.plugin} plugins={plugins} />
          : row.lines ? <CardLines row={row} what={row.lines.what} risk={null} /> : <WallSays row={row} plugins={plugins} />}
        {whose}
        <CallFields fields={fields} />
        <LookalikeLine fields={head.fields} shown={shownAction} />
        {risk && !(row.lines && !private_) ? <p data-testid="approval-risk" className="m-0 mb-1 text-meta font-medium text-signal"><Shown text={risk} /></p> : null}
        {unclearNode}
        {pair ? <EditPairBox boxRef={boxRef} pair={pair} shown={shownAction} overflows={box.overflows} onOpened={() => setFoldOpened(true)} /> : (<>
          {private_ || row.plain ? <p className="m-0 mt-2 text-meta text-fg-dimmer">The exact call</p> : null}
          <ActionBox boxRef={boxRef} text={action} shown={shownAction} overflows={box.overflows} />
        </>)}
        <p className="m-0 mt-1 text-meta text-fg-dim"><Shown text={whereLine(row, plugins)} /></p>
        {!privateCard && leftOutSays ? <p data-testid="approval-left-out" className="m-0 text-meta text-fg-dim"><Shown text={leftOutSays} /></p> : null}
        {parked}
        {/* A reviewer's flag stays in sight; its full note, the guard's reason and the tool's own name are under Details. */}
        <CriticFlag row={row} />
        <CardDetails row={row} heldBy={heldBy(row)} folder={workingFolder} />
        </>)}
        {unbound ? <p role="alert" data-testid="approval-unbound" className="m-0 mt-1 text-meta text-stop">{UNBOUND}</p> : null}
        {failed && !asking ? <p role="alert" className="m-0 mt-2 text-meta text-stop"><Shown text={failed} /></p> : null}
        {passwordSays ? <p data-testid="approval-password-line" className="m-0 mt-1 text-meta text-fg-dim">{passwordSays}</p> : null}
        {note ? <p role="status" data-testid="approval-transient-note" className="m-0 mt-2 text-meta text-fg-dim"><Shown text={note} /></p> : null}
      </div>
      <CardFoot verbsRef={verbsRef} verbs={verbs} held={held_} approvable={approvable} whyNot={whyNot} busy={busy} needsPassword={needsPassword}
        decide={decide} step={step} moreOpen={moreOpen} openMore={() => setMoreOpen(true)} flat={flat}
        cleanSession={cleanOffer ? row.session_id! : null} waits={waits} privateCard={privateCard} private_={private_} />
      {warning ? (
        <AllowWarning sheet tool={visible(row.tool ?? "this tool")} posture={warning.posture} reason={warning.reason}
          onConfirm={() => decide("always", true)} onKeep={keep} />
      ) : null}
    </section>
  );
}

/** The cards for a paused row the SERVER holds — a reload, or a pause decided nowhere yet —
 *  read from the queue for this trace. A live turn carries its own rows and never needs it.
 *
 *  `onDecided` is optional and, unlike `PausedForApproval`'s, carries no live turn to
 *  `resume()` — there is not one here to write a second leg into. Wired anyway (`Thread.tsx`)
 *  so a decision made from a RELOADED card still bumps the thread's own refetch rather than
 *  waiting on the ambient revision stream alone. */
export function HeldHere({ traceId, onDecided }: {
  traceId: string; onDecided?: (traceId: string, verb: Verb) => void;
}) {
  const [rows, setRows] = useState<Approval[] | null>(null);
  useEffect(() => {
    let live = true;
    api<Approval[]>("/approvals")
      .then((all) => { if (live) setRows(all.filter((r) => r.trace_id === traceId)); })
      .catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [traceId]);
  if (!rows?.length) return <DecisionRecords traceId={traceId} />;
  return <>{rows.map((row) => (
    <ApprovalCard key={row.id} row={row}
      onDecided={onDecided ? (verb) => onDecided(traceId, verb) : undefined} />
  ))}</>;
}
