/* The one button a finding may carry (wall W5). The analyst reads and files; it has no write path and nothing here gives it one. A button is the OWNER'S TAP ON A PAGE THAT
 * ALREADY EXISTS, chosen by the rule that filed the finding from this closed table: a link, never a call that changes something. The model's own findings (source B) carry
 * none, because a destination must never come from model text, and the summary notes carry none, because there is nothing to act on.
 *
 * The prototype's buttons ("Keep blocked", "Apply cap") would write: a block stays whatever a button says, and a cap is a task's own amount, set on its page. They are not
 * drawn; "Review in Memory" is, for a finding about memory, where one exists. Every rule the analyst files is in this table or in `NOTES`
 * (`tests/jobs/test_analyst_actions.py` holds the table to the rules). */

export type FindingAction = { label: string; to: string };

/** Rule id -> where the owner goes to look. */
export const ACTIONS: Record<string, FindingAction> = {
  "chain-break": { label: "Open the audit chain", to: "/activity/audit" },
  "unknown-principal": { label: "See the calls", to: "/activity/audit" },
  "vault-actor": { label: "Open the Vault", to: "/vault" },
  "job-outside-window": { label: "Open Tasks", to: "/tasks" },
  "repeated-denials": { label: "See what was refused", to: "/activity/refused" },
  "connector-silent": { label: "Open Connectors", to: "/plugins" },
  "critic-overridden": { label: "See what you allowed", to: "/activity/asked" },
};

/** Rules whose finding is a summary of the day: nothing to open. */
export const NOTES: readonly string[] = ["all-clear", "day-summary", "calls-summary", "jobs-ran", "digest-truncated"];

/** The action for a finding, or none: a rule's own (source A) finding that the table names. */
export const actionOf = (finding: { rule: string; source: string }): FindingAction | null =>
  finding.source === "A" && Object.prototype.hasOwnProperty.call(ACTIONS, finding.rule) ? ACTIONS[finding.rule]! : null;
