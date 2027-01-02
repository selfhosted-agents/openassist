/* WHAT THE DRAFT CARD IS DRAWN FROM — and when it is not drawn at all.
 *
 * A mail tool's held call is drawn as the email (To, Subject, Body) instead of the guard's one text, but only while that is exactly the
 * call the tap signs. The fields come from `preview.arguments`: the raw arguments the gateway spooled with the held call, which the
 * card's `content_sha256` is computed over (`core/security/approval_card.py::card_view`). The card is drawn from them only when
 *   - the card's text is bound to its action (`preview_verified` is not false), and
 *   - the verified text (`preview.action`, which the guard minted a tag over) holds the recipient, the subject and the body's first
 *     line these fields say, so the two renderings are of one call.
 * Anything else, a call with no spooled arguments included, falls back to the generic card with the verified action in mono.
 * EVERY argument is shown, a blank one too: who else it goes to (Cc, Bcc, Reply-to) as rows straight under To, where the owner taps,
 * and the rest as rows above the body, in the gateway's order (`extraRank`). A card that drew three fields and hid a `bcc`, or put the
 * attachments under a body of three hundred lines, would not be the email that goes. */
import type { Approval } from "../lib/approvaltypes";

/** The card's region name, and its eyebrow on the generic card. */
export const HELD = "Held for your tap";

/** How long, in ms, a card whose fingerprint moved under an open editor decides nothing: long enough for a hand typing in the field to stop. */
export const MOVED_HOLD_MS = 800;

export type MailKind = "draft" | "send";

/** The plugin tools that write or send one email, by tool name (the wire name is `mcp__<plugin>__<tool>`). */
const MAIL_TOOLS = new Map<string, MailKind>([["draft_gmail_message", "draft"], ["send_gmail_message", "send"]]);

export type Mail = {
  kind: MailKind; to: string; subject: string; body: string;
  /** Who else it goes to, as the rows under To: Cc, Bcc, Reply-to, each as [label, value]. Never left for the foot of the card: they are
   *  part of who receives it, and are on screen where the owner taps. */
  recipients: [string, string][];
  /** The arguments the held call carries beyond these, each drawn as text, ABOVE the body in the order the gateway prints them (`extraRank`):
   *  who else it goes to, then reply-all, the attachments, the forwarded message, then the rest in key order. The body is last. */
  extras: [string, string][];
  /** The whole argument object: an edit puts the body back into it and sends all of it (`amended_input` is the whole call). */
  args: Record<string, unknown>;
  /** False when the body is not a string the editor can hold. */
  editable: boolean;
};

/** What a decided card keeps of the email, in this tab. */
export type MailSnapshot = Pick<Mail, "kind" | "to" | "subject" | "body" | "recipients" | "extras"> & { tool: string; edited: boolean };

export function mailKind(tool: string | null | undefined): MailKind | null {
  const rest = tool?.startsWith("mcp__") ? tool.slice(5) : "";
  const at = rest.indexOf("__");
  return at > 0 ? MAIL_TOOLS.get(rest.slice(at + 2)) ?? null : null;
}

/** One argument as the text a reader sees: a string as it is, a list of strings joined (the recipients), anything else as JSON. */
function shown(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value) && value.every((v) => typeof v === "string")) return value.join(", ");
  return value === null || value === undefined ? "" : JSON.stringify(value);
}

const REPLY_KEYS = ["reply_to_message_id", "in_reply_to"];

/** The arguments that name who else receives the email (or answers it), in the order they are drawn under To. A message id that a reply
 *  threads on (`reply_to_message_id`) is not one of them: it names no person. */
const RECIPIENT_ROWS: [RegExp, string][] = [[/^cc$/i, "Cc"], [/^bcc$/i, "Bcc"], [/^reply[-_]?to$/i, "Reply-to"]];
const recipientLabel = (key: string) => RECIPIENT_ROWS.find(([pattern]) => pattern.test(key))?.[1];

/** Where an argument of an email that is not To, Subject, Body, Cc, Bcc or Reply-to prints, as the gateway prints it (`namedRank` in
 *  `gateway/internal/digest/cardfit.go`): another recipient key first, then reply-all, the attachments and the forwarded message, then the rest.
 *  What adds recipients or travels with the message is never left to the end of a card; the body is last. */
function extraRank(key: string): number {
  switch (key.toLowerCase().replaceAll("-", "_")) {
    case "reply_all": return 1;
    case "attachments": case "attachment": case "include_forwarded_attachments": return 2;
    case "forward_message_id": return 3;
    default: return SEND_KEYS.includes(foldKey(key)) ? 0 : 4;
  }
}

/** `digest.SendKeys`: the recipient arguments, folded (`foldKey`), the one list the gateway's card, its audit line and its recipient rule read
 *  (`core/inference/toolsummary.py` `SEND_KEYS` too). A second one beside To (`bcc_recipients`, `bccRecipients`, `forward_to`) is drawn first of
 *  the extras, as the gateway prints it. A copy of `gateway/vocabulary/words.json`, held to it by
 *  `tests/contract/test_recipient_keys_lockstep.py`. */
export const SEND_KEYS = ["to", "recipient", "recipients", "channel", "chatid", "cc", "bcc", "replyto",
  "torecipients", "ccrecipients", "bccrecipients", "attendees", "attendee", "guests", "forwardto", "forward", "sendto",
  "toaddress", "toaddresses", "toemail", "toemails", "tolist", "emailto", "recipientemail", "recipientemails", "cclist", "bcclist",
  "recipientlist", "sharewith", "email", "phone", "phonenumber", "participants", "members"];

/** `digest.FoldKey`: lowercased one character at a time, as Go's `strings.ToLower` does (a dotted capital I is an i), `_` and `-` dropped. */
export const foldKey = (key: string) => Array.from(key, (ch) => ch.toLowerCase()[0]).join("").replace(/[_-]/g, "");

/** A number a double cannot hold keeps its digits: read as a double and written out again, a message id above 2^53 is another number, and the call that ran
 *  would not be the call the card showed. `JSON.rawJSON` writes the digits back as they came; a browser without it keeps the rounded number it always had. */
const keepDigits = (_key: string, value: unknown, context?: { source?: string }): unknown => {
  const raw = (JSON as unknown as { rawJSON?: (text: string) => unknown }).rawJSON;
  return raw && typeof value === "number" && !Number.isSafeInteger(value) && /^-?\d+$/.test(context?.source ?? "") ? raw(context!.source!) : value;
};

/** The held call as an email, or null when the generic card should draw it. */
export function mailOf(row: Approval): Mail | null {
  const kind = mailKind(row.tool);
  const raw = row.preview?.arguments;
  if (!kind || row.preview_verified === false || typeof raw !== "string") return null;
  let args: unknown;
  try { args = JSON.parse(raw, keepDigits); } catch { return null; }
  if (!args || typeof args !== "object" || Array.isArray(args)) return null;
  return mailFrom(kind, args as Record<string, unknown>, row.preview?.action ?? "");
}

/** An approval the owner edited, as the email that ran: the whole call its decision carries (`amended`), which has no preview to check text against. */
export function amendedMail(row: Approval): Mail | null {
  const kind = mailKind(row.tool);
  return kind && row.amended ? mailFrom(kind, row.amended, null) : null;
}

/** The email in these arguments. `action` is the guard's verified text, which must hold what the fields say; null when there is none to check. */
function mailFrom(kind: MailKind, a: Record<string, unknown>, action: string | null): Mail | null {
  const to = shown(a.to);
  if (!to.trim()) return null;
  const body = shown(a.body);
  const reply = REPLY_KEYS.some((k) => shown(a[k]).trim());
  const subject = shown(a.subject) || (reply ? "(Gmail sets it from the message this replies to)" : "(none)");
  const firstLine = body.split("\n").map((l) => l.trim()).find(Boolean)?.slice(0, 120) ?? "";
  if (action !== null && ![to, shown(a.subject), firstLine].every((v) => !v || action.includes(v))) return null;
  // EVERY OTHER ARGUMENT, a blank one too: the guard's text leaves out an empty or whitespace-only value, but it is still sent, and the
  // card draws it with a marker (`MailCard`'s `Val`) rather than pass over it.
  const others = Object.keys(a).filter((k) => !["to", "subject", "body"].includes(k)).sort()
    .map((k): [string, string] => [k, a[k] === null ? "null" : shown(a[k])]);
  const recipients = others.flatMap(([k, v]): [number, string, string][] => {
    const label = recipientLabel(k);
    return label ? [[RECIPIENT_ROWS.findIndex(([, l]) => l === label), label, v]] : [];
  }).sort((x, y) => x[0] - y[0]).map(([, label, v]): [string, string] => [label, v]);
  const extras = others.filter(([k]) => !recipientLabel(k)).sort(([x], [y]) => extraRank(x) - extraRank(y) || (x < y ? -1 : x > y ? 1 : 0));
  return { kind, to, subject, body, recipients, extras, args: a, editable: typeof a.body === "string" };
}

export const snapshotOf = (mail: Mail, tool: string, edited?: string): MailSnapshot => ({
  kind: mail.kind, to: mail.to, subject: mail.subject, body: edited ?? mail.body, recipients: mail.recipients, extras: mail.extras, tool,
  edited: edited !== undefined,
});

/** Whether the decision on `row` carries the edit this tab sent (`amended`; none for an approve as shown), compared as the email each would run. */
export function sameAmendment(row: Approval, amended?: Record<string, unknown>): boolean {
  const ran = (one: Approval) => { const m = amendedMail(one); return m && JSON.stringify(snapshotOf(m, "", m.body)); };
  return ran(row) === ran({ ...row, amended: amended ?? null });
}

/** What the tap sends for an edit: the call's whole arguments with the owner's body in place of the model's. */
export const amendedWith = (mail: Mail, body: string): Record<string, unknown> => ({ ...mail.args, body });

export const WHO: Record<MailKind, string> = { draft: "Draft email", send: "Send email" };
export const APPROVE: Record<MailKind, string> = { draft: "Approve draft", send: "Send" };
export const ASSURANCE: Record<MailKind, string> = {
  draft: "Approving saves a draft. Nothing is sent.", send: "Approving sends this email.",
};
