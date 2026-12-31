/* What History says that a read does not: the head, the tabs and their addresses, the status line, the rule a row names in a few
 * words, and the tags. A figure or a sentence that comes from a read is composed here from it, never invented.
 *
 * HISTORY IS THE ONE PAGE FOR EVERY LOG (the old Activity, Runs, Audit and the Vault's audit), kept at `/activity` so every address that ever pointed here still
 * does: the four logs are its first four tabs, and the three readings that are not logs (what you allowed, what it cost, the nightly check) follow them. */
import { cost } from "../../kernel/lib/format";
import { wireWords, plainWire } from "../../kernel/lib/words";
import type { Call } from "./callRows";
import type { Finding } from "./types";
import { titleOf, type Named } from "../../kernel/lib/pluginName";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { isInstallCard } from "../../kernel/shell/cardWords";

export const HEAD = { title: "Activity", sub: "What it did for you, and what you allowed." } as const;

/** The tabs, the four logs first. `to` is the tab's own address; the calls are also the address of their readings (`asked`, `refused`, one plugin's) and of nothing else,
 *  so an old link to a reading still lands on them. The chats and runs own `runs`, `errors` and one task's runs (`task/<name>`). */
export const TABS = [
  { id: "log", label: "Tool calls", to: "/activity" },
  { id: "runs", label: "Chats and runs", to: "/activity/runs" },
  { id: "audit", label: "Full record", to: "/activity/audit" },
  { id: "keys", label: "Keys", to: "/activity/keys" },
  { id: "permissions", label: "Permissions", to: "/activity/permissions" },
  { id: "usage", label: "Usage", to: "/activity/usage" },
  { id: "analyst", label: "Nightly check", to: "/activity/analyst" },
] as const;

const OWN_TABS = TABS.filter((tab) => tab.id !== "log").map((tab) => tab.to);
/** Whether an address is inside the tool calls: the index, a reading of it, one plugin's calls. */
export const inLog = (pathname: string): boolean =>
  !OWN_TABS.some((to) => pathname === to || pathname.startsWith(`${to}/`))
  && /^\/activity(\/(asked|refused|plugin\/.+))?\/?$/.test(pathname);
/** Whether an address is a chats-and-runs reading: every turn and run, the failed ones, or one task's. */
export const inRuns = (pathname: string): boolean => /^\/activity\/(runs|errors|task\/.+)\/?$/.test(pathname);

/** Addresses the old Activity answered, each now a tab of its own or the turns reading; none of them is the plain Log. */
export const WAS: Record<string, string> = {
  spends: "/activity/usage", spend: "/activity/usage", usage: "/activity/usage", tasks: "/activity/runs", decisions: "/activity",
  grants: "/activity/permissions", permission: "/activity/permissions",
};

/* ------------------------------------------------------------------------------ the status line */

export const STATUS = {
  idle: "Idle", working: (what: string): string => `Working: ${what}`, nothing: "Nothing has run yet",
  last: (what: string, at: string): string => `Last: ${what} at ${at}`, running: (n: number): string => `${n} running`,
  waiting: "waiting on you", calls: "calls allowed today", call: "call allowed today", refused: "refused", spent: "spent", watch: "Watch",
  /** What the figure counts: the calls of your chats and tasks the safety check let through, the same ones the list under Tool calls shows. The product's own background reads are not in it. */
  callsHint: "Tool calls from your chats and tasks that the safety check let through today: the ones listed under Tool calls. The product's own background reads are not counted.",
} as const;

/** "$0.41": what today's calls cost, by the one cost rule. */
export const spentWord = (usd: number): string => cost(usd, "priced") ?? "";
/** A count as the status line prints it, with its thousands. */
export const count = (n: number): string => n.toLocaleString("en-US");

/* ------------------------------------------------------------------------------ the Log */

export const LOG = {
  plugin: "Connector", allPlugins: "All connectors", outcome: "Outcome",
  segs: [{ key: "all", label: "All" }, { key: "asked", label: "Asked you" }, { key: "refused", label: "Refused, off or blocked" }],
  note: "Each row says what decided it. Tap one for where it ran and the log entry.",
  system: "Show background reads", systemHint: "The product's own reads and its jobs' calls: a record read, a sandbox starting, a state check.",
  systemHidden: (n: number): string => `${n} background ${n === 1 ? "read" : "reads"} hidden`,
  runsLead: "Every chat and task that ran, failures included, is under", runs: "Chats and runs", runsTo: "/activity/runs",
  /** What a window that cut rows off says: how much is shown, never an instruction about how much was read. */
  newest: (n: number, each: boolean): string => `Showing the latest ${n}${each ? " of each kind" : ""}`,
  /** The calls the console refused before the gateway saw them could not be read: what is listed is the gateway's record alone, so a count of refusals from it is not a whole one. */
  beforeGateUnread: (why: string): string => `The calls the console refused before they reached the gateway could not be read, so this list may be missing some: ${why}`,
  unsure: { title: "Nothing found, but not everything could be read.", hint: "The gateway has no call to list here. The calls the console refused before the gateway saw them could not be checked." },
  newestChanges: (n: number): string => `Showing the latest ${n} of your changes`,
  newestCards: (read: number, total: number, refused: boolean): string =>
    `Showing the latest ${read} of ${total} decisions, so an older call you decided may read as asked${refused ? ", and one you denied may be missing here" : ""}.`,
} as const;

/** The tag on a row, in the prototype's words. */
export function tagOf(call: Call): { words: string; tone: "signal" | "stop" | "neutral" } {
  if (call.kind === "refused") return { words: "Refused", tone: "stop" };
  if (call.kind === "off") return { words: "Off", tone: "stop" };
  if (call.tag.tone === "signal") return { words: "Asked", tone: "signal" };
  /* A card that closed unanswered says how, in the card's own word: expired, stopped, unverified. Only the owner's "no" is Denied. */
  if (call.tag.tone === "stop") return { words: call.tag.words === "denied" ? "Denied" : call.tag.words[0]!.toUpperCase() + call.tag.words.slice(1), tone: "stop" };
  if (call.kind === "asked") return call.tag.words === "asked" ? { words: "Asked", tone: "neutral" } : { words: "Approved", tone: "neutral" };
  return { words: "Allowed", tone: "neutral" };
}

/** What decided a call, as a closed set: the gateway's rule ids it knows, and the owner's own tap on a card. The Log says it as a chip (`ruleWords`) and the Full record as a clause of a sentence (`auditWords`),
 *  so neither reads the other's words. */
export type RuleKey = "switch-allow" | "switch-ask" | "switch-off" | "tap-task" | "tap-chat" | "tap-once" | "tap-always" | "tap-deny" | "host" | "folder";

/** Keyed on the gateway's rule ids and read with `Map.get`, never as a property. */
const RULES = new Map<string, (call: Call) => RuleKey>([
  ["allowed", () => "switch-allow"],
  ["plugin-ask", () => "switch-ask"],
  ["plugin-tool-off", () => "switch-off"],
  ["approved-by-owner", (call) => (call.scope === "run" ? "tap-task" : call.scope === "chat" || call.scope === "chat-prefix" ? "tap-chat" : "tap-once")],
  ["egress-not-allowlisted", () => "host"],
  ["path-outside-namespace", () => "folder"],
]);
/** What the owner's own tap on a card says of the rule: a call that stopped on a card was decided by the person, in the words of the tap. A card that closed unanswered says nothing of a rule. */
const TAPS: [string, RuleKey | null][] = [
  ["for this task", "tap-task"], ["for this chat", "tap-chat"], ["allowed once", "tap-once"], ["always allowed", "tap-always"], ["denied", "tap-deny"],
  ["expired", null], ["withdrawn", null], ["stopped", null],
];

/** What decided the call, or `null` for a rule this table does not know, whose sentence the sheet gives whole. */
export function ruleKey(call: Call): RuleKey | null {
  if (call.kind === "asked" && call.tag.tone !== "signal") {
    const tap = TAPS.find(([said]) => call.tag.words.includes(said));
    if (tap) return tap[1];
  }
  const rule = call.rule ?? "";
  return RULES.get(rule.slice(rule.lastIndexOf(":") + 1))?.(call) ?? null;
}

/** The verbs a tool's name starts or ends with, each with the way a person says it was done: `memory_search` is "searched memory", `write_file` "wrote file". */
const DID: Record<string, string> = {
  search: "searched", read: "read", write: "wrote", list: "listed", get: "got", create: "created", delete: "deleted", remove: "removed", send: "sent", fetch: "fetched",
  update: "updated", edit: "edited", draft: "drafted", move: "moved", copy: "copied", run: "ran", start: "started", stop: "stopped", open: "opened", save: "saved", add: "added",
};

/** A tool's name in words: "memory search" for `memory_search`, and for a plugin's `mcp__<plugin>__<tool>` the tool's. */
export const toolWords = (tool: string): string => wireWords(tool).toLowerCase().split(/\s+/).filter(Boolean).join(" ");

/** What a call did, in a few words: "searched memory" for `memory_search`, and the tool's own words ("system state") when its name holds no verb it knows. */
export function didWords(tool: string): string {
  const words = toolWords(tool).split(" ").filter(Boolean);
  const last = words[words.length - 1] ?? "";
  if (words.length > 1 && DID[words[0]!]) return [DID[words[0]!], ...words.slice(1)].join(" ");
  if (words.length > 1 && DID[last]) return [DID[last], ...words.slice(0, -1)].join(" ");
  return words.join(" ");
}

/** The deciding rule as a few plain words for a row's chip: "Allowed · searched memory", "You allowed it once". `null` for a rule this table does not know. */
export function ruleWords(call: Call): string | null {
  switch (ruleKey(call)) {
    case "switch-allow": return `Allowed · ${didWords(call.tool)}`;
    case "switch-ask": return `Asked first · ${toolWords(call.tool)}`;
    case "switch-off": return `Switched off · ${toolWords(call.tool)}`;
    case "tap-task": return "You allowed it for this task";
    case "tap-chat": return "You allowed it for this chat";
    case "tap-once": return "You allowed it once";
    case "tap-always": return "You set it to Allow";
    case "tap-deny": return "You said no";
    case "host": return "Blocked · its address is not on the list";
    case "folder": return "Blocked · outside its folder";
    default: return null;
  }
}

/* ------------------------------------------------------------------------------ the sheet */

export const SHEET = {
  verdict: "Verdict", rule: "Deciding rule", room: "Room", where: "Where", detail: "Detail", ledger: "Ledger",
  switches: "Connector switches", trace: "Open turn trace",
  here: "on this machine's network", left: "off this machine's network",
  chain: (prev: string): string => `previous entry ${prev.slice(0, 8)}…${prev.slice(-4)}`,
  genesis: "the first entry",
  close: "Close",
} as const;

/* What the Analyst tab says, and how its findings group. A finding keeps its own sentence; the groups are the closed tiers. */

export const ANALYST = {
  intro: "A read-only agent reads last night's logs and files what looks wrong. Criticals go to your phone.",
  runNow: "Run now", running: "Reading the day…", notStarted: "The analyst did not start", read: "the analyst's findings",
  never: "The analyst has not run yet. It runs nightly, or press Run now.", nothing: "The last run found nothing to report.",
  failed: (why: string | null): string => `The last run failed: ${why ?? "it did not finish"}. The findings below are from the last run that did.`,
  sev: (group: string): string => ({ critical: "Critical", warning: "Warning", note: "Note", model: "From the model" }[group] ?? "Note"),
  pushed: "pushed to your phone", unset: "not pushed, no phone address is set", pushFailed: "the push failed",
} as const;

/** What became of the push a critical earned, said only for the outcomes that tell the owner something. */
export const pushWords = (page: string | null): string | null =>
  page === "sent" ? ANALYST.pushed : page === "unset" ? ANALYST.unset : page?.startsWith("failed") ? ANALYST.pushFailed : null;

const ORDER = [["critical", "Critical"], ["warning", "Warning"], ["note", "Notes"], ["model", "The model's own"]] as const;

/** The findings by severity, empty groups left out: a rule's by its tier, the model's own (source B) together at the end, whatever their tier. */
export function groupsOf(findings: Finding[]): { key: string; title: string; items: Finding[] }[] {
  const keyOf = (f: Finding) => (f.source === "B" ? "model" : f.tier === "critical" || f.tier === "warning" ? f.tier : "note");
  return ORDER.map(([key, title]) => ({ key, title, items: findings.filter((f) => keyOf(f) === key) })).filter((g) => g.items.length);
}

/* What the Audit tab says: the chain's verdict, the three filters, and a call told as one sentence. */

export const AUDIT = {
  chainOk: "Record checked, nothing altered", chainBroken: (n: number): string => `Record altered: ${n} ${n === 1 ? "place" : "places"} no longer match`, chainNever: "Record not checked yet",
  /** The check runs once a day (`verify-chain`), so its verdict is as old as its last run: the card says when, how long ago, and that it is daily, so a day-old "verified" is not read as now. */
  checked: (at: string, age: string): string => `Last checked ${at}, ${age}. It runs once a day.`, neverChecked: "The scheduled check has not run yet.", breaks: "Where it no longer matches:",
  plugin: "Connector", verdict: "Verdict", who: "Who", allPlugins: "All connectors", export: "Export CSV", exportHint: "The calls as a file, without their arguments. A connector and a refusal narrow it.",
  nothing: "Nothing matches.", none: "Nothing has been recorded yet.",
  verdicts: [["all", "All verdicts"], ["Allowed", "Allowed"], ["Approved", "Approved"], ["Asked", "Asked"], ["Denied", "Denied"], ["Refused", "Refused"], ["Off", "Off"]],
  whos: [["all", "Everyone"], ["chat", "Chat agent"], ["task", "Tasks"], ["system", "The product"]],
  newest: (shown: number, total: number): string => `The newest ${shown} of ${total} calls.`,
  chainRead: "the audit chain",
} as const;

export type Who = "chat" | "task" | "system";
/** Who made the call: a task's run, the product's own read (a space's tile included), or the chat agent. */
export const whoOf = (call: Call): Who => (call.job ? "task" : call.system ? "system" : "chat");

/** What the owner's own tap adds to "You approved it": the scope it was given for. */
const TAPPED: Partial<Record<RuleKey, string>> = { "tap-task": " for this task", "tap-chat": " for this chat", "tap-once": ", once", "tap-always": " and set the tool to Allow" };
/** What a rule that is not the owner's tap says after the verdict. */
const CLAUSE: Partial<Record<RuleKey, string>> = { host: "its address is not on the list", folder: "it is outside its folder" };

/** The verdict as a clause of the sentence, with what decided it. `ruleWords` is a chip for the Log and the sheet ("Allowed · searched memory", "You said no"); here the owner's tap
 *  is the verdict already, a switch says why a call ran or asked, a tool that is Off needs no switch said after it, and any other rule follows a colon. */
function said(verdict: string, rule: RuleKey | null, words: string | null): string {
  if (!rule) return verdict;
  if (rule.startsWith("tap-")) return `${verdict}${TAPPED[rule] ?? ""}`;
  if (rule === "switch-off") return verdict;
  if (rule === "switch-allow" || rule === "switch-ask") return rule === "switch-ask" && verdict !== "It asked you" ? verdict : `${verdict}: its switch is set to ${rule === "switch-ask" ? "Ask" : "Allow"}`;
  return `${verdict}: ${CLAUSE[rule] ?? words ?? ""}`;
}

/** "The chat agent called list_tasks. Allowed: its switch is set to Allow": who, the verb, and the verdict in words with what decided it. */
export function sentenceOf(call: Call): { by: string; verb: string; verdict: string } {
  const tag = tagOf(call).words;
  const by = whoOf(call) === "task" ? `The task ${call.job}` : call.tile ? `The ${call.tile} space` : whoOf(call) === "system" ? "The product" : "The chat agent";
  const verb = tag === "Off" ? "was not offered" : "called";
  const verdict = ({ Allowed: "Allowed", Approved: "You approved it", Asked: "It asked you", Denied: "You denied it", Refused: "Refused", Off: "The tool is Off" } as Record<string, string>)[tag] ?? tag;
  return { by, verb, verdict: said(verdict, ruleKey(call), ruleWords(call)) };
}

/* What the Permissions tab says. */
export const PERMS = {
  title: "Permissions", intro: "Everything you've allowed, in one place. Revoke any of it.",
  forTask: "For this task", forChat: "This chat", chatEnds: "until Start clean, at most 7 days", once: "Once", used: "Used", revoke: "Revoke", aCall: "a call", notRevoked: "That was not revoked",
  endpointTag: "Model address", endpoint: (provider: string, host: string) => `${provider} may send your questions to ${host}`,
  endpointEnds: "until you revoke it", endpointDrops: "Drops its key and its approved address.",
  none: "Nothing is allowed right now. A card you allow for this task, or once, is listed here.",
  cards: [
    { title: "Per-tool switches", body: "Allow, Ask or Off on each connector", to: "/plugins" },
    { title: "When to ask me", body: "Send, upload and unattended rules", to: "/settings/privacy#levers" },
  ],
  reads: { grants: "your standing permissions", once: "what you allowed once", endpoints: "your model addresses" },
} as const;

/** "until 14:20", "until Jan 6, 14:20", or "until the task ends" for a grant with no end the gateway named. */
export function untilWords(until: number | null | undefined, now: number = Date.now()): string {
  if (!until) return "until the task ends";
  const at = new Date(until);
  const today = at.toDateString() === new Date(now).toDateString();
  const time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  return today ? `until ${time}` : `until ${at.toLocaleDateString(undefined, { month: "short", day: "numeric" })}, ${time}`;
}

/* The Runs reading in the words a person says. It started life as an engineer's log: `mcp__filesystem__write_file`, "refused by the gate" for a call that only
 * waited for the owner's card, and tile captions about what a screen "showed". Here a tool is its plugin and what it does ("Filesystem · write file"), a card's story is the
 * card's ("waiting on you", "you allowed it", "you denied it"), and the raw detail (the wire name, the status, the trace) sits behind each row's Details. */

/** "Filesystem · write file" for `mcp__filesystem__write_file`; a built-in tool is its name in words ("web fetch", "shell"). */
export function toolTitle(wire: string | null | undefined, plugins: readonly Named[], plugin?: string | null): string {
  if (!wire) return "a tool";
  const m = /^mcp__([^_].*?)__(.+)$/.exec(wire);
  const slug = m?.[1] ?? plugin ?? null;
  if (m) return `${plugins.find((p) => p.name === slug)?.title || titleOf(slug!)} · ${wireWords(wire)}`;
  return wireWords(wire);
}

/** What a tool call did, as the call's own record says it. A call the gate refused is "refused"; a paused one is the card's story, not this; one that only loaded its tool
 *  (`isLoaded`) ran nothing, as the chat's own inspector says it. */
export function toolVerdict(event: { allowed?: number | null; status?: string | null }): string {
  if (isLoaded(event)) return "loaded, not run";
  if (event.allowed === 0) return "refused";
  if (event.allowed !== 0 && event.status === "error") return "failed";
  return event.allowed === 1 ? "ran" : "not recorded";
}

/** An install card's only no is its Cancel button: a denied one is cancelled, not a permission refused. */
export const cancelled = (row: { decision?: string | null; rule?: string | null }): boolean => row.decision === "denied" && isInstallCard(row);

/** What a card's row says of where it stands, from the owner's side. */
export function cardVerdict(row: { decided_at?: number | null; decision?: string | null; rule?: string | null }): string {
  if (row.decided_at == null) return "waiting on you";
  if (row.decision === "approved") return "you allowed it";
  if (row.decision === "expired") return "expired";
  return cancelled(row) ? "you cancelled it" : "you denied it";
}

/** A line of a call's own summary with any wire name in it said in words. */
export const summaryWords = (summary: string): string => plainWire(summary);

/** The kind column: what the owner would call the row. */
export const KIND_WORDS: Record<string, string> = { turn: "chat", job: "task", tool: "tool", card: "card" };

export type Raw = [label: string, value: string][];

/* What the Usage tab says. Figures come from the ledger; these are the labels around them. */
export const USAGE = {
  days: 14, week: 7,
  today: (cap: string): string => `today · cap ${cap}`, todayOnly: "today", last7: "last 7 days", cache: "prompt cache hits", median: "median per task",
  fortnight: "Spend, last 14 days", byModel: "By model, this week", perTask: "Cost per task",
  fortnightChart: (days: string[]): string => `Daily spend, oldest first: ${days.join(", ")}`,
  byAgent: "Who spent it, this week", noAgents: "Nothing has spent this week.", cached: (pct: number): string => `${pct}% cached`, thought: (n: number): string => `${n.toLocaleString("en-US")} thinking`, byPlugin: "By connector, this week", noPlugins: "No connector has been called this week.",
  pluginNote: "Tool results are fed back to the model, so a chatty connector costs tokens even when its calls are free. The token figure is an estimate.",
  noModels: "No model call was priced this week.", noTasks: "No task has run this week.",
  note: "Priced per call from the price book. A model on this machine says local. An endpoint you declared free, such as a router or a CLI bridge on your own plan, records no price: it says not priced and adds nothing to the totals.",
  stale: (age: number | null): string => `The price book is ${age === null ? "of unknown age" : `${Math.round(age)} days old`}, so these prices may be out of date.`,
  reads: { today: "today's cost", week: "this week's cost", cap: "the daily cap", days: "the last 14 days" },
} as const;
