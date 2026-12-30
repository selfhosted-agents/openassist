/* WHAT A MORNING CARD SAYS, and the arithmetic that groups, orders and caps what the night parked (docs/specs/park-resume.md, "What the card says").
 *
 * A morning card is a call a task's run kept for the owner: the sentinel's own file makes it (`GET /parked`), and every sentence here is
 * composed from that file's fields. Nothing is claimed that the file does not back: a card that names no source does not say the run was
 * clean, because "no source named" is what a run that read through retrieval looks like too ("What the card says").
 *
 * One module for every surface that draws the card (Today, Tasks, the run page, Approvals), because the words of one tap must be the
 * words of the next. */
import type { ParkedCard, ParkedOutcome, ParkedRead, ParkedRefused } from "../../contract/wire";
import { DAY_MS } from "../ui/clock";

/** The shape a surface reads, with every list present: a read that answered with something else is an empty night, never a crash. */
export type Night = { readable: boolean; says: string; cards: ParkedCard[]; recent: ParkedOutcome[]; refused: ParkedRefused | null };

export function nightOf(read: ParkedRead | null): Night | null {
  if (!read) return null;
  return {
    readable: read.readable !== false, says: typeof read.says === "string" ? read.says : "",
    /* A defensive guard, not a repair: the server sends unique ids, and a list that repeated one would draw that card twice and count it twice. */
    cards: Array.isArray(read.cards) ? read.cards.filter((card, i, all) => typeof card.id !== "string" || all.findIndex((other) => other.id === card.id) === i) : [], recent: Array.isArray(read.recent) ? read.recent : [],
    refused: read.refused && typeof read.refused === "object" ? read.refused : null,
  };
}

/** How many steps one run parked, from the sentinel's own list: the cards still waiting, and the cards dealt with in the last three days. */
export function parkedOfRun(night: Night | null, trace: string | null | undefined): { open: number; dealt: number } {
  if (!night || !night.readable || !trace) return { open: 0, dealt: 0 };
  return { open: night.cards.filter((c) => c.run_trace === trace).length, dealt: night.recent.filter((o) => o.run_trace === trace && o.state !== "tried").length };
}

export const MORNING = {
  title: "Parked overnight", decidedTitle: "Decided today", read: "what your tasks kept for you", note: "A write that needs your yes waits here and on Today.",
  tag: { waiting: "Parked", allowed: "Allowed", failed: "Failed", running: "Running", denied: "Denied", left: "Left", tried: "Did not run", allowing: "Allowing", denying: "Denying" },
  allow: "Allow once", deny: "Deny", details: "Details", undo: "Undo",
  allowWhat: "allowing once", denyWhat: "denying",
  /** The sentences under a decided card whose file words are not enough. */
  running: "Running that one step now. The card will say what the agent reported.",
  closed: "Closed. Nothing was run.",
  left: "This step was left: it lapsed, or its task was stopped. Nothing was run.",
  /** A card the owner has tapped, said while its Undo time runs: the card wears what the toast says, so the two never disagree. */
  denying: "Denying this. Nothing will run, unless you undo it.",
  allowing: "Allowing this once. It runs in a moment, unless you undo it.",
  /** A card the owner denied whose close the sentinel has not confirmed: it is not "still being filed" and cannot be tapped. */
  closing: "You denied this. Nothing will run. The safety check has not confirmed closing it yet, so it stays here until it does.",
  /** Why Allow is off, said where the owner is looking and also as the button's own reason. */
  noRow: "This card is still being filed. It can be tapped in a moment.",
  tooLarge: "This step is too large to run from a card. You can deny it.",
  changed: "The words on this card are not the step that was held for you, so it can only be denied.",
  offNow: "Off now: you turned this tool off since the night, so a tap would be refused. Turn it on in its connector's page first, or deny it.",
  from: (task: string): string => `Task · ${taskTitle(task)}`,
  readNamed: "The run had read:", readUnnamed: "The run read something earlier in the night; the name of it was not kept.",
  readMore: (n: number): string => `and ${n} more`,
  why: "Why", hide: "Hide", moreRefused: (n: number): string => `and ${n} more`,
  noAction: "(the call could not be shown: deny it)",
  allowTitle: "Runs this one step once, with no model afterwards", denyTitle: "Closes this card; nothing runs",
  moreCards: (n: number): string => `+${n} more`, fewerCards: "Show fewer",
  /** The words under a run that finished with steps parked, as the run page and the history say them (`core/reads/parked.run_parks`). */
  runLine: (open: number, dealt: number): string | null => open ? `Finished · ${open} ${open === 1 ? "step" : "steps"} parked for you`
    : dealt ? `Finished · ${dealt} ${dealt === 1 ? "card" : "cards"} parked` : null,
  parkedCount: (n: number): string => `${n} ${n === 1 ? "card" : "cards"} parked`,
  seeCard: "See morning card",
  once: "One step, once: a morning card gives no standing yes.",
  capped: (shown: number, total: number): string => `Showing the first ${shown} of ${total}.`,
  group: (task: string, n: number): string => `${taskTitle(task)} · ${n} ${n === 1 ? "step" : "steps"} parked`,
  waiting: (n: number): string => `${n} waiting`,
} as const;

/** How many cards a surface draws before it says there are more, and the most the sentinel itself holds open (`policy.MaxParksOpen`). */
export const MORNING_MAX = { day: 3, decided: 4, tasks: 30 } as const;

const MINUTE_MS = 60_000;
const HOUR_MIN = 60;
const DAY_HOURS = 24;

/** "Nightly backup check" for `nightly_backup_check` (and "Verify chain" for the product's own `verify-chain`): a task's name is the key the queue uses, and a person reads it as words. */
export function taskTitle(name: string): string {
  const words = name.replace(/^(.*[a-z])_(\d{1,2})$/, "$1 ($2)").replace(/[_-]/g, " ").trim();
  return words ? words[0]!.toUpperCase() + words.slice(1) : name;
}

/** "Create draft" for `create_draft`. */
export const toolWords = (tool: string): string => taskTitle(tool.replace(/[-_]+/g, " "));

/** How long ago, to the minute and no finer: the page does not tick, so a second would be stale at once. */
export function agoWords(ms: number, now: number): string {
  const minutes = Math.max(0, Math.floor((now - ms) / MINUTE_MS));
  if (minutes < 1) return "just now";
  if (minutes < HOUR_MIN) return `${minutes}m ago`;
  const hours = Math.floor(minutes / HOUR_MIN);
  return hours < DAY_HOURS * 2 ? `${hours}h ago` : `${Math.floor(hours / DAY_HOURS)}d ago`;
}

/** "closes in 2d" or "closes in 5h": how long a waiting card has before the sentinel closes it. */
export function closesWords(expiresMs: number, now: number): string {
  const minutes = Math.max(0, Math.floor((expiresMs - now) / MINUTE_MS));
  if (minutes < HOUR_MIN) return `closes in ${Math.max(minutes, 1)}m`;
  const hours = Math.floor(minutes / HOUR_MIN);
  return hours < DAY_HOURS * 2 ? `closes in ${hours}h` : `closes in ${Math.floor(hours / DAY_HOURS)}d`;
}

/** "The run had read: web_fetch https://…, memory_read notes/a.md and 2 more." Only what the file says: names when it has them, else that
 *  the run read something and the names are gone. Null for a card the file says read nothing, which is not a claim that the run was clean. */
export function readLine(card: Pick<ParkedCard, "sources" | "read_something">, keep = 3): { names: string[]; more: number } | "unnamed" | null {
  const names = Array.isArray(card.sources) ? card.sources : [];
  if (names.length) return { names: names.slice(0, keep), more: Math.max(0, names.length - keep) };
  return card.read_something ? "unnamed" : null;
}

/** Cards by task, the oldest park first within a task and the task with the oldest park first: the order the night did them in. */
export function byTask(cards: ParkedCard[]): { task: string; cards: ParkedCard[] }[] {
  const groups = new Map<string, ParkedCard[]>();
  for (const card of [...cards].sort((a, b) => a.parked_ms - b.parked_ms)) {
    const held = groups.get(card.task);
    if (held) held.push(card);
    else groups.set(card.task, [card]);
  }
  return [...groups].map(([task, held]) => ({ task, cards: held }));
}

/** The cards by the local calendar day they were parked (midnight to midnight in the owner's clock), the oldest day first. `day` says it as a person does: "Today", "Yesterday", the weekday up to six days
 *  back, a date beyond; `ago` is how many days back it is, 0 for today. A card is not "overnight": it was parked on a day, and a day's heading covers only the cards of that day. */
export function byDay<T extends Pick<ParkedCard, "parked_ms">>(cards: T[], now: number): { day: string; ago: number; cards: T[] }[] {
  const days = new Map<number, T[]>();
  for (const card of cards) {
    const ago = Math.max(0, Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(card.parked_ms).setHours(0, 0, 0, 0)) / DAY_MS));
    days.set(ago, [...(days.get(ago) ?? []), card]);
  }
  return [...days].sort(([a], [b]) => b - a).map(([ago, held]) => ({ day: dayWords(ago, held[0]!.parked_ms), ago, cards: [...held].sort((a, b) => a.parked_ms - b.parked_ms) }));
}

function dayWords(ago: number, at: number): string {
  return ago === 0 ? "Today" : ago === 1 ? "Yesterday" : new Date(at).toLocaleDateString(undefined, ago < 7 ? { weekday: "long" } : { month: "short", day: "numeric" });
}

/** The decided cards worth showing on a page: today's, newest first. A step that did not run is not among them, since its card is back among
 *  the waiting ones with what the agent said (`report`). `lapsed` false leaves out a step that was left (it expired, or its task was stopped): it ran nothing and waits for nobody,
 *  which is a line in the Tasks record and not a card on Today. */
export function decidedToday(recent: ParkedOutcome[], now: number, lapsed = true): ParkedOutcome[] {
  const start = new Date(now).setHours(0, 0, 0, 0);
  return recent.filter((o) => o.state !== "tried" && (lapsed || o.state !== "left") && o.decided_ms >= start);
}

/** What the card says about the step: the file's own sentence first, then `report` when the last try did not run. */
export const cardReport = (card: Pick<ParkedCard, "report">): string | null => (card.report ? card.report : null);

/** The whole-night count a lede and a head say: the cards waiting on a tap. A card the sentinel has kept and the console has not yet filed (`approval_id` null,
 *  "still being filed") is drawn, and cannot be tapped, and the rail's badge and the queue do not count it either, so neither does a sentence that says how many things
 *  need you: one number for the same cards, wherever it is read. It counts from the next read, when the card has its row. */
export const waitingCount = (night: Night | null): number | null => (night && night.readable ? night.cards.filter((card) => card.approval_id != null).length : null);

/** One line for what the night refused, counted by kind from the sentinel's own audit lines: the parks its bounds turned away, the searches
 *  and page reads that carried private data (refused, never parked), and any other pause refused for want of someone to ask. */
export function refusedLine(refused: ParkedRefused | null): string | null {
  if (!refused || !refused.count) return null;
  const parts = [
    refused.private ? `${refused.private} ${refused.private === 1 ? "search or page read" : "searches or page reads"} that carried private data` : "",
    refused.bounds ? `${refused.bounds} ${refused.bounds === 1 ? "step" : "steps"} over the limit on cards a task may leave` : "",
    refused.other ? `${refused.other} other ${refused.other === 1 ? "step" : "steps"} with nobody to ask` : "",
  ].filter(Boolean);
  return `Refused overnight, not parked: ${parts.join("; ")}.`;
}
