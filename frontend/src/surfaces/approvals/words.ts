import type { Approval } from "../../kernel/lib/approvaltypes";
import { askTitle, KIND_WORDS } from "../../kernel/lib/askTitle";
import { cardHeadline } from "../../kernel/lib/cardframe";
import { clip } from "../../kernel/lib/format";
import { shortTool, type Named } from "../../kernel/lib/pluginName";
import { isInstallCard } from "../../kernel/shell/cardWords";
import { decidedAs, type PauseDecision } from "../../kernel/shell/decisionRecords";

/* What the Approvals page says, and the filters it keeps in the address. A filter is a word the server's queue takes (`plugin`, `kind`,
 * `conversation=none`) and the address carries them, so a refresh, a copied link and a plugin row's "1 waiting" land on the same cards. */
/** The page's line under its title: how many wait, "N of M" while a filter narrows them, "All clear" only when none is listed and none of
 *  all waits. `all` is a separate read that may be stale or short, so it is never taken to be fewer than the cards listed. */
export const waitingLine = (n: number, all: number = n): string => {
  const total = Math.max(n, all);
  return total === 0 ? "All clear" : n === total ? `${n} waiting on you` : `${n} of ${total} waiting on you`;
};

/** How long ago, by the minute: the list is read once and does not tick, so seconds would be wrong before they were read. */
export function waitedAgo(ms: number | null | undefined, now: number = Date.now()): string {
  if (!ms) return "—";
  const m = Math.max(0, Math.floor((now - ms) / 60_000));
  return m < 1 ? "just now" : m < 60 ? `${m}m ago` : m < 1440 ? `${Math.floor(m / 60)}h ago` : `${Math.floor(m / 1440)}d ago`;
}
/** The decisions read at a time. */
export const PAGE = 25;

/** An empty queue is one line and no more: the prototype's card, and Decided today under it draws only what was decided. */
export const EMPTY = { title: "Nothing waits on you." };
export const DECIDED = "Decided today";
/** The link on the Decided heading: every permission the owner has given, in one place, where each can be revoked. */
export const PERMISSIONS = { label: "Approved permissions", to: "/activity/permissions" } as const;
export const NOTHING_TODAY = "Nothing decided yet today.";
export const NO_CONVERSATION = "No conversation";
/** The link from a held email to the chat it came from, where it can be reworded; any other card opens its turn. */
export const OPEN = { draft: "Edit in chat", turn: "Open the turn" } as const;

/** What a decided card asked, in the words of the ask and not of the answer (the tag says what became of it): the server's sentence
 *  where it gave one, else by the card's kind, so a decided install is never titled by the word `plugin` that its tool column holds. */
/** A call's first row as a target: a row that is the call's arguments as JSON (a fetch card's `{"prompt": …, "url": …}`) is its address, path, query or command. */
function targetOf(first: string): string {
  if (!first.startsWith("{")) return first;
  try {
    const args = JSON.parse(first) as Record<string, unknown>;
    const named = ["url", "path", "file_path", "query", "command"].map((key) => args[key]).find((v) => typeof v === "string" && v.trim());
    return typeof named === "string" ? named : "";
  } catch {
    return first;
  }
}

export function decidedTitle(row: Approval, plugins: Named[]): string {
  /* A SHELL COMMAND THE SERVER COULD ONLY HEAD WITH ITS RULE'S OWN EXPLANATION (`sentence` is `plain`: no consequence tail is on file, and a claim about where a line writes is never read off it)
     is titled by the command: the record is of what the owner decided on, and the box under it holds the exact words. */
  const said = (row.sentence ?? "").trim();
  if (/^bash$/i.test(row.tool ?? "") && said && said === (row.plain ?? "").trim()) {
    const command = cardHeadline(row.preview?.action || row.input_digest, row.tool).trim();
    if (command) return `Runs ${clip(command, 90)}`;
  }
  /* A TITLE THAT IS ONLY A NAME SAYS NOTHING ("web_fetch · web_fetch", "Turn on a task"): the row names its target
     where the card held one, as the file-write rows do. */
  const title = askTitle(row, plugins);
  const target = targetOf(cardHeadline(row.preview?.action || row.input_digest, row.tool).trim());
  if (row.tool && title === shortTool(row.tool, row.plugin) && target && !target.startsWith(`${row.tool}(`)) return `${title}: ${clip(target, 90)}`;
  const task = row.kind === "task_create" && !row.task && row.trace_id?.startsWith("task-create:") ? row.trace_id.slice("task-create:".length) : "";
  if (task) return askTitle({ ...row, task }, plugins);
  return title;
}

/** The tag on a decided row: what became of the card. An install card's only no is its Cancel button, so a denied one is Cancelled and neutral: Denied is for a permission the owner refused. */
export function decidedTag(row: Approval): { words: string; stop: boolean } {
  const as = decidedAs({ decision: row.decision, decided_via: row.decided_via, scope: row.scope } as PauseDecision);
  if (!as) return { words: "Decided", stop: false };
  if (as.words === "denied" && isInstallCard(row)) return { words: "Cancelled", stop: false };
  if (as.tone === "stop") return { words: as.words === "denied" ? "Denied" : as.words[0]!.toUpperCase() + as.words.slice(1), stop: true };
  return { words: as.closed ? as.words[0]!.toUpperCase() + as.words.slice(1) : "Approved", stop: false };
}

/** How far an approval reached, after the tool: once, for this task (a `mark` tap on a private-data card is one), or set to Allow. A call that did not go ahead has no reach. */
export function decidedReach(row: Approval): string | null {
  /* A task's card turns it on or starts a run: "once" is a reach of a call's, and says nothing true of either. */
  if (row.decision !== "approved" || row.kind === "task_create" || row.kind === "task_run") return null;
  /* A model address stays allowed until it is revoked: it is no one call's. */
  if (row.kind === "endpoint") return "until you revoke it";
  return row.scope === "run" || row.scope === "mark" ? "for this task" : row.scope === "always" ? "set to Allow" : "once";
}

export { KIND_WORDS };
/** How long a card that focus has just moved to ignores Y, T and N, unless the owner takes a fresh action on it (Tab, an arrow key, a
 *  click). A quick second press of A is a reflex and not a reading: a hand repeats a key in 100 to 300 ms, and the card that arrived under
 *  it holds an action the owner has not read. Past about 600 ms a press is a decision; 800 leaves a margin that still does not feel held. */
export const READ_MS = 800;

export type Filters = { plugin: string; kind: string; none: boolean };

/** The filters an address holds. A kind the queue does not have is dropped, since the server refuses it. */
export function filtersOf(q: URLSearchParams): Filters {
  const kind = q.get("kind") ?? "";
  return { plugin: q.get("plugin") ?? "", kind: Object.prototype.hasOwnProperty.call(KIND_WORDS, kind) ? kind : "", none: q.get("conversation") === "none" };
}

function pairs(f: Filters): [string, string][] {
  return [["plugin", f.plugin], ["kind", f.kind], ["conversation", f.none ? "none" : ""]].filter(([, v]) => v) as [string, string][];
}

/** The read of the queue (`pending`) or of the decisions (`history`): `state` first, then the same filters. */
export const readOf = (f: Filters, state: "pending" | "history" | "paused"): string => new URLSearchParams([["state", state], ...pairs(f)]).toString();

/** The address of the page with these filters held: a refresh and a plugin row's "N waiting" land on the same cards. */
export const paramsOf = (f: Filters): URLSearchParams => new URLSearchParams(pairs(f));

export const narrowed = (f: Filters): boolean => pairs(f).length > 0;

/** The mark on a card that waited out the night, in the list's line for it; the card in front wears the amber tag in its own note (`ParkedNote`). */
export const PARKED_MARK = "parked";

/** The connectors the page's number counts that hold no card: installed, and waiting on a token or on a folder. Open goes to the connector's own page, where it is given. */
export const MISSING = {
  title: "Connectors waiting for you",
  token: "Installed, but it cannot start until you add its token.",
  folder: "Installed, but it can see no folder yet. Pick one.",
  open: "Open the connector",
} as const;

/** The plans held for the owner's yes (`GET /waiting/plans`): Open goes to the conversation, where Accept and Change are; Reject is answered from the row. */
export const PLANS = {
  title: "Plans waiting for you",
  line: "A plan is waiting for your yes. Nothing has run.",
  gone: "This plan can no longer be shown, so it cannot be accepted. Reject it to close it.",
  open: "Open the plan", openGone: "Open the conversation", reject: "Reject", rejecting: "Rejecting…",
  notRejected: (why: string): string => `Not rejected: ${why}`,
} as const;
