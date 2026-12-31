/* THE EMAIL ON A CARD, in its three states: held (To, Subject, Body, and the body's editor), and decided (the same fields and a tag).
 * Drawn only from `mailOf`'s fields, which stand for exactly the call the tap signs. Every value is drawn as text (`Shown`): a recipient
 * or a subject is the model's, and a character in it that acts is written out. The verbs live in `ApprovalCard`, beside the one
 * decide it owns; this file draws, and sends nothing. */
import { useId, useRef, type KeyboardEvent, type ReactNode, type RefObject } from "react";

import type { Approval } from "../lib/approvaltypes";
import { CONTINUES_WORDS, COVERED_WORDS, useBoxSeen } from "../lib/boxseen";
import { pieces } from "../lib/visible";
import { clock } from "../ui/clock";
import { Icon } from "../ui/Icon";
import { Kbd } from "../ui/Kbd";
import { Shown } from "../ui/Shown";
import { HELD_FRAME, HELD_RING } from "../ui/heldCard";
import { Pill } from "../ui/kit";
import { DENY_LABEL } from "./words";
import { amendedWith, APPROVE, ASSURANCE, HELD, WHO, type Mail, type MailKind, type MailSnapshot } from "./mailfields";

type Fields = Pick<Mail, "to" | "subject" | "body" | "recipients" | "extras">;

/** THE EMAIL'S BOX on a held card: every field from To to the body in one scroller of its own, measured (`useBoxSeen`), so that a long subject or a long Cc cannot push
 *  the attachments or the Bcc below a fold nothing measures. A card longer than its box says so outside it, and Send waits for the end of it. A decided card draws the
 *  fields whole.
 *
 *  ON THE CHAT SHEET the card is a column no taller than 45% of the window (`HELD_FRAME`), and the box is the part of it that gives: whatever the head, the reason and the verbs
 *  leave, never less than `5rem`. The verbs are then in the flow below the box and not over it, so no row of the box sits under them whatever the window's height (a constant
 *  for their height was measured in a browser and was short by 14px at 1366x768). On a page the box is a fixed `28rem`. */
const SHEET_BOX = "min-h-[5rem] flex-[1_1_auto] overflow-y-auto";
const PAGE_BOX = "max-h-[28rem] overflow-y-auto";

const LABEL = "m-0 text-body text-fg-dimmer";
const VALUE = "m-0 min-w-0 text-body text-fg [overflow-wrap:anywhere]";
/** An address is drawn in the mono typeface, as the call box draws a command: `l` and `I`, `rn` and `m`, `0` and `O` differ there. */
const ADDRESS = `${VALUE} font-mono`;

/** The plugin and the tool, quiet, beside the card's name: "google-workspace · draft_gmail_message". */
function toolName(tool: string | null | undefined): string {
  const rest = tool?.startsWith("mcp__") ? tool.slice(5) : tool ?? "";
  return rest.replace("__", " · ");
}

export function MailHead({ kind, tool, tag }: { kind: MailKind; tool: string | null | undefined; tag: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
      <Icon name={kind === "send" ? "upload" : "doc"} size={16} />
      <h3 className="m-0 text-body font-semibold text-fg">{WHO[kind]}</h3>
      {/* The title and the To row already say what this is; on a phone the plugin and tool names would take a row of the few the sheet has. */}
      <span className="hidden min-w-0 font-mono text-meta text-fg-dimmer [overflow-wrap:anywhere] sm:inline"><Shown text={toolName(tool)} /></span>
      <span className="ml-auto">{tag}</span>
    </div>
  );
}

/** A value as text, and a blank one (empty, or only whitespace the eye cannot see) as a marker: it is sent, and the card says so. */
function Val({ text }: { text: string }) {
  return text.trim() === "" ? <span className="text-fg-dimmer">(blank)</span> : <Shown text={text} />;
}

function Row({ label, id, children, mono, address }: { label: ReactNode; id: string; children: ReactNode; mono?: boolean; address?: boolean }) {
  return (
    <>
      <dt className={`${LABEL} ${mono ? "font-mono text-meta [overflow-wrap:anywhere]" : ""}`}>{label}</dt>
      <dd data-testid={id} className={`${address ? ADDRESS : VALUE} ${mono ? "font-mono text-meta" : ""}`}>{children}</dd>
    </>
  );
}

/** To, then who else it goes to (Cc, Bcc, Reply-to), Subject, whatever else the call carries, then Body last. Everything but the body is above it, in
 *  the gateway's order, so nothing that adds a recipient or travels with the message sits under a long body. `body` is the editor's text while it is
 *  open, in the body's place. `box` is set on a held card: the body's scroll box is then measured. */
export function MailFields({ fields, editor, box }: {
  fields: Fields; editor?: ReactNode; box?: { ref: RefObject<HTMLElement | null>; overflows: boolean; flat?: boolean };
}) {
  const id = useId();
  const list = (
    <dl data-testid="mail-fields" className="m-0 grid grid-cols-[4.5rem_minmax(0,1fr)] gap-x-2.5 gap-y-1.5">
      <dt className={LABEL}>To</dt><dd data-testid="mail-to" className={ADDRESS}><Val text={fields.to} /></dd>
      {fields.recipients.map(([label, value], i) => (
        <Row key={`${label}${i}`} label={label} id={`mail-${label.toLowerCase()}`} address><Val text={value} /></Row>
      ))}
      <dt className={LABEL}>Subject</dt><dd data-testid="mail-subject" className={VALUE}><Val text={fields.subject} /></dd>
      {fields.extras.map(([key, value], i) => (
        // The NAME is the call's too, and as untrusted as its value: written out, so an override in it cannot reorder the row.
        <Row key={`${key}${i}`} label={<Shown text={key} />} id="mail-extra" mono><Val text={value} /></Row>
      ))}
      <dt id={id} className={LABEL}>Body</dt>
      <dd aria-labelledby={id} className={VALUE}>
        {editor ?? (
          <div data-testid="mail-body" className="whitespace-pre-wrap rounded-sm bg-surface-2 px-3 py-2.5">
            {fields.body.trim() ? <Shown text={fields.body} lines /> : <span className="text-fg-dimmer">(blank)</span>}
          </div>
        )}
      </dd>
    </dl>
  );
  if (!box) return <div className="mt-2.5">{list}</div>;
  return (
    <div data-testid="mail-box" ref={(el) => { box.ref.current = el; }} tabIndex={box.overflows ? 0 : undefined} role="group" aria-label="The email"
      className={`mt-2.5 ${box.flat ? PAGE_BOX : SHEET_BOX}`}>
      {list}
    </div>
  );
}

/** The body, open for the owner's words. No key sends it: Save and approve is a tap, and Escape only closes the editor.
 *  A field cannot write a character out the way the card does (`Shown`), so a body that holds one that acts (a direction override, a
 *  zero-width mark, an escape) says so under the field, naming each as the card names it: the field keeps them, and the owner decides. */
export function MailEditor({ text, onText, onCancel, disabled, fieldRef }: {
  text: string; onText: (next: string) => void; onCancel: () => void; disabled: boolean; fieldRef?: RefObject<HTMLTextAreaElement | null>;
}) {
  const id = useId();
  const acting = [...new Set(pieces(text, true).filter((p) => p.escaped).map((p) => p.text))];
  return (
    <>
      <textarea aria-label="Email body" ref={fieldRef} value={text} disabled={disabled} autoFocus aria-describedby={acting.length ? id : undefined}
        rows={Math.min(16, Math.max(5, text.split("\n").length + 1))}
        onChange={(e) => onText(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onCancel(); } }}
        className="block w-full resize-y rounded-sm border border-line-ctl bg-surface px-3 py-2.5 font-sans text-body text-fg" />
      {acting.length ? (
        <p id={id} data-testid="mail-editor-acts" className="m-0 mt-1.5 text-meta text-fg-dim">
          This body holds characters that act, written out here as the card writes them: <span className="font-mono">{acting.join(" ")}</span>.
          The field keeps them as they are, so delete any you do not mean to send.
        </p>
      ) : null}
    </>
  );
}

/** A decision, kept in the thread where the card was asked: the fields as they were approved, and the tag. A fresh one (decided
 *  in this tab just now) settles into its height once (entry 12). */
export function DecidedMail({ mail, denied, at, fresh }: { mail: MailSnapshot; denied: boolean; at: number; fresh?: boolean }) {
  const tag = denied
    ? <Pill tone="stop">Denied · {clock(at)}</Pill>
    // NEUTRAL, NOT `here`: green means "stayed on your machine", and an approved email has left it. The check is the decision.
    : <Pill><Icon name="check" size={12} />{mail.edited ? "Edited and approved" : "Approved"} · {clock(at)}</Pill>;
  return (
    <article aria-label={WHO[mail.kind]} data-testid="mail-decided"
      className={`mt-3 max-w-[62ch] rounded-card bg-surface p-4 shadow-rest ${fresh ? "card-settle" : ""}`}>
      <MailHead kind={mail.kind} tool={mail.tool} tag={tag} />
      <MailFields fields={mail} />
    </article>
  );
}

/* THE FIRST VERB IS THE ACTION COLOUR (`--brand`), as the generic card's first verb is (`ApprovalCard.tsx`): amber marks only "waiting on you", which is
   this card's border and tag, never the button that answers it. `tests/mail-card.test.tsx` holds the two cards' first verbs to one set of classes. */
const PRIMARY = `inline-flex h-8 max-nav:h-11 items-center gap-1.5 rounded-sm border border-brand bg-brand px-2.5 text-ui font-semibold
  text-brand-ink cursor-pointer hover:enabled:border-brand-2 hover:enabled:bg-brand-2 active:enabled:scale-[0.98]
  [&_.kbd]:bg-transparent [&_.kbd]:text-current disabled:opacity-40 disabled:cursor-default max-nav:h-11`;
const PLAIN = `inline-flex h-8 items-center gap-1.5 rounded-sm border border-line-hi bg-transparent px-2.5 text-ui text-fg
  cursor-pointer hover:enabled:bg-surface-3 active:enabled:scale-[0.98] disabled:opacity-40 disabled:cursor-default max-nav:h-11`;

/** The body being edited, and the card's fingerprint when the edit was opened: an edit belongs to the card it was begun on. */
export type Edit = { text: string; sha: string | null | undefined };

/** THE HELD EMAIL, whole: the `section` `ApprovalCard` returns for a mail card. The verbs are the generic card's two that fit an
 *  email (Allow once, Deny), worded as the prototype words them, and an Edit between them when the body can be edited. While the
 *  editor is open the verbs are not on the card at all: they are replaced by Save and approve and Cancel in a container no page key
 *  looks in (`mail-edit-actions`, not `approval-verbs`), and `onKey` is not bound, so no key can decide the unedited draft behind an
 *  edit. Save and approve sends the owner's words through the one decide (`decide(verb, amended)`): the whole call with only the body replaced
 *  (`amendedWith`, here, not a server rule: `prepare_amendment` accepts any full object the owner authors and fingerprints it). */
export function MailSection({ row, mail, flat, busy, keys, onKey, decide, edit, setEdit, failed, note, box, approvable, whyNot, asking }: {
  row: Approval; mail: Mail; flat?: boolean; busy: string | null; keys: { once?: string; deny?: string };
  /** The password field, while a tap that asks for it is open: it stands where the verbs were, so the card has one Allow. */
  asking?: ReactNode;
  /** The body's box, measured by the card (`useBoxSeen`); `approvable` is false until the end of a body longer than its box has been reached. */
  box: { ref: RefObject<HTMLElement | null>; overflows: boolean; covered?: boolean; cover: RefObject<HTMLElement | null> }; approvable: boolean; whyNot?: string;
  onKey: (e: KeyboardEvent<HTMLElement>) => void;
  decide: (verb: "once" | "deny", amended?: Record<string, unknown>) => void;
  edit: Edit | null; setEdit: (next: Edit | null) => void; failed?: string; note?: string;
}) {
  // THE EDITOR'S FIELD SCROLLS ON ITS OWN (sixteen rows, then it scrolls), inside the box this card measures, and a tail of the body below its fold is unread: Save and approve
  // waits for the field's end as it waits for the box's. A field that fits needs nothing.
  const fieldRef = useRef<HTMLTextAreaElement | null>(null);
  const field = useBoxSeen(fieldRef, `${edit ? edit.text.length : "-"}:${row.id}`);
  const mayApprove = approvable && field.atEnd;
  // THE FOOT IS A BAND UNDER THE BOX, as the generic card's is: the box gives, the verbs stay in view and over nothing.
  const foot = flat ? "mt-3" : "-mx-4 -mb-3 mt-3 shrink-0 border-t border-line bg-surface-2 px-4 py-3";
  return (
    <section data-testid="approval-card" aria-label={HELD} tabIndex={-1} onKeyDown={onKey} style={flat ? undefined : HELD_RING}
      className={`outline-none ${flat ? "" : `${HELD_FRAME} px-4 py-3`}`}>
      <MailHead kind={mail.kind} tool={row.tool} tag={<Pill tone="signal">Waiting for you</Pill>} />
      <MailFields fields={mail} box={{ ...box, flat }} editor={edit ? (
        <MailEditor text={edit.text} fieldRef={fieldRef} disabled={busy !== null || !!asking} onText={(text) => setEdit({ ...edit, text })} onCancel={() => setEdit(null)} />
      ) : undefined} />
      {/* OUTSIDE THE SCROLLER, as the generic card's is: a body longer than its box is said to be, and Send waits for its end. */}
      {box.overflows ? (
        box.covered
          ? <p data-testid="approval-covered" role="note" className="m-0 mt-1.5 text-xs font-semibold text-signal">{COVERED_WORDS}</p>
          : <p data-testid="approval-continues" role="note" className="m-0 mt-1.5 text-xs font-semibold text-signal">{CONTINUES_WORDS}</p>
      ) : null}
      {row.reason && row.preview?.kind !== "grant" ? (
        <p data-testid="approval-reason" className="m-0 mt-2 text-meta text-fg-dim"><Shown text={row.reason} /></p>
      ) : null}
      {/* THE PASSWORD STEP COMES FIRST, the editor's too: Save and approve on a card whose Allow asks opens it, and what it sends is the
          body that was saved, which the field below it no longer changes. */}
      {asking ? (
        <div data-testid="approval-verbs" ref={(el) => { box.cover.current = el; }} className={foot}>{asking}</div>
      ) : edit ? (
        <div data-testid="mail-edit-actions" ref={(el) => { box.cover.current = el; }} className={`${foot} flex flex-wrap items-center gap-1.5`}>
          {/* SAVING SENDS THE WHOLE CALL, not only the body the owner wrote: what is in the box above it has to have been reached too. */}
          <button type="button" disabled={busy !== null || !mayApprove} title={mayApprove ? undefined : whyNot ?? "scroll the body to its end first: it is longer than its field"}
            onClick={() => decide("once", edit.text === mail.body ? undefined : amendedWith(mail, edit.text))}
            aria-busy={busy === "once" || undefined} className={PRIMARY}>Save and approve</button>
          <button type="button" disabled={busy !== null} onClick={() => setEdit(null)} className={PLAIN}>Cancel</button>
          <span className="ml-auto text-meta text-fg-dimmer">Editing the body</span>
        </div>
      ) : (
        <div data-testid="approval-verbs" ref={(el) => { box.cover.current = el; }} className={`${foot} flex flex-wrap items-center gap-1.5`}>
          <button type="button" disabled={busy !== null || !approvable} onClick={() => decide("once")} aria-keyshortcuts={keys.once}
            title={approvable ? undefined : whyNot} aria-busy={busy === "once" || undefined} className={PRIMARY}>
            {APPROVE[mail.kind]}{keys.once ? <> <Kbd>{keys.once}</Kbd></> : null}
          </button>
          {mail.editable ? (
            <button type="button" disabled={busy !== null} onClick={() => setEdit({ text: mail.body, sha: row.content_sha256 })}
              className={PLAIN}><Icon name="pen" size={14} />Edit</button>
          ) : null}
          <button type="button" disabled={busy !== null} onClick={() => decide("deny")} aria-keyshortcuts={keys.deny}
            aria-busy={busy === "deny" || undefined} className={PLAIN}>
            {DENY_LABEL}{keys.deny ? <> <Kbd>{keys.deny}</Kbd></> : null}
          </button>
          {/* The prototype hides a draft's hint on a phone (`.tc .tcf .hint`), where the sheet has no row to spare; a send's stays, since the button
              says "Send" and nothing else on the card says it goes now. */}
          <span className={`ml-auto text-meta text-fg-dimmer ${mail.kind === "draft" ? "max-nav:hidden" : ""}`}>{ASSURANCE[mail.kind]}</span>
        </div>
      )}
      {failed ? <p role="alert" className="m-0 mt-1.5 text-xs text-stop"><Shown text={failed} /></p> : null}
      {note ? <p role="status" data-testid="approval-transient-note" className="m-0 mt-1.5 text-xs text-fg-dim"><Shown text={note} /></p> : null}
    </section>
  );
}
