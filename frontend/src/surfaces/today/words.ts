/* TODAY'S WORDS: every string and every number the page draws that is not a read's own.
 *
 * The census over this folder (`frontend/tests/today-census.test.ts`) fails on a literal string
 * or number anywhere else under `surfaces/today/`, so this is the one module where the page's
 * copy, its paths, its fixed counts and the arithmetic that turns a read into a sentence live.
 * A component takes a read, hands it to a function here, and draws what comes back.
 *
 * THE PAGE CLAIMS NOTHING A READ DOES NOT BACK. Its sentences are composed from counts, and a
 * count whose read failed is left out of the sentence, not guessed.
 */
import { cost } from "../../kernel/lib/format";
import { staysHere } from "../../kernel/lib/hostPlace";
import { askTitle, readableSentence } from "../../kernel/lib/askTitle";
import { needsAFolder } from "../../kernel/lib/needsyou";
import { backgroundOf, inChat } from "../../kernel/lib/background";
import { failedLine } from "../../kernel/lib/words";
import { plainReason, runOutcome, UNFINISHED, type OutcomeTone } from "../../kernel/lib/runOutcome";
import { pluginName, titleOf } from "../../kernel/lib/pluginName";
import { isPrivate, privateTitle } from "../../kernel/shell/words";
import { alertsWord } from "../../kernel/lib/spaces";
import { clock, dayGap } from "../../kernel/ui/clock";
import { plainText } from "../../kernel/ui/Markdown";
import type { AnalystFinding, AnalystRead, Approval, Brief, DigestAct, DigestKind, DigestLine, DigestState, Levers, MemoryChanges, NightRead, Plugin, RanRead, StripCard } from "./types";

/* ------------------------------------------------------------------ the page's fixed counts */

/** Cards drawn in Needs you before the rest wait behind "more in Approvals". */
export const INLINE_CARDS = 3;
/** A section's loading skeleton: two rows, and the quiet note's one line. */
export const SKELETON = { lines: 2, shape: "row" } as const;
export const NOTE_LINES = 1;

/** The tag on a row that waits on the owner: the one amber. */
export const TAG_TONE = "signal" as const;

export const ICON_ROW = 14;
export const ICON_NOTE = 14;
export const ICON = {
  next: "chevron-right", calm: "check", activity: "activity", approvals: "approvals", model: "spark", finding: "graph", brief: "tasks",
  nothing: "spark", spaces: "spaces", plugins: "plugins", goal: "target", idea: "bulb", result: "bot", close: "close",
} as const;
const SMALL_HOURS = 5;
const NOON = 12;
const EVENING = 18;
/** How many of a task's newest runs are read to find the night's. A task run so often since that the night is past them has its night's run read by its own trace (`runOf`). */
const NIGHT_RUNS = 50;
/** The status of a run that is not there. */
export const RUN_GONE = 404;
const MINUTE_MS = 60_000;
const HOUR_MIN = 60;
const DAY_HOURS = 24;
const TWO_DAYS_HOURS = 48;
/** The most audit lines the route sends; a day with more is said to be at least what was counted. */
const AUDIT_LINES = 1000;

/* ------------------------------------------------------------------------------ the reads */

export const READ = {
  approvals: "/approvals",
  /** What the system drafted overnight and the owner has not decided (`core/api/v1/proposals.py`); a draft is accepted or dismissed at `proposalVerb`. */
  proposals: "/proposals",
  proposalVerb: (id: number, verb: "accept" | "dismiss") => `/proposals/${id}/${verb}`,
  /** Cards the owner denied whose run is still paused (a Deny that could not carry the run on): the badge counts them, so Today does. */
  paused: "/approvals?state=paused",
  /** The runs held at their plan: no card, waiting on Accept, Change or Reject (`core/reads/waiting.py`). */
  plans: "/waiting/plans",
  /** What the night parked for the owner and what it refused, from the sentinel's files and ledger. */
  parked: "/parked",
  plugins: "/plugins",
  chain: "/models/chain",
  models: "/models",
  /** The owner's account: the name the greeting says. */
  account: "/account",
  /** The gateway's calls that ran since a moment (the owner's midnight): `total` is the count, and the lines say which reached a host. */
  ran: (since: number) => `/audit?since=${since}&decision=allow&limit=${AUDIT_LINES}`,
  /** The ledger over the hours since midnight, the window Activity's "today's cost" and the Models cap read. */
  ledger: (days: string) => `/ledger?days=${days}`,
  levers: "/settings",
  /** The changes the Changes feed lists since a moment, counted by the database. */
  changes: (since: number) => `/memory/changes/summary?since=${since}`,
  analyst: "/analyst/findings",
  /** What memory changed in the night, in the owner's zone, and the two acts a line takes (`core/api/v1/today.py`); an act's own undo is the claim verbs' trace revert. */
  digest: "/today/digest?tz=owner",
  digestAct: "/today/digest/act",
  revert: (trace: string) => `/memory/changes/${encodeURIComponent(trace)}/revert`,
  schedule: "/schedule",
  /** One task's newest runs, of which the night's is one (`slept`): what a morning card is drawn from. */
  runsOf: (job: string) => `/runs?job=${encodeURIComponent(job)}&limit=${NIGHT_RUNS}`,
  /** One run in full, for the night's run of a task whose newest runs no longer reach back to it. */
  runOf: (trace: string) => `/runs/${encodeURIComponent(trace)}`,
  /** The night "While you slept" covers, in the owner's zone, and every task's newest run that ended since `since` (`seenSince` below), each saying whether it was the night's. */
  /* `owner`: the night in the zone set in Settings › You, not this browser's. */
  slept: (since: number) => `/today/slept?tz=owner&since=${Math.floor(since)}`,
  spaces: "/spaces",
  /** Today's strip: the owner's open goals, then the ideas the nightly job filed. */
  strip: "/today/strip",
} as const;

/** The revisions the stream moves, each read again when its own does. */
export const REV = { approvals: "approvals", events: "events", ledger: "ledger", memory: "memory", runs: "runs", schedule: "schedule", sessions: "sessions", proposals: "proposals" } as const;

/** What each read is called when it fails: "Could not read <what>: <why>". */
export const READS = {
  approvals: "what is waiting on you", parked: "what your tasks kept for you", plugins: "your connectors", ran: "today's tool calls",
  spend: "today's spend", cap: "the day's cap", changes: "today's memory changes",
  digest: "what memory changed in the night", analyst: "the analyst's findings", briefs: "what your tasks said", spaces: "your spaces", strip: "your goals and ideas", skills: "the new skills",
} as const;

/** What a failed read of one task's night run says it was reading (`Failed read=`): "Could not read last night's run of <task>: <why>". */
export const nightRunOf = (task: string): string => `the latest run of ${task}`;

/** Where the page's links go. */
export const PATH = {
  chat: "/chat", approvals: "/approvals", activity: "/activity", models: "/models",
  memoryChanges: "/memory/changes", memoryHeld: "/memory/held", tasks: "/tasks",
  /** Where the analyst's findings are read in full; the Activity tab that will hold them re-points this. */
  analyst: "/advanced/agents/analyst",
  install: (card: number) => `/plugins/install/${card}`,
  /** A plugin that is installed and cannot start without a token opens its own page, where the token is asked for. */
  plugin: (name: string) => `/plugins/${encodeURIComponent(name)}`,
  pickFolder: (name: string) => `/plugins/${encodeURIComponent(name)}?pick=folder`,
  run: (trace: string) => `/chat/run/${encodeURIComponent(trace)}`,
  conversation: (id: string) => `/chat/${encodeURIComponent(id)}`,
  task: (name: string) => `/tasks/${encodeURIComponent(name)}`,
} as const;

/* ------------------------------------------------------------------------------ the new skills */

/** "Drafts to review": the skills drafted from tasks the owner keeps repeating and the working preferences the owner stated, each with two verbs. Nothing is added until Add it is tapped. */
export const NEW_SKILLS = {
  title: "Drafts to review", anchor: "new-skills", kind: "Skill", preference: "Preference",
  blurb: "It drafted a skill for each task you repeat, and a line for each way you said you want work done. Nothing changes until you add one.",
  add: "Add it", adding: "Adding", dismiss: "Not now", closing: "Closing",
  /** The name of the box that shows the whole skill as it would be added. */
  body: "The skill as it would be added",
  icon: "spark", iconSize: 16, tone: "signal",
  /** The two verbs a draft takes, and the method both are sent with. */
  verbs: { accept: "accept", dismiss: "dismiss" }, method: "POST",
} as const;
/** "Your skills": the learned skills the owner added from a draft above, each with its switch (`kernel/ui/SkillSwitches`). */
export const MY_SKILLS = {
  title: "Your skills", anchor: "your-skills", source: "authored",
  blurb: "Skills you added from a draft. Switch one off and the assistant stops being offered it.",
} as const;
/** The tag a draft's card wears: `Proposal.kind` is "preference" for a working preference the owner stated, and anything else is a skill. */
export const draftTag = (kind: string): string => (kind === "preference" ? NEW_SKILLS.preference : NEW_SKILLS.kind);
/** The sentence an accept answers with (`ProposalAccepted.says`); a dismiss answers none. */
export const saidOf = (answer: object): string | null => ("says" in answer && typeof answer.says === "string" ? answer.says : null);

/* ------------------------------------------------------------------------------ the head */

/** "Good evening, robin.": the hour's greeting ("Hello" in the small hours, before 05:00, which are not a morning yet), and the name the account signs in with where it is known (Welcome says "Ready, robin." by the same name). */
export function greeting(now: number, name?: string | null): string {
  const hour = new Date(now).getHours();
  const hello = hour < SMALL_HOURS ? "Hello" : hour < NOON ? "Good morning" : hour < EVENING ? "Good afternoon" : "Good evening";
  const who = (name ?? "").trim();
  return who ? `${hello}, ${who}.` : `${hello}.`;
}

export const dateLine = (now: number): string =>
  new Date(now).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });

const COUNT = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];
const word = (n: number): string => COUNT[n] ?? String(n);

/** "Three things need you: one since Monday, one from yesterday, one from today.": the count of what waits, then, for the cards the night parked (`parked`, the sentinel's own count, a part of
 *  `waiting`), the day each was parked on (`byDay`, one count a day, oldest first): "from" for today and yesterday, "since" for any day before. One day is said once ("both from today"), and a
 *  count that is not all of what waits is said first ("Five things need you. Three are parked: ..."). Nothing when its reads have not both answered. With nothing connected it is the clean start's line, unless something waits: the count is said then. */
export function lede(waiting: number | null, empty = false, parked = 0, days: { day: string; ago: number; n: number }[] = []): string {
  if (empty && !waiting) return EMPTY.lede;
  if (waiting === null) return "";
  if (waiting === 0) return "Nothing needs you.";
  const head = `${word(waiting)} ${waiting === 1 ? "thing needs" : "things need"} you`;
  if (parked <= 0) return `${head}.`;
  const from = ({ day, ago }: { day: string; ago: number }): string => (ago <= 1 ? `from ${day.toLowerCase()}` : `since ${day}`);
  const lead = parked === waiting ? "" : `. ${word(parked)} ${parked === 1 ? "is" : "are"} parked`;
  if (days.length === 0) return lead ? `${head}${lead}.` : `${head}.`;
  if (days.length === 1) return `${head}${lead}, ${parked === 1 ? "" : parked === 2 ? "both " : "all "}${days[0]!.ago <= 1 ? from(days[0]!) : `waiting ${from(days[0]!)}`}.`;
  return `${head}${lead}: ${days.map((d) => `${word(d.n).toLowerCase()} ${from(d)}`).join(", ")}.`;
}

/* ------------------------------------------------------------------------------ nothing connected */

/** The prototype's start-empty Today: what works with no plugin, as chips that start a real chat, and the two ways to connect something. */
export const EMPTY = {
  lede: "A clean start. Ask anything below.", title: "Nothing is connected, and that's fine", intro: "These work right now, with no connectors:",
  chips: ["Remember that I sign emails “Sam”", "Plan a weekend away", "Explain how compound interest works", "Search the web for the latest Python release notes"],
  space: { title: "Make a space", body: "From a template, with the connectors it needs", to: "/spaces/new" },
  plugins: { title: "Browse connectors", body: "Community MCP servers, sealed in their own sandboxes", to: "/plugins/marketplace" },
} as const;

/* ------------------------------------------------------------------------------ the ask box */

export const ASK = {
  label: "Message", placeholder: "Ask, or tell it what to do", send: "Send",
} as const;

/* ------------------------------------------------------------------------------ Needs you */

export const NEEDS = {
  title: "Needs you", all: "All approvals", waiting: "Waiting", token: "Needs token", paused: "Paused", plan: "Plan",
  /** The line under a plan held for the owner's yes, and under one that can no longer be drawn: Open it in the chat, where Accept, Change and Reject are. */
  planDetail: "A plan is waiting for your yes. Nothing has run.",
  planGone: "This plan can no longer be shown. Open it to reject it.",
  /** The line under a run left paused by a Deny that could not carry it on: nothing will run, and a second Deny (in Approvals) closes the run. */
  stuckDetail: "You denied this. The run is still paused until a second Deny closes it.",
  none: "No card is waiting and no connector is missing a token.",
  /** The cards the night parked are drawn above under Parked for you, and counted here: the count in the title is the lede's. */
  parkedAbove: (n: number): string => `${n === 1 ? "One more card is" : `${word(n)} more cards are`} waiting, above.`,
  onlyParkedAbove: (n: number): string => `${n === 1 ? "The card waiting is" : `The ${word(n).toLowerCase()} cards waiting are`} above.`,
  more: (n: number): string => `${n} more in Approvals`,
  unnamed: "A turn waiting for your answer",
  tokenDetail: "Installed, but its sandbox can't start without one",
  /** A plugin that reads folders and was given none: it can see nothing until one is picked. */
  folder: "Needs a folder", folderDetail: "Installed, but it can't see any folder yet. Pick one.",
} as const;

export const folderTitle = (plugin: Plugin): string => `${plugin.title || plugin.name} needs a folder`;

/** The plugins that read folders and were given none. */
export const needsFolder = (plugins: Plugin[]): Plugin[] => plugins.filter(needsAFolder);

export const tokenTitle = (plugin: Plugin): string => `${plugin.title || plugin.name} needs its token`;

/** The plugins whose room cannot start until the owner adds a token. */
export const needsToken = (plugins: Plugin[]): Plugin[] => plugins.filter((p) => p.state === "needs_secret");

/** What a card is asking, in the guard's own sentence, else the rule's, else the tool's name. A private-data card is titled by what it is, as the
 *  Approvals page titles it: the guard's sentence for its rule is a paragraph that points at the card ("shown above"), and a list row has no above. */
export const cardTitle = (row: Approval, plugins: Plugin[] = []): string =>
  isPrivate(row) ? privateTitle(row) : readableSentence(row, plugins, row.plain ?? "") || (row.tool || row.kind ? askTitle(row, plugins) : NEEDS.unnamed);

/** How long a card has waited, to the minute and no finer: the page does not tick, so a second would be stale at once. */
export function waited(since: number, now: number): string {
  const minutes = Math.max(0, Math.floor((now - since) / MINUTE_MS));
  if (minutes < 1) return "just now";
  if (minutes < HOUR_MIN) return `${minutes}m ago`;
  const hours = Math.floor(minutes / HOUR_MIN);
  return hours < TWO_DAYS_HOURS ? `${hours}h ago` : `${Math.floor(hours / DAY_HOURS)}d ago`;
}

/** "Google Workspace · 3m ago": who asked, and how long ago. A background task's card says so first ("Background · Write the file · Files · 3m ago"), so two cards for one
 *  file are told apart: the task's and the chat's own. */
export const cardDetail = (row: Approval, now: number, plugins: Plugin[]): string =>
  [row.parent_trace_id ? backgroundOf(row.run_title) : row.session_id ? inChat(row.chat_title) : "", row.plugin ? pluginName(row.plugin, plugins) : "",
   row.requested_at ? waited(row.requested_at, now) : ""]
    .filter(Boolean).join(" · ");

/** An install card is decided on its page, never from a list. */
export const cardPath = (row: Approval): string =>
  row.rule === "PLUGIN:install" ? PATH.install(row.id) : PATH.approvals;

/** The letter on a plugin's tile: its first letter, upper-cased. */
export const letter = (name: string): string => name.trim().charAt(0).toUpperCase();

/* ------------------------------------------------------------------------------ what memory changed */

/** WHAT I LEARNED, WHAT I LET GO: the night's memory changes, at most five lines, each with the two acts that take it back (`GET /today/digest`). A button's name carries its line's claim,
 *  clipped to `CLIP` characters, so a screen reader hears which line it acts on. */
export const DIGEST = {
  title: "What I learned, what I let go", close: "Hide this card",
  kinds: { learned: "Learned", updated: "Updated", let_go: "Let go", stopped: "Last night" } as Record<DigestKind, string>,
  undo: "Undo", wrong: "That's wrong", undoThat: "Undo that",
  /** What a line says once its act is done, in the state the server reads it in. */
  said: { undone: "Undone", wrong: "Marked wrong", restored: "Back in memory", changed: "Changed since: open in Memory" } as Partial<Record<DigestState, string>>,
  was: (text: string): string => `was ${text}`,
  held: (n: number): string => `${n} ${n === 1 ? "change waits" : "changes wait"} for your yes`,
  last: (days: number, learned: number, wrong: number): string => `Last ${days} days: ${learned} learned, ${wrong} marked wrong`,
  more: (n: number): string => `${n} more in Memory › Changes`,
} as const;

/** The most of a claim a button's name repeats. */
const CLIP = 40;

/** WHEN A NIGHT'S CARD IS READ AGAIN WITH NO EVENT TO SAY SO: the next night begins at the owner's 22:00, 24 hours on give or take the hour a clock change moves it, so the read is
 *  made `after` the night began and again every `every` until the night it names is a new one. */
export const DIGEST_ROLLOVER = { after: 23 * 3_600_000, every: 10 * 60_000 } as const;

/** "Undo: learned Theo starts at the library…": the act, the kind of line and its claim, cut at a word. */
export function actName(act: DigestAct, line: Pick<DigestLine, "kind" | "text">): string {
  const claim = line.text.length > CLIP ? `${line.text.slice(0, CLIP + 1).replace(/\s+\S*$/, "") || line.text.slice(0, CLIP)}…` : line.text;
  return `${act === "undo" ? DIGEST.undo : DIGEST.wrong}: ${DIGEST.kinds[line.kind].toLowerCase()} ${claim}`;
}

/** Which lines of which night this browser closed: the night's own start and the newest line it saw, so the next night's card draws and so does a line made later the same night.
 *  Kept in `localStorage` with every read and write in try/catch. */
export const CLOSED_KEY = "openassist.today.digest-closed";
export const closedKey = (night: { from_ms: number; newest?: string }): string => `${night.from_ms}:${night.newest ?? ""}`;
export function closedNight(): string | null {
  try { return window.localStorage.getItem(CLOSED_KEY) || null; } catch { return null; }
}
export function closeNight(key: string): void {
  try { window.localStorage.setItem(CLOSED_KEY, key); } catch { /* a browser that keeps nothing shows the card again */ }
}

/* ------------------------------------------------------------------------------ the quiet line */

export const QUIET = {
  activity: "Activity", dot: "·", join: " · ",
  leftTitle: "Calls that reached a host off this machine's network today, as Activity marks them: your chats and tasks, and the product's own background work, over the whole day. A call whose destination it did not record is not counted.",
  memory: "Memory changes", noMemory: "No memory changes",
  /** The day's limit, said on the spend figure's hover so the line itself stays short. */
  limit: (cap: string): string => `The day's limit is ${cap}.`,
} as const;

/** The calls that went to a host off this machine's network: the rule History's host chip uses, over the day's lines. */
export const leftNetwork = (lines: RanRead["lines"]): number =>
  (lines ?? []).filter((line) => {
    const host = line.host?.trim();
    return Boolean(host) && !staysHere(host as string);
  }).length;

/** "158 calls went out today (38 sites)", " to api.example.com" for one site, "158+" when the day had more calls than the route sent. Nothing for none: a call whose
 *  destination was not recorded may still have left, so none counted is not a claim that none did. It counts the product's own background calls, which History's list
 *  leaves out, and its hover (`QUIET.leftTitle`) says so: it is never the count of History's list or of a chat's receipt. */
export const leftLine = (left: number, atLeast: boolean, hosts: readonly string[] = []): string | null =>
  left === 0 ? null : `${left.toLocaleString("en-US")}${atLeast ? "+" : ""} ${left === 1 ? "call" : "calls"} went out today${
    hosts.length === 1 ? ` to ${hosts[0]}` : hosts.length > 1 ? ` (${hosts.length} sites)` : ""}`;

/** The hosts off this machine's network the day's calls went to, each once, in the order they were first reached. */
export const leftHosts = (lines: RanRead["lines"]): string[] =>
  [...new Set((lines ?? []).map((line) => line.host?.trim() ?? "").filter((host) => host && !staysHere(host)))];

/** "$0.02 spent": what today's calls cost on their endpoints. The one cost rule (`cost`): "$0.00" for nothing, "<$0.01" under a cent, never four places. */
export const spendLine = (spent: number): string => `${cost(spent, "priced") ?? ""} spent`;

/** The daily cap on endpoints that bill, from the settings the Models page edits it in. */
export const CAP_KEY = "caps.metered_budget_usd_per_day";
export function capOf(levers: Levers | null): number | null {
  const value = levers?.settings.find((row) => row.key === CAP_KEY)?.value;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** One thing the quiet line says; `title` is the hover sentence for a figure that counts less than its words might suggest. */
export type Fact = { text: string; title?: string };

/** The line's facts, in the order the prototype says them; one whose read has not answered is left out. */
export function quietFacts(ran: RanRead | null, spent: number | null, cap: number | null): Fact[] {
  const facts: Fact[] = [];
  if (ran) {
    if (ran.note) facts.push({ text: ran.note });
    const left = ran.note || (ran.total ?? 0) === 0 ? null : leftLine(leftNetwork(ran.lines), Boolean(ran.truncated), leftHosts(ran.lines));
    if (left) facts.push({ text: left, title: QUIET.leftTitle });
  }
  if (spent !== null && Number.isFinite(spent)) facts.push({ text: spendLine(spent), title: cap === null ? undefined : QUIET.limit(cost(cap, "priced") ?? "") });
  return facts;
}

/** "4 memory changes", "No memory changes", or the bare link when the read has not answered. */
export const changesLabel = (read: MemoryChanges | null): string =>
  read === null ? QUIET.memory : read.changes === 0 ? QUIET.noMemory
    : `${read.changes.toLocaleString("en-US")} memory ${read.changes === 1 ? "change" : "changes"}`;

/** Nothing is connected: no plugin is installed and no space exists, both reads answered. The prototype draws the empty Today then,
 *  and no quiet line, because a stack with nothing in it has nothing to sum up. */
export const nothingConnected = (plugins: Plugin[] | null, spaces: unknown[] | null): boolean =>
  plugins !== null && spaces !== null && plugins.length === 0 && spaces.length === 0;

/* ------------------------------------------------------------------------------ While you slept */

/** `title` only when every task run the section shows was the night's, else `unseen` (a daytime run and a Run now are results too). */
export const SLEPT = { title: "While you slept", unseen: "Since you last looked", held: "From your tasks", parked: "Parked for you", all: "Tasks" } as const;

/** BACKGROUND RESULTS: a task a chat handed off that ended since its chat was last on screen (`kernel/lib/backgroundResults.ts`), one row each, opening the
 *  chat with that task's report in view. Its tag is how it ended, in the word the chat's own row uses. */
export const RESULTS = {
  title: "Background results", untitled: "A background task",
  path: (session: string, trace: string): string => `/chat/${encodeURIComponent(session)}?helper=${encodeURIComponent(trace)}`,
  detail: (chat: string, ended: number | null, now: number): string =>
    [chat ? `In “${chat}”` : "In its chat", ended ? waited(ended, now) : ""].filter(Boolean).join(" · "),
  tag: (status: string): string => (status === "ok" || status === "done" ? "Done"
    : status === "cancelled" || status === "stopped" ? "Stopped" : "Did not finish"),
  tone: (status: string): "neutral" | "stop" => (status === "ok" || status === "done" ? "neutral" : "stop"),
} as const;
/** The morning card's words and the arithmetic that groups, caps and counts what the night parked live in the kernel, where Today, Tasks, the
 *  run page and Approvals read them alike; Today takes them from here. */
export { byDay, byTask, decidedToday, MORNING, MORNING_MAX, nightOf, waitingCount } from "../../kernel/lib/morning";

export const FINDING = {
  see: "See finding", seeMany: "See findings", more: (n: number): string => `${n} more`, fallback: "a critical finding",
  /** The push a critical earns (`analyst_findings.page`): said only for the outcomes that tell the owner something. */
  pushed: "pushed to your phone", unset: "not pushed, no phone address is set", failed: "the push failed",
  yesterday: "Yesterday", sep: " · ",
} as const;

/** What each critical rule means in a few words, as the prototype's card titles it. A rule this table does not know reads as a
 *  critical finding, whose own sentence is the body. Own keys only: a rule id is a server string. */
const HEADLINES = new Map([
  ["chain-break", "a log chain does not verify"],
  ["unknown-principal", "a decision came from an unknown source"],
  ["vault-actor", "the vault was read by something unexpected"],
]);
export const findingTitle = (rule: string): string => `Analyst: ${HEADLINES.get(rule) ?? FINDING.fallback}`;

/** The rule findings that earn a place on Today: criticals from the newest finished run, when that run began in the night "While you slept" covers (`core/reads/slept.py`): a run
 *  begun by hand in the afternoon is not what the night found. The model's own findings and the warnings and notes are read on the analyst's page. */
export function criticalFindings(read: AnalystRead | null, night: Pick<NightRead, "from_ms" | "to_ms"> | null): AnalystFinding[] {
  const run = read?.run;
  if (!read || !night || !run?.finished_ms || run.started_ms < night.from_ms || run.started_ms > night.to_ms) return [];
  return read.findings.filter((f) => f.tier === "critical" && f.source === "A");
}

const pushWords = (page: string | null): string | null =>
  page === "sent" ? FINDING.pushed : page === "unset" ? FINDING.unset : page?.startsWith("failed") ? FINDING.failed : null;

/** "02:31 · pushed to your phone": when the run finished (with the day, if not today) and what became of its push. */
export function findingWhen(at: number, page: string | null, now: number): string {
  const days = dayGap(now, at);
  const day = days <= 0 ? "" : days === 1 ? FINDING.yesterday : new Date(at).toLocaleDateString(undefined, { weekday: "short" });
  return [[day, clock(at)].filter(Boolean).join(" "), pushWords(page)].filter(Boolean).join(FINDING.sep);
}

/* ------------------------------------------------------------------------------ the morning brief */

export const BRIEF = {
  open: "Open", why: "See why", task: "Task", sep: " · ",
  nothing: "It ran and said nothing.",
  /** The task's other runs since the owner last looked, behind the task's page. */
  more: (n: number): string => `and ${n} earlier ${n === 1 ? "run" : "runs"}`,
  kind: "reminder", reminder: "Reminder", dismiss: "Dismiss", dismissOne: (title: string): string => `Dismiss ${title}`,
  /** A kept run that could not be read, whose task is not known yet. */
  earlier: "an earlier task",
} as const;
/** How much of a task's own output the card quotes before the brief opens in full. */
const BRIEF_CHARS = 240;
/** How much of it is read for that quote: an answer can be very long, and the card shows its start. */
const BRIEF_READ = 4_000;
/** What a failed run's card says of it: one sentence, as long as a line of the card holds twice. */
const BRIEF_FAILED_CHARS = 140;
/** A task's name as words; a name taken before is saved with a number after it (`write_the_file_2`) and said "Write the file (2)", as the Tasks page says it. */
export const briefTitle = (name: string): string => {
  const words = name.replace(/^(.*[a-z])_(\d{1,2})$/, "$1 ($2)").replace(/_/g, " ").trim();
  return words ? words[0]!.toUpperCase() + words.slice(1) : name;
};

/** The night's task runs, newest first: the server named the runs the clock made in the night (`GET /today/slept`) and the page read each, so there is no age to judge here. */
export function nightBriefs(briefs: Brief[] | null): Brief[] {
  return (briefs ?? []).filter((b) => b.run)
    .sort((a, b) => (b.run!.ended_ts ?? b.run!.started_ts ?? 0) - (a.run!.ended_ts ?? a.run!.started_ts ?? 0));
}

/** A failed task's way out, when the room named the plugin whose tools filled the window: "Open GitHub's tools". */
export const briefTools = (plugin: string): string => `Open ${titleOf(plugin)}\u2019s tools`;

export type BriefTag = { words: string; tone: OutcomeTone };
export { UNFINISHED };
/** The tag tone a failure or a refusal has (the card offers a way out on this tone). */
export const BRIEF_STOP = "stop" as const;
/** The card's tag: the word the Tasks list and a task's History say of the same run (`kernel/lib/runOutcome`), from the run's status, the console's code for why and how many tool calls it made. */
export function briefTag(run: Pick<NonNullable<Brief["run"]>, "status" | "code" | "tool_calls" | "parked_open">): BriefTag {
  const { word, tone } = runOutcome({ status: run.status, code: run.code, tool_calls: run.tool_calls, parked: run.parked_open ?? 0 });
  return { words: word, tone };
}

/** "Task · 07:00 · $0.011": what ran, when it finished and what it cost (nothing is said of a cost no read gave). */
export function briefSub(run: NonNullable<Brief["run"]>): string {
  const at = run.ended_ts ?? run.started_ts;
  return [BRIEF.task, at ? clock(at) : "", typeof run.cost === "number" && run.cost > 0 ? cost(run.cost, "priced") ?? "" : ""].filter(Boolean).join(BRIEF.sep);
}

/** The first of what the task said, cut at a word, or that it said nothing. A run that failed, was refused or did not finish says why first, in the console's sentence when the schedule
 *  gave it (`reason`), and its first sentence and no more: the account is on the run's page, one tap away, and the card's way on says so (`briefOpen`). */
export function briefSaid(run: Pick<NonNullable<Brief["run"]>, "status" | "code" | "plugin" | "tool_calls" | "output" | "reason">): string {
  const { output } = run;
  const tone = briefTag({ ...run, parked_open: 0 }).tone;
  if (run.status === UNFINISHED) return failedLine(run.reason || output, BRIEF_FAILED_CHARS) || BRIEF.nothing;
  /* THE TASKS LIST'S REASON FOR THE SAME RUN (`plainReason`, by the console's code), so the card and the row never give two reasons; the run's own sentence where the code has none. */
  if (tone === BRIEF_STOP) return plainReason(run.code, run.plugin) ?? (failedLine(run.reason || output, BRIEF_FAILED_CHARS) || BRIEF.nothing);
  const text = String(output ?? "").slice(0, BRIEF_READ).split("\n").map((line) => plainText(line)).filter(Boolean).join(" ");   // the card draws no Markdown, so its marks would read as written
  if (!text) return BRIEF.nothing;
  return text.length <= BRIEF_CHARS ? text : `${text.slice(0, text.lastIndexOf(" ", BRIEF_CHARS) > 0 ? text.lastIndexOf(" ", BRIEF_CHARS) : BRIEF_CHARS)}…`;
}

/* ------------------------------------------------------------------------------ spaces */

export const SPACES = {
  title: "Spaces", all: "All spaces", to: "/spaces", alert: alertsWord,
  line: (plugins: number | null, chats: number): string =>
    `${plugins === null ? "" : `${plugins} ${plugins === 1 ? "connector" : "connectors"} · `}${chats} ${chats === 1 ? "chat" : "chats"}`,
  one: (name: string): string => `/spaces/${encodeURIComponent(name)}`,
} as const;

/** A task is on Today when it is the owner's, switched on, and lists Today among the places it delivers to. */
export const deliversToday = (job: { authored?: boolean; enabled?: boolean; deliver?: string[] }): boolean =>
  Boolean(job.authored && job.enabled && job.deliver?.includes("today"));

/** The strip of goals and ideas, as the prototype words it. A goal says how many chats work toward it and when one last did; an idea says why. A
 *  goal shows no progress bar: nothing yet records a plan's step as done, and a bar would be a guess. */
/** Which of the two a card is. */
export const isGoal = (card: StripCard): card is Extract<StripCard, { kind: "goal" }> => card.kind === "goal";

/** What a goal card calls itself: the chat's own name, which is its first message. A first message can name a tool (`read_text_file`, `mcp__github__search`) or a path
 *  (`/mnt/docs/notes.md`), and the card does not print either: a tool is said in words ("read text file"), a plugin's prefix is dropped and a path is its file's name, so the card
 *  still says what the chat was about. A title the owner wrote in words is printed as written, and a title with nothing left once those are dealt with is "A chat's request". */
const CODE_LIKE = /(^|\s)\/[\w.-]+\/[\w./-]+|\b[a-z0-9]+(?:_[a-z0-9]+)+\b|\bmcp__/i;
export const goalTitle = (title: string): string => {
  if (!CODE_LIKE.test(title)) return title;
  const said = title.replace(/\bmcp__[a-z0-9-]+__/gi, "").replace(/(^|\s)(?:\/[\w.-]+)*\/([\w.-]+)/g, "$1$2").replace(/_/g, " ").replace(/\s+/g, " ").trim();
  return said ? said.charAt(0).toUpperCase() + said.slice(1) : "A chat's request";
};

export const STRIP = {
  label: "Goals and ideas",
  /** The glyph before a card's kind is a little smaller than a row's. */
  glyph: 13,
  goal: "Goal",
  idea: "Idea",
  goalLine: (chats: number, workedMs: number | null | undefined, now: number): string => {
    const age = workedMs ? Math.max(0, now - workedMs) : null;
    const when = age === null ? "" : age < 3_600_000 ? "worked on just now" : age < 86_400_000 ? `worked on ${Math.floor(age / 3_600_000)}h ago`
      : `worked on ${Math.floor(age / 86_400_000)}d ago`;
    return [chats === 1 ? "1 chat" : `${chats} chats`, when].filter(Boolean).join(" · ");
  },
} as const;

/* ------------------------------------------------------------------------------ what this browser has seen */

/* WHEN THIS BROWSER LAST HAD TODAY OPEN: Today shows the task results the owner has not seen since, not only the night's. The mark is this
 * browser's (`localStorage`, every read and write in try/catch): a browser that has none, or cannot keep one, looks back `FIRST_LOOK_MS`. It is read once
 * when Today opens and written when Today is left (the page unmounts, or the tab is hidden or closed), so a run that ends while the owner reads Today
 * is still drawn, and a reopen shows only what ended since. A timestamp, never the owner's data. */

export const SEEN_KEY = "openassist.today.seen-at";
/** The page events that mean Today is being left: the mark is written on them, and when the page unmounts. */
export const LEAVING = { hide: "pagehide", visibility: "visibilitychange", hidden: "hidden" } as const;
/** How far back Today looks with no mark: a day. */
export const FIRST_LOOK_MS = 24 * 3_600_000;

/** The moment the unseen runs are read from: the last mark, or a day before `now`. A mark in the future or not a number is no mark. */
export function seenSince(now: number): number {
  let mark = NaN;
  try { mark = Number(window.localStorage.getItem(SEEN_KEY)); } catch { /* storage that cannot be read holds no mark */ }
  return Number.isFinite(mark) && mark > 0 && mark <= now ? mark : now - FIRST_LOOK_MS;
}

/** Leave the mark: everything that ended before `now` has been on screen. */
export function markSeen(now: number): void {
  try { window.localStorage.setItem(SEEN_KEY, String(now)); } catch { /* a browser that keeps nothing looks back a day next time */ }
}

/* WHAT STAYS ON TODAY UNTIL IT IS DISMISSED: a reminder, and a task that failed or did not finish. This browser keeps each one's trace with how it ended, saved once (`{}` while that could not be read), or
 * `DISMISSED` while the server still lists it. One a task at most, and a deleted task's go (`readNight`), so the list cannot grow. Traces only, never the owner's words. */
export const HELD_KEY = "openassist.today.held";
export const DISMISSED = "dismissed";
export type Ended = { status?: string; code?: string | null };
type Held = Record<string, Ended | typeof DISMISSED>;
const STAYS = new Set(["failed", "unfinished"]);
export const stays = (brief: Brief): boolean => Boolean(brief.reminder) || STAYS.has(runOutcome({ status: brief.run?.status, code: brief.run?.code }).bar);
export function heldRuns(): Held {
  try { return (JSON.parse(window.localStorage.getItem(HELD_KEY) ?? "{}") ?? {}) as Held; } catch { return {}; }
}
export function holdRuns(held: Held): void {
  try { window.localStorage.setItem(HELD_KEY, JSON.stringify(held)); } catch { /* a browser that keeps nothing shows a run until Today is next opened */ }
}
export const dismissRun = (trace: string): void => holdRuns({ ...heldRuns(), [trace]: DISMISSED });
