/* WHAT AN APPROVAL CARD SAYS AROUND ITS CALL: where it would run, what the box leaves out, the risk, why it held, whose task it is, and
 * the password line. Each is computed from the console's own fields, never the row's `reason`, which the agent's container can rewrite. */
import { backgroundOf } from "../lib/background";
import { pluginTitle, type Named } from "../lib/pluginName";
import { wireWords } from "../lib/words";
import type { Approval } from "../lib/approvaltypes";
import { asksPassword } from "../ui/PasswordStep";
import { exactAction } from "./cardEdit";
import type { Verb } from "./decisionRecords";
import { isPrivate } from "./words";
import { searchHost } from "./WallSays";

/** Said when the card's text is not bound to the action a tap would sign. */
export const UNBOUND =
  "This card's text does not match the action it would approve, so it can only be denied.";

/** An install, or an update whose pin grew its reach: decided on its own page, where the card holds what a tap signs. */
export function isInstallCard(row: Pick<Approval, "rule">): boolean {
  return row.rule === "PLUGIN:install" || row.rule === "PLUGIN:update";
}

/** A card that admits an endpoint: it belongs to no run, so "for this task" has nothing to scope. */
export function isHostCard(row: Approval): boolean {
  return row.rule === "PROVIDER:endpoint";
}

/** A shell line that runs what `fetch_source` downloaded (`gateway/internal/policy/fetched.go`): Allow once admits that line alone. */
export function isFetchedCode(row: Pick<Approval, "rule">): boolean {
  return String(row.rule || "").endsWith("runs-fetched-code-asks");
}

/** What a background task's held call would do, in the words after "wants to". */
function wantsTo(row: Approval): string {
  switch (row.tool) {
    case "web_search": return "search the web";
    case "web_fetch": return "read a web page";
    case "bash": return "run a command";
    case "memory_write": return "write a note";
    case "memory_read": return "read a note";
    case "memory_search": return "search your notes";
    default: return row.tool ? wireWords(row.tool) : "take an action";
  }
}

/** "Background · <title> wants to …" for a background task's card, or null. The title is the model's: a text node, never markup. */
export function backgroundLabel(row: Approval): string | null {
  if (!row.parent_trace_id) return null;
  return `${backgroundOf(row.run_title)} wants to ${wantsTo(row)}`;
}

/** What the box leaves out of the call, or null when it shows the call whole: a secret hidden (`«redacted»`) or a part cut short. A
 *  card says "exactly" only of text that is whole. */
function leftOut(row: Approval): string | null {
  const text = exactAction(row);
  const hidden = text.includes("«redacted»");
  const cut = /… \[cut: \d+ bytes in all\]|^\[SHORTENED CARD/m.test(text) || text.endsWith("…");
  if (!hidden && !cut) return null;
  return hidden && cut ? "secrets are hidden and long parts are cut above" : hidden ? "secrets are hidden above" : "long parts are cut above";
}

/** True when the box shows the call whole. */
export const showsWhole = (row: Approval): boolean => leftOut(row) === null;

/** Where the call would happen. */
export function whereLine(row: Approval, plugins: readonly Named[] = []): string {
  if (row.tool === "web_fetch") {
    return "fetched by the guard, from outside this machine, as the model wrote it. Nothing has been read.";
  }
  if (row.tool === "web_search") {
    const host = searchHost(exactAction(row));
    return `sends this search query to ${host || "the search host"}; the query leaves this `
      + "machine, nothing else goes with it.";
  }
  if (row.tool === "memory_write") {
    return "in the memory folder, as the model wrote it. Nothing has been written.";
  }
  if (isHostCard(row)) {
    return "every question sent to this endpoint, and the notes it needs, go to this host. Nothing reaches it until you allow it.";
  }
  const out = leftOut(row);
  if (isPrivate(row)) return out ? `as the model wrote it, but ${out}, so it is not every word. Nothing has been sent.` : "exactly as the model wrote it. Nothing has been sent.";
  if (row.rule === "TASK:create") return "Allowing it turns the task on, to run as the card says. Nothing has run.";
  if (row.rule === "TASK:run") return "Allowing it starts one run now. Nothing has run yet.";
  // A tool of the console's own is not run in a room: it files a thing on this console.
  if (row.tool === "create_standing_task") return "as the model wrote it. Nothing has been filed yet.";
  // A plugin's call runs sealed off where the plugin does; what the box leaves out is its own line (`leftOutLine`).
  const wire = /^mcp__([^_].*?)__.+/.exec(row.tool ?? "");
  return wire ? `Runs in ${pluginTitle(row.plugin || wire[1]!, plugins)}'s sandbox. Nothing has run yet.` : "Runs in the sandbox. Nothing has run yet.";
}

/** What the box leaves out, as a line of its own under Where, or null when it shows the call whole. */
export function leftOutLine(row: Approval): string | null {
  const out = leftOut(row);
  return out ? `${out.charAt(0).toUpperCase()}${out.slice(1)}, so the box is not every word.` : null;
}

const RISK_WORDS: Partial<Record<string, string>> = { irreversible: "Can't be undone", unread: "Runs code this machine can't read", "leaves-box": "Leaves this machine" };

/** The risk the guard named, as a line the card keeps in sight, or null. */
export function riskWords(row: Approval): string | null {
  const rule = String(row.rule || "");
  const parts = [RISK_WORDS[row.risk ?? ""] ?? "",
    rule.endsWith("egress-unlisted-asks") ? "a host not on your list" : "",
    rule.endsWith("effect-not-understood") ? "what it does is not known" : "",
    rule === "SPACE:elsewhere" ? "another space's connector" : ""].filter(Boolean);
  if (!parts.length) return null;
  const text = parts.join(" · ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Why it held, in a few words after the eyebrow: the risk and the rail that stopped it. */
export function heldBy(row: Approval): string {
  const rule = String(row.rule || "");
  // A task card is held because a task needs the owner's yes; a call the gateway could not read is not "contained" either.
  if (rule === "TASK:create") return "a task needs your yes to turn on";
  if (rule === "TASK:run") return "a task needs your yes to start";
  if (rule.endsWith("effect-not-understood")) return "effect unknown · asks first";
  const risk = row.risk === "leaves-box" ? "leaves this machine" : row.risk === "unread" ? "runs code this machine can't read"
    : row.risk === "irreversible" ? "can't be undone" : row.risk === "contained" ? "stays in the sandbox" : "";
  // `bash` is allowed, so a shell card says why THIS command asked, never that every one does, and the risk is not said twice.
  const undone = row.tool === "bash" && rule.endsWith("irreversible-needs-approval");
  const rail = rule === "MODE:ask" ? "Ask mode"
    : rule === "MODE:plan" ? "Plan mode" : rule === "SPACE:elsewhere" ? "another space's connector"
    : rule.endsWith("egress-unlisted-asks") ? "an unlisted host"
    : rule === "private-data" ? "private data"
    : undone ? (row.risk === "unread" ? "this machine can't read the code it runs, so it asks" : "this command can't be undone, so it asks")
    : "it needs your yes";
  return [undone && (row.risk === "irreversible" || row.risk === "unread") ? "" : risk, rail].filter(Boolean).join(" · ");
}

/** Why Allow once on this card asks for the password, in the words its risk line uses. */
function whyAsks(row: Approval): string {
  return row.risk === "unread" ? "this machine can't read the code it runs" : row.risk === "irreversible" ? "it can't be undone"
    : String(row.rule || "").endsWith("effect-not-understood") ? "this machine can't tell what it does" : isPrivate(row) ? "it carries your private data"
    : "a copied sign-in alone must not allow it";
}

/** The one line a card says when Allow once asks for the password, from the server's `password_for`, or null. "Allow for this
 *  task" is asked for once: on an Ask-mode card it frees the rest of the turn (`core/loop/mode._ask_granted`), else the same call repeats. */
export function passwordLine(row: Approval, verbs: readonly { verb: Verb }[]): string | null {
  if (!asksPassword(row, "once")) return null;
  const task = !verbs.some((v) => v.verb === "run") ? "" : row.rule === "MODE:ask" && !row.parent_trace_id
    ? " “Allow for this task” asks once, and the rest of this turn runs without these cards."
    : isFetchedCode(row) ? " “Allow for this task” asks once, and this task's lines may then run this download without asking."
    : " “Allow for this task” asks once, and this same call can then repeat in this task without asking.";
  return `Allowing this asks for your password: ${whyAsks(row)}.${task}`;
}
