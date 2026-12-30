/* Every word the Overview says, in one place, in plain English. A sentence about a call is built from what the read carries and nothing else. */
import type { OverviewCrossed, OverviewReached, OverviewRun, OverviewSpan } from "../../contract/wire";
import { shortTool, titleOf } from "../../kernel/lib/pluginName";
import { NOT_PRICED, noPrice } from "../../kernel/lib/price";
import { clock } from "../../kernel/ui/clock";
import type { Mark, MarkKind, Phase, RoomState } from "./model";

export const PAGE = {
  title: "System view",
  recent: "The last hour", none: "No calls in the last hour.", trace: "Open the run’s trace",
  list: "List", map: "Map", listLabel: "Show the calls as a list", mapLabel: "Show the map and the timeline",
  failed: "what the assistant is doing",
} as const;

export const HEAD = {
  quiet: "All quiet", never: "nothing has run yet", lastRun: (ms: number) => `last run ${clock(ms)}`, next: (ms: number) => `next ${clock(ms)}`,
  working: (n: number) => `${n} run${n === 1 ? "" : "s"} working`, needYou: (n: number) => `${n} need${n === 1 ? "s" : ""} you`,
  held: (n: number) => `${n} run${n === 1 ? "" : "s"} waiting on you`,
  replaying: "Replaying", replay: "Replay", behind: (s: string) => `${s} behind live`,
  asked: (n: number) => `you had been asked ${n === 1 ? "once" : n === 2 ? "twice" : `${n} times`} by then`,
  paused: "updates paused", help: "How to read the map",
} as const;

export const NEED = {
  group: "Needs you", openLabel: "Review what is waiting on you", closeLabel: "Close what is waiting on you",
  review: "Review", details: "Details", close: "Close", showCard: "Show the whole card", reviewInstall: "Review the install",
  waiting: (age: string) => `waiting ${age}`, more: (n: number) => `+${n} more`, elsewhere: "What needs you is in Today", openToday: "Open Today", unread: "The held calls could not be read. They are in Approvals.", approvals: "All approvals",
} as const;

export const TODAY = {
  lead: "Today", runs: (n: number) => `${n} run${n === 1 ? "" : "s"}`, refused: (n: number) => `${n} refused`, sentBack: (n: number) => `${n} sent back`,
  hosts: (n: number) => `${n} host${n === 1 ? "" : "s"} reached`, spend: (usd: number) => `$${usd.toFixed(2)}`,
  open: "Open the report of what crossed the walls", ask: "Ask something", partial: "Not all of what crossed could be read, so this is at least",
} as const;

export const MAP = {
  label: "Call flow: runs send tool calls through the Sentinel wall into rooms whose only way out is Smokescreen; model calls go through Keys and out through Smokescreen",
  runs: "RUNS", rooms: "ROOMS · one container per connector", hosts: "HOSTS", sentinel: "SENTINEL", sentinelSub: "policy gate", smoke: "SMOKESCREEN", smokeSub: "the only way out",
  smokeUnread: "crossings not read", noRuns: "No runs right now.", noEgress: "no egress", moreRuns: (n: number) => `+${n} more run${n === 1 ? "" : "s"}`, moreReaders: (n: number) => `+${n} readers`,
  keys: "Keys · hostd", provider: "model provider", unwitnessed: "unwitnessed",
  lan: "LAN slot", public: "public", webOnly: "public only", publicHosts: "public hosts",
  declaredHosts: (n: number) => `${n} declared host${n === 1 ? "" : "s"}`, foldOpen: "fold rooms not in use", showAll: (names: string) => `Show ${names}`,
} as const;

export const TL = {
  none: "No runs in this stretch.",
  label: "Timeline. Drag to replay; arrow keys step span to span.", live: "Live", restart: "Restart", compressed: "Earlier today, compressed", back: "Back to live", prev: "Previous span", next: "Next span", now: "now",
  earlier: (n: number) => `earlier · ${n} run${n === 1 ? "" : "s"}`, earlierHint: "Earlier today: open the runs", moreLanes: (n: number) => `+${n} lane${n === 1 ? "" : "s"}`, foldLanes: "fold lanes",
  refused: (n: number) => `${n} refused`, waited: (ms: number) => `waited ${duration(ms)}`, open: "needs you · open", scheduled: "scheduled",
} as const;

export const LEGEND: readonly { id: string; words: string }[] = [
  { id: "tool", words: "A tool call, coloured by its run." },
  { id: "model", words: "A model call. It goes up to Keys and out through Smokescreen to the provider." },
  { id: "marks", words: "Marks on a wall: allowed, needs you, refused. Each is one recorded decision or crossing. Refusals stay." },
  { id: "lan", words: "A LAN slot: a private host this room declared." },
  { id: "rooms", words: "Room busy, idle (live, holding its secrets) or stopped." },
  { id: "reader", words: "A reader’s answer returns as fenced data, never as instructions." },
  { id: "clock", words: "Started by the schedule, not by you." },
  { id: "strip", words: "Timeline: one lane per run; an amber band is a real wait on you. Drag to replay, ← → step span by span, click anything for its fields." },
];

export const PANEL = {
  label: "Details", close: "Close details",
  none: "None.", report: "What crossed the walls", reportKind: "Report", replayHint: "Draws this run’s own calls, whatever their age.",
  earlier: "Earlier today", reportToday: "What crossed the walls today",
  earlierNote: (total: number, listed: number) => (listed < total ? `Newest ${listed} of ${total} runs that began today and are not on the timeline. Press one to replay it.` : "The runs that began today and are not on the timeline. Press one to replay it."),
} as const;

export const REPORT = {
  intro: (partial: boolean) => `Each list says which stretch it covers. Each line is a call, a Sentinel decision or a crossing recorded in a room’s egress log; the Smokescreen lines are the day’s newest.${partial ? " The record was longer than could be read, so the oldest lines are left out." : ""}`,
  hosts: "Hosts reached · today", refused: (shown: number, total: number) => (shown >= total ? "Refused · today" : `Refused · newest ${shown} of ${total} today`),
  asked: "Asked you · waiting, and answered in the last hour", secrets: "Secrets held by live rooms", totals: "Totals", noHosts: "Nothing crossed Smokescreen.", noRefused: "Nothing refused.", heldCall: "a held call",
  noAsked: "No cards.", noSecrets: "No room is live, so no secrets are held.", notRead: "The rooms could not be asked, so what crossed is not known.",
} as const;

export const REPLAY = { cut: "This replay was cut at its limit, so some runs under it are not here.", missing: "That run is not here.", failed: "Could not read that run" } as const;

/** What the sentinel did with a tool call, in words that stay true after the owner has answered a hold (a card still waiting is Needs you's to say). */
const VERDICT: Record<OverviewSpan["verdict"], string> = { allowed: "Allowed", held: "Held for you", denied: "Refused" };
const SENT_BACK = "Sent back";

/** The word for a span's verdict, or none: the sentinel never sees a model call, so none is said of one. A call the critic returned to the model (`challenged`) was
 *  sent back, not refused. */
export const verdictWord = (s: Pick<OverviewSpan, "kind" | "verdict" | "status">): string | null =>
  s.kind === "model_call" ? null : s.status === "challenged" ? SENT_BACK : VERDICT[s.verdict];
export const KIND: Record<OverviewSpan["kind"], string> = { model_call: "Model call", tool_call: "Tool call" };

/** A mark's word, with what the owner did where a card was involved. */
export const MARK_WORD: Record<MarkKind, string> = { allowed: "allowed", held: "needs you", approved: "approved by you", denied: "refused", "sent-back": "sent back to the model" };

export const tokensLine = (s: Pick<OverviewSpan, "tokens_in" | "tokens_out" | "cache_read">): string =>
  `${s.tokens_in.toLocaleString()} in · ${s.tokens_out.toLocaleString()} out${s.cache_read ? ` · ${s.cache_read.toLocaleString()} cached` : ""}`;

export const latencyLine = (ms: number): string => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

/** A model call's cost, by the one rule (`kernel/lib/price.ts`, the chat's): dollars when the price book priced it, $0.00 only when it recorded that it stayed on this
 *  machine, "not priced" when it left for an endpoint declared free of charge or recorded no place, and "none recorded" for a call that read and wrote nothing. */
export function costLine(s: Pick<OverviewSpan, "kind" | "provider" | "status" | "cost" | "on_machine" | "tokens_in" | "cache_read" | "tokens_out">): string {
  if (s.cost) return `$${s.cost.toFixed(4)}`;
  if (s.on_machine === true) return "$0.00 · stayed on this machine";
  const why = noPrice({ ...s, local: s.on_machine });
  if (why === "free") return `${NOT_PRICED} · it left this machine for an endpoint declared free of charge`;
  return why === "unsaid" ? `${NOT_PRICED} · where it ran is not recorded` : "none recorded";
}

/** A length of time: 4.7 s under a minute, 2:05 after. */
export function duration(ms: number): string {
  const s = Math.max(0, ms) / 1000;
  return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}
/** How long ago, in the one unit a person reads: "14 s", "2 m", "1 h". */
export function age(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} m` : `${Math.floor(s / 3600)} h`;
}

/** What a host was reached for, as the report and the host panel both say it: the connections the rooms' proxies counted, and the bytes that crossed where anyone counted them. */
export function reachedTally(r: Pick<OverviewReached, "calls" | "bytes_in" | "bytes_out">): string {
  const moved = bytes((r.bytes_in ?? 0) + (r.bytes_out ?? 0) || null);
  return `×${r.calls}${moved ? ` · ${moved}` : ""}`;
}

/** Bytes, as the egress log counts them. */
export function bytes(n: number | null): string | null {
  if (n === null) return null;
  return n < 1000 ? `${n} B` : n < 1e6 ? `${(n / 1000).toFixed(1)} kB` : `${(n / 1e6).toFixed(1)} MB`;
}

/** What a span did, as a short title: the model it called, or the tool it ran. */
export function spanTitle(s: OverviewSpan): string {
  if (s.kind === "model_call") return s.model ?? "A model call";
  const origin = s.origin && s.origin !== "edge" && s.origin !== "built-in" ? s.origin : null;
  return shortTool(s.tool ?? "A tool call", origin);
}

/** Where a span went, as a sentence a person can read aloud. */
export function spanRoute(s: OverviewSpan, providerName: (slug: string) => string, pluginTitle: (name: string) => string): string {
  if (s.kind === "model_call") return `Assistant → Keys · hostd → ${s.provider ? providerName(s.provider) : "a provider"}`;
  const door = s.origin === "edge" ? "Edge" : !s.origin || s.origin === "built-in" ? "Built-in tools" : pluginTitle(s.origin);
  const stopped = s.status === "challenged" ? "sent back to the model" : "refused";
  return `Assistant → Sentinel${s.verdict === "allowed" ? ` → ${door}${s.host ? ` → ${s.host}` : ""}` : s.verdict === "held" ? ", held for you" : `, ${stopped}`}`;
}

/** The title of a plugin by the slug a span carries, for a plugin the read does not hold a title for. */
export const pluginTitle = (name: string, held: readonly { name: string; title: string }[]): string => held.find((p) => p.name === name)?.title || titleOf(name);

/** The title of a run for a lane or a card: a run with no words of its own is its source's. */
export const runName = (r: Pick<OverviewRun, "title"> & { source?: string | null }): string => r.title || (r.source ? `A ${r.source} run` : "A run");

/** What a run is doing, in the words on its card. `tool`, `last` and `readers` are what the bus says it is in; `refused` is the calls turned away so far. */
export function runStatus(phase: Phase, state: OverviewRun["state"], live: { tool: string | null; last: string | null; readers: number }, refused: number): string {
  const rf = refused ? ` · ${refused} refused` : "";
  if (phase === "waiting") return `waiting on you${rf}`;
  if (phase === "readers") return `waiting for ${live.readers} reader${live.readers === 1 ? "" : "s"}${rf}`;
  if (phase === "running") {
    if (live.tool) return `${live.tool}${rf}`;
    if (live.last === "routed") return `model · routed${rf}`;
    if (live.last === "delta") return `model · streaming${rf}`;
    if (live.last === "waiting") return `waiting on a rate limit${rf}`;
    return `running${rf}`;
  }
  return `${state === "ok" ? "done" : state === "cancelled" ? "stopped" : state === "failed" ? "failed" : state === "refused" ? "refused" : "ended"}${rf}`;
}

/** A run's status line from its state alone, for a run the page holds no view of (scrubbed back to before it began): the words a lane would wear, never the state the server wrote. */
export const runStateStatus = (r: Pick<OverviewRun, "state">): string =>
  runStatus(r.state === "waiting" ? "waiting" : r.state === "running" ? "running" : "done", r.state, { tool: null, last: null, readers: 0 }, 0);

/** What an allowed call did, from the status its row carries (`core/runs/record.py`): said after the verdict. A held or refused call's verdict already says it, and a status this page has not
 *  worded is not printed, so no key the server wrote reaches the owner. */
const SPAN_STATUS_WORD: Record<string, string> = { ok: "ran", error: "failed" };
export const spanStatusWord = (status: string | null | undefined): string | null => (status && Object.hasOwn(SPAN_STATUS_WORD, status) ? SPAN_STATUS_WORD[status]! : null);

/** A run's state and the status behind it (`core/runs/states.py`), said as a person would: never the key the server wrote ("waiting · needs_spec"). A state this page does not know is said as not known. */
const RUN_STATE_WORD: Record<string, string> = { waiting: "waiting on you", running: "working", ok: "finished", refused: "refused", cancelled: "stopped", failed: "failed", unknown: "not recorded" };
const RUN_STATUS_DETAIL: Record<string, string> = { needs_approval: "a card is waiting for your tap", needs_spec: "it needs your answer before it goes on" };
export function runStateWords(state: string, status: string): string {
  const word = Object.hasOwn(RUN_STATE_WORD, state) ? RUN_STATE_WORD[state]! : "not known";
  const detail = Object.hasOwn(RUN_STATUS_DETAIL, status) ? RUN_STATUS_DETAIL[status]! : state === "failed" && status.startsWith("error:") ? status.slice("error:".length).replace(/_/g, " ") : "";
  return detail ? `${word} · ${detail}` : word;
}

export const ROOM_STATE_WORD: Record<RoomState, string> = { busy: "busy", idle: "idle", stopped: "stopped", "no container": "no container", service: "service", unknown: "not known" };

/** The line a mark reads as, for its label. */
export const markLabel = (m: Pick<Mark, "span" | "kind">): string => `${spanTitle(m.span)} · ${MARK_WORD[m.kind]}`;

/** What a connection did. */
export function crossedWord(c: Pick<OverviewCrossed, "allowed" | "error">): string {
  return !c.allowed ? "refused by Smokescreen" : c.error ? "allowed, then failed" : "crossed";
}

/** Where a card is decided: an install on its own page, every other in Approvals. */
export const cardPath = (card: { id: number; rule?: string | null }): string => (card.rule === "PLUGIN:install" ? `/plugins/install/${card.id}` : "/approvals");

const COMPACT = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
/** A big count in few characters: 12,400 is 12.4K. */
export const compact = (n: number): string => COMPACT.format(n);
