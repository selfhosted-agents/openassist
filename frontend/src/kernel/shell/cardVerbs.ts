/* AN APPROVAL CARD'S VERBS: which buttons it draws, in order, and the decide body each one posts. The server lists the scopes a card
 * takes (`Approval.scopes`); this draws what it said and never offers a verb the decide route would refuse. */
import { pluginTitle, type Named } from "../lib/pluginName";
import type { Approval } from "../lib/approvaltypes";
import { isFetchedCode, isHostCard } from "./cardWords";
import type { Verb } from "./decisionRecords";
import { isGapMatch, isPrivate, privateOf, DENY_LABEL } from "./words";

/** The decide body of each verb. `chat` and `chat-prefix`: what each covers the sentinel works out at the spend (`policy/classgrants.go`);
 *  `each` is the unscoped one-call approve that starts a task and writes no grant. */
export const DECIDE_BODY: Record<Verb, Record<string, string>> = {
  once: { decision: "approve", scope: "once" },
  run: { decision: "approve", scope: "run" },
  mark: { decision: "approve", scope: "mark" },
  always: { decision: "approve", scope: "always" },
  chat: { decision: "approve", scope: "chat" },
  "chat-prefix": { decision: "approve", scope: "chat-prefix" },
  deny: { decision: "deny" },
  each: { decision: "approve" },
};

/** A card's verb as drawn; `approves` needs a card that can be approved, `more` folds it under "More". */
export type VerbButton = { verb: Verb; label: string; approves: boolean; hint?: string; key?: string; more?: boolean };

/** The host a fetch's bound call names, for "Allow {host} for this task" (display only: the grant is host-wide already). */
function hostOfCall(row: Approval): string {
  try {
    const args: unknown = JSON.parse(row.preview?.arguments || "");
    const url = args && typeof args === "object" ? (args as Record<string, unknown>).url : null;
    return typeof url === "string" ? new URL(url).hostname : "";
  } catch {
    return "";
  }
}

/** At most three buttons in sight, each saying what it covers: Allow once first; a wider yes the card does not lead with sits
 *  under "More". A row with no `scopes` keeps the old verbs and never gains `always`. A parked card and a gap card are one tap, once. */
export function verbsFor(row: Approval, plugins: readonly Named[] = []): VerbButton[] {
  const gap = isGapMatch(privateOf(row));
  const takes = (scope: "run" | "mark" | "always" | "chat" | "chat-prefix") => (row.parked || gap ? false : row.scopes ? row.scopes.includes(scope) : scope === "run");
  // Another space's plugin, read: one yes for its reads in this chat, until Start clean (`approval_kind.scopes_of`).
  if (row.rule === "SPACE:elsewhere" && takes("chat")) {
    return [
      { verb: "once", label: "Allow once", approves: true, key: "Y" },
      { verb: "chat", label: `Allow ${row.plugin ? pluginTitle(row.plugin, plugins) : "this connector"} reads in this chat`, approves: true, key: "T" },
      { verb: "deny", label: DENY_LABEL, approves: false, key: "N" },
    ];
  }
  const offer = row.chat_offer && takes("chat") ? row.chat_offer : null;
  const chatVerbs = (more: boolean): VerbButton[] => offer ? [
    { verb: "chat", label: `Allow ${offer.words} in this chat`, approves: true, ...(more ? { more } : { key: "T" }) },
    ...(takes("chat-prefix") && offer.prefixes.length
      ? [{ verb: "chat-prefix" as Verb, label: `Don't ask again for ${offer.prefixes.map((p) => `“${p}”`).join(", ")}`, approves: true, more: true }] : []),
  ] : [];
  // RUNNING FETCHED CODE leads with the task: Allow once admits one line, so an install would ask at every line after it.
  if (isFetchedCode(row) && takes("run")) {
    return [
      { verb: "run", label: "Allow for this task", approves: true, key: "T" },
      { verb: "once", label: "Allow once", approves: true, key: "Y" },
      { verb: "deny", label: DENY_LABEL, approves: false, key: "N" },
      ...chatVerbs(true),
    ];
  }
  // A card a mode controls offers the chat grants where the wire says (`chat_offer`); they take the task verb's place and key.
  if (offer) {
    const [chat, ...rest] = chatVerbs(false);
    return [{ verb: "once", label: "Allow once", approves: true, key: "Y" }, chat!, { verb: "deny", label: DENY_LABEL, approves: false, key: "N" }, ...rest];
  }
  // A shell line that can't be undone leads with Allow once; "for this task" is under More.
  const destructive = row.tool === "bash" && row.risk === "irreversible" && String(row.rule || "").endsWith("irreversible-needs-approval");
  const host = String(row.rule || "").endsWith("egress-unlisted-asks") ? hostOfCall(row) : "";
  return [
    { verb: "once", label: row.rule === "TASK:create" ? "Turn on" : row.rule === "TASK:run" ? "Start" : row.rule === "MODE:plan" ? "Approve plan" : isHostCard(row) ? "Allow this endpoint" : "Allow once",
      approves: true, key: "Y",
      // A model address stays allowed: every chat call to the model goes there, until it is revoked under Activity > Permissions or forgotten on Models.
      ...(isHostCard(row) ? { hint: "until you revoke it" } : {}) },
    // No task verb on an endpoint card (no run) or a plan card (approving the plan frees the rest).
    ...(!(takes("run") || takes("mark")) || isHostCard(row) || row.rule === "MODE:plan" ? [] : [{ verb: (takes("mark") ? "mark" : "run") as Verb,
      label: isPrivate(row) ? "For this task" : host ? `Allow ${host} for this task` : "Allow for this task",
      approves: true, ...(destructive ? { more: true } : { key: "T" }),
      // Only an Ask-mode tap ends with the turn; a run's or a background task's lasts longer, so those claim no reach.
      ...(row.rule === "MODE:ask" && !row.parent_trace_id ? { hint: "until the turn ends" } : {}) }]),
    { verb: "deny", label: DENY_LABEL, approves: false, key: "N" },
    ...(takes("always") ? [{ verb: "always" as Verb, label: "Always allow", approves: true, hint: "this tool", more: true }] : []),
  ];
}
