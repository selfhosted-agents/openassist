/* What the Overview page holds between reads, and what it makes of it. Pure, so a test holds each rule without a browser: which span is a call, which mark a call leaves on a wall,
 * which room a call belongs to and when rooms fold, which lane a run takes, and what a run is doing at a moment. Every field read here is one the server sent (`OverviewLive`). */
import type { OverviewCard, OverviewCrossing, OverviewDecided, OverviewFlying, OverviewLive, OverviewPlugin, OverviewRun, OverviewSpan } from "../../contract/wire";
import { ROOMS_SHOWN, WALL_MARKS } from "./scale";

/** The spans the page holds after a read: those it had and the new ones by id, kept to the window and to `cap` (the server's own, so both ends drop the same rows), oldest first. */
export function mergeSpans(have: readonly OverviewSpan[], incoming: readonly OverviewSpan[], now: number, windowMs: number, cap: number): OverviewSpan[] {
  const known = new Set(have.map((s) => s.id));
  return [...have, ...incoming.filter((s) => !known.has(s.id))].filter((s) => s.ts >= now - windowMs).sort((a, b) => a.id - b.id).slice(-cap);
}

/* ------------------------------------------------------------------ calls and marks -- */

/** One call, by the span it ran under: a call that was held and then answered leaves two rows under one span id, and the later row is the call. A row with no span id stands alone. */
export const spanKey = (s: Pick<OverviewSpan, "trace_id" | "span_id" | "id">): string => (s.span_id ? `${s.trace_id ?? ""}|${s.span_id}` : `#${s.id}`);

export type Call = { span: OverviewSpan; heldFirst: boolean };

/** The tool calls among `spans`, one each, oldest first. `heldFirst` says an earlier row of the same call was a hold. */
export function callsOf(spans: readonly OverviewSpan[]): Call[] {
  const by = new Map<string, Call>();
  for (const s of [...spans].sort((a, b) => a.id - b.id)) {
    if (s.kind !== "tool_call") continue;
    const prev = by.get(spanKey(s));
    by.set(spanKey(s), { span: s, heldFirst: (prev?.heldFirst ?? false) || prev?.span.verdict === "held" });
  }
  return [...by.values()];
}

const BUILTIN = "built-in";
export const EDGE = "edge";
/** The door a tool call went out of: its plugin's name, `edge` or `built-in` (`OverviewSpan.origin`). */
export const roomOfSpan = (s: Pick<OverviewSpan, "origin">): string => s.origin || BUILTIN;
/** The door a call in flight is going out of. */
export const roomOfFlying = (f: Pick<OverviewFlying, "plugin" | "tool">): string => f.plugin || (f.tool === "web_fetch" || f.tool === "web_search" ? EDGE : BUILTIN);

/** When the sentinel ruled on a call: its own line's time, else when the call began. */
export const markTime = (s: OverviewSpan): number => s.sentinel_at ?? Math.max(0, s.ts - s.latency_ms);
export const startOf = (s: OverviewSpan): number => Math.max(0, s.ts - s.latency_ms);

export type MarkKind = "allowed" | "held" | "approved" | "denied" | "sent-back";
export type Mark = { key: string; span: OverviewSpan; kind: MarkKind; t: number; room: string };

/** The decisions the owner gave, by call: how a held call was answered. */
export const decisionsOf = (decided: readonly OverviewDecided[]): Map<string, OverviewDecided["decision"]> =>
  new Map(decided.filter((d) => d.span_id).map((d) => [spanKey({ trace_id: d.trace_id, span_id: d.span_id, id: d.id }), d.decision]));

/** What a call is on a wall. A call the critic sent back to the model is a refusal that says so (`came_to`). */
export function markKind(call: Call, decisions: ReadonlyMap<string, OverviewDecided["decision"]>): MarkKind {
  const s = call.span;
  if (s.verdict === "held") return "held";
  if (s.verdict === "denied" || decisions.get(spanKey(s)) === "denied") return s.came_to === "sent_back" ? "sent-back" : "denied";
  return call.heldFirst || decisions.get(spanKey(s)) === "approved" ? "approved" : "allowed";
}

export const marksOf = (calls: readonly Call[], decisions: ReadonlyMap<string, OverviewDecided["decision"]>): Mark[] =>
  calls.map((c) => ({ key: spanKey(c.span), span: c.span, kind: markKind(c, decisions), t: markTime(c.span), room: roomOfSpan(c.span) }));

/** The marks a wall keeps in view for one row: the newest `keep`, and the newest refusal whatever its age (it takes the oldest place). Oldest first. */
export function lastMarks<T extends { t: number }>(list: readonly T[], refused: (m: T) => boolean, keep = WALL_MARKS): T[] {
  const sorted = [...list].sort((a, b) => a.t - b.t);
  const shown = sorted.slice(-keep);
  const out = sorted.filter((m) => refused(m) && !shown.includes(m));
  return out.length ? [out[out.length - 1]!, ...shown.slice(1)] : shown;
}

/** The marks of each room, `WALL_MARKS` at most, a refusal always among them. */
export function wallMarks(marks: readonly Mark[]): Map<string, Mark[]> {
  const rooms = new Map<string, Mark[]>();
  for (const m of marks) rooms.set(m.room, [...(rooms.get(m.room) ?? []), m]);
  return new Map([...rooms].map(([room, list]) => [room, lastMarks(list, (m) => m.kind === "denied")]));
}

/** A connection a room made through its smokescreen, with the call that owned it where one did. */
export type Cross = {
  key: string; room: string; host: string; allowed: boolean; reason: string; error: string; bytes: number | null; t: number; open: boolean; span: OverviewSpan | null; between: OverviewCrossing | null;
};

const sum = (a: number | null, b: number | null): number | null => (a === null && b === null ? null : (a ?? 0) + (b ?? 0));

/** What crossed each room's smokescreen: the connections a call's window held (`crossed`), the web the edge fetched for it (a call the gateway performed itself: `broker-fetched`, with the host
 *  the gateway wrote), and the connections no call owns. Where the read could not ask the broker, nothing is invented: a null `crossed` draws nothing. */
export function crossings(spans: readonly OverviewSpan[], between: readonly OverviewCrossing[]): Cross[] {
  const out: Cross[] = [];
  for (const c of callsOf(spans)) {
    const s = c.span;
    for (const x of s.crossed ?? []) {
      out.push({ key: `${spanKey(s)}|${x.host}|${x.opened_ms}`, room: roomOfSpan(s), host: x.host, allowed: x.allowed, reason: x.reason, error: x.error, bytes: sum(x.bytes_in, x.bytes_out),
                 t: x.opened_ms, open: x.closed_ms === null, span: s, between: null });
    }
    if (s.origin === EDGE && s.outcome === "broker-fetched" && s.host && s.verdict === "allowed") {
      out.push({ key: `${spanKey(s)}|edge`, room: EDGE, host: s.host, allowed: true, reason: "", error: "", bytes: null, t: markTime(s), open: false, span: s, between: null });
    }
  }
  for (const x of between) out.push(fromBetween(x));
  return out;
}

export const fromBetween = (x: OverviewCrossing): Cross => ({
  key: `${x.room}|${x.host}|${x.opened_ms}`, room: x.plugin ?? x.room, host: x.host, allowed: x.allowed, reason: x.reason, error: x.error, bytes: sum(x.bytes_in, x.bytes_out),
  t: x.opened_ms, open: x.closed_ms === null, span: null, between: x,
});

/** The model calls hostd proved a key rode, through its own smokescreen slot (the CONNECT answered 200). */
export const forwardsOf = (spans: readonly OverviewSpan[]): OverviewSpan[] => spans.filter((s) => s.kind === "model_call" && s.key !== null && s.key.gate === 200);

/* ------------------------------------------------------------------------- rooms -- */

export type Group = "public" | "lan" | "sealed";
const GROUP_WORD: Record<Group, string> = { public: "Public", lan: "LAN", sealed: "Sealed" };
const GROUP_ORDER: Record<Group, number> = { public: 0, lan: 1, sealed: 2 };

/** A room on the map: a plugin's container, the edge service, the built-in tools, or one row standing for the rooms folded into a group (`members`). */
export type Room = {
  key: string; name: string; group: Group; kind: "plugin" | "edge" | "builtin" | "group"; plugin: OverviewPlugin | null; hosts: string[]; lan: string[]; secrets: string[]; members: Room[] | null;
};

export const EDGE_ROOM: Room = { key: EDGE, name: "edge · web", group: "public", kind: "edge", plugin: null, hosts: [], lan: [], secrets: [], members: null };
export const BUILTIN_ROOM: Room = { key: BUILTIN, name: "Built-in tools", group: "sealed", kind: "builtin", plugin: null, hosts: [], lan: [], secrets: [], members: null };

/** A plugin's room. LAN where it is pinned to a host of the owner's own network, public where it names hosts, sealed with neither. */
export function roomOfPlugin(p: OverviewPlugin): Room {
  const lan = p.lan.map((h) => h.host);
  return { key: p.name, name: p.title || p.name, group: lan.length ? "lan" : p.hosts.length ? "public" : "sealed", kind: "plugin", plugin: p, hosts: p.hosts, lan, secrets: p.secrets, members: null };
}

/** Whether a room has a slot through its smokescreen. */
export const hasEgress = (r: Room): boolean => r.kind === "edge" || r.hosts.length > 0 || r.lan.length > 0;

export const roomOrder = (a: Room, b: Room): number => GROUP_ORDER[a.group] - GROUP_ORDER[b.group] || (a.kind === "plugin" ? 1 : 0) - (b.kind === "plugin" ? 1 : 0);

/** Past `limit` rows, the least recent rooms fold into one row per group (Public, LAN, Sealed). The most recent stay, the busy ones first; the rows of the groups count against `limit`, so
 *  the map never grows past it. `rank` is how recently a room was used, `hot` whether it is busy or holds a call now. */
export function foldRooms(shown: readonly Room[], rank: (r: Room) => number, hot: (r: Room) => boolean, limit = ROOMS_SHOWN): { kept: Room[]; groups: Room[] } {
  if (shown.length <= limit) return { kept: [...shown].sort(roomOrder), groups: [] };
  const ranked = [...shown].sort((a, b) => Number(hot(b)) - Number(hot(a)) || rank(b) - rank(a));
  let keep = limit;
  for (let i = 0; i < 4; i += 1) keep = Math.max(1, limit - new Set(ranked.slice(keep).map((r) => r.group)).size);
  const kept = ranked.slice(0, keep).sort(roomOrder);
  const over = ranked.slice(keep);
  const groups = (["public", "lan", "sealed"] as const).flatMap((g): Room[] => {
    const members = over.filter((r) => r.group === g);
    if (!members.length) return [];
    return [{ key: `group:${g}`, name: `+${members.length} ${GROUP_WORD[g]} rooms`, group: g, kind: "group", plugin: null, hosts: members.flatMap((m) => m.hosts), lan: members.flatMap((m) => m.lan),
             secrets: members.flatMap((m) => m.secrets), members }];
  });
  return { kept, groups };
}

export type RoomState = "busy" | "idle" | "stopped" | "no container" | "service" | "unknown";

/** What a room is doing. Where the broker could not be asked a plugin's room is not known to be stopped. `past` is the rooms that had made a call by a moment scrubbed to: the read says what
 *  is up now, not then, so of the past a room is busy while a call is in flight, up if it had made a call, and otherwise not known. */
export function roomState(room: Room, busy: ReadonlySet<string>, roomsRead: boolean, past: ReadonlySet<string> | null = null): RoomState {
  if (room.members) {
    const all = room.members.map((m) => roomState(m, busy, roomsRead, past));
    return all.includes("busy") ? "busy" : all.includes("idle") ? "idle" : all.includes("unknown") ? "unknown" : "stopped";
  }
  if (busy.has(room.key) || (past === null && room.plugin?.busy)) return "busy";
  if (room.kind === "builtin") return "no container";
  if (room.kind === "edge") return "service";
  if (past !== null) return past.has(room.key) ? "idle" : "unknown";
  if (room.plugin?.live) return "idle";
  return roomsRead ? "stopped" : "unknown";
}

/** The rooms with a call in flight, by key: the bus's live calls now, or the spans under way at a moment in the past. */
export function busyRooms(read: Pick<OverviewLive, "flying" | "spans">, at: number, scrubbed: boolean): Set<string> {
  if (!scrubbed) return new Set(read.flying.filter((f) => f.tool).map(roomOfFlying));
  return new Set(callsOf(read.spans).filter(({ span }) => startOf(span) <= at && at < span.ts).map(({ span }) => roomOfSpan(span)));
}

/* -------------------------------------------------------------------------- runs -- */

/** The `runs.source` values that mean a person started the run (`core/runs/states.HUMAN_SOURCES`); any other top-level run came from the clock. */
const HUMAN_SOURCES: readonly string[] = ["chat", "openai", "cli", "api", "talk"];
const isScheduled = (r: Pick<OverviewRun, "source" | "parent_trace_id">): boolean => !r.parent_trace_id && !!r.source && !HUMAN_SOURCES.includes(r.source);

/** A run is a reader when the run that started it is held too; otherwise it stands on its own. */
function topRuns(runs: readonly OverviewRun[]): OverviewRun[] {
  const held = new Set(runs.map((r) => r.trace_id));
  return runs.filter((r) => !r.parent_trace_id || !held.has(r.parent_trace_id)).sort((a, b) => a.started_ts - b.started_ts);
}

export function readersOf(runs: readonly OverviewRun[]): Map<string, OverviewRun[]> {
  const kids = new Map<string, OverviewRun[]>();
  for (const r of [...runs].sort((a, b) => a.started_ts - b.started_ts)) if (r.parent_trace_id) kids.set(r.parent_trace_id, [...(kids.get(r.parent_trace_id) ?? []), r]);
  return kids;
}

/** The run a trace belongs to, and every reader under it at any depth. */
export function familyOf(trace: string, kids: ReadonlyMap<string, readonly OverviewRun[]>): string[] {
  return [trace, ...(kids.get(trace) ?? []).flatMap((k) => familyOf(k.trace_id, kids))];
}

export const COLOURS = 6;

/** A colour for each top-level run, 1 to 6 (`--c1`…`--c6`): the one it had, else the lowest not worn by a run held now, so a colour does not move when another run goes. */
export function assignColours(runs: readonly OverviewRun[], prev: ReadonlyMap<string, number>): Map<string, number> {
  const tops = topRuns(runs);
  const next = new Map<string, number>();
  const worn = new Set<number>();
  for (const r of tops) {
    const had = prev.get(r.trace_id);
    if (had && !worn.has(had)) { next.set(r.trace_id, had); worn.add(had); }
  }
  for (const r of tops) {
    if (next.has(r.trace_id)) continue;
    let c = 1;
    while (worn.has(c) && c < COLOURS) c += 1;
    next.set(r.trace_id, c);
    worn.add(c);
  }
  return next;
}

/** The colour a trace is drawn in: its own run's, or the run it is a reader of. */
function runColour(trace: string, runs: readonly OverviewRun[], colours: ReadonlyMap<string, number>): number {
  const by = new Map(runs.map((r) => [r.trace_id, r]));
  let at = by.get(trace);
  for (let hops = 0; at && hops < 20; hops += 1) {
    const own = colours.get(at.trace_id);
    if (own) return own;
    at = at.parent_trace_id ? by.get(at.parent_trace_id) : undefined;
  }
  return 1;
}

/** An answer the owner is owed, or was: a call held for a tap, from the moment the card was filed to the tap (`to`), or still open (null). */
type Wait = { id: number; trace_id: string | null; span_id: string | null; tool: string | null; from: number; to: number | null; decision: OverviewDecided["decision"] | null };

export function waitsOf(read: Pick<OverviewLive, "needs" | "decided">): Wait[] {
  const asked = (c: OverviewCard): Wait => ({ id: c.id, trace_id: c.trace_id ?? null, span_id: c.span_id ?? null, tool: c.tool ?? null, from: c.requested_at ?? 0, to: null, decision: null });
  return [
    ...read.needs.filter((c) => c.requested_at != null).map(asked),
    ...read.decided.filter((d) => d.requested_at !== null).map((d): Wait => ({ id: d.id, trace_id: d.trace_id, span_id: d.span_id, tool: d.tool, from: d.requested_at ?? 0, to: d.decided_at, decision: d.decision })),
  ];
}

/** Whether a card is open for a run at `at`. */
const waitingAt = (trace: string, waits: readonly Wait[], at: number): boolean => waits.some((w) => w.trace_id === trace && w.from <= at && (w.to === null || at < w.to));

/** `waiting`: parked on the owner. `readers`: going, and only its readers are at work. `running`: going. Only the last two are WORKING. */
export type Phase = "waiting" | "readers" | "running" | "done";

/** What counts as a run at work: going, whatever the call it is in. A run parked on the owner is `waiting`, never working, however old it is. */
export const working = (v: Pick<RunView, "phase">): boolean => v.phase === "running" || v.phase === "readers";

export type RunView = {
  run: OverviewRun; phase: Phase; colour: number; scheduled: boolean; refused: number; readers: RunView[]; flying: OverviewFlying | null;
};

/** The runs the map draws at `at`: a run that is going (or was, at that moment), and one that ended a moment ago. The readers of each are theirs, with the call it is in, if any. */
export function runViews(read: Pick<OverviewLive, "runs" | "spans" | "needs" | "decided" | "flying">, colours: ReadonlyMap<string, number>, at: number, scrubbed: boolean, linger: number): RunView[] {
  const kids = readersOf(read.runs);
  const waits = waitsOf(read);
  const decisions = decisionsOf(read.decided);
  const flying = new Map(read.flying.map((f) => [f.trace_id, f]));
  const calls = callsOf(read.spans);
  const going = (r: OverviewRun): boolean => (scrubbed ? r.started_ts <= at && (r.ended_ts === null ? r.live : at < r.ended_ts) : r.live);
  const shown = (r: OverviewRun): boolean => (going(r) || (r.ended_ts !== null && r.started_ts <= at && at - r.ended_ts >= 0 && at - r.ended_ts < linger));
  const refusedIn = (family: readonly string[]): number =>
    calls.filter((c) => family.includes(c.span.trace_id ?? "") && markKind(c, decisions) === "denied" && (!scrubbed || c.span.ts <= at)).length;
  const view = (r: OverviewRun): RunView => {
    const family = familyOf(r.trace_id, kids);
    const readers = (kids.get(r.trace_id) ?? []).filter((k) => k.started_ts <= at || !scrubbed).filter(shown).map(view);
    const own = !scrubbed ? flying.get(r.trace_id) ?? null : null;
    const open = readers.filter((k) => k.phase !== "done");
    const inCall = !!own && (!!own.tool || own.last === "routed" || own.last === "delta");
    /* PARKED ON THE OWNER: the run's own status says so (a held plan has no card), or a card is open for it. A past moment knows only the cards: the status is of now, and the bus, which is
       live, outranks a row that has not caught up with a run that is in a call. */
    const parked = (!scrubbed && r.state === "waiting" && !inCall) || waitingAt(r.trace_id, waits, at);
    /* A run whose readers all wait on the owner waits on the owner. */
    const phase: Phase = !going(r) ? "done" : parked || (open.length > 0 && !inCall && open.every((k) => k.phase === "waiting")) ? "waiting" : open.length > 0 && !inCall ? "readers" : "running";
    return { run: r, phase, colour: runColour(r.trace_id, read.runs, colours), scheduled: isScheduled(r), refused: refusedIn(family), readers, flying: own };
  };
  return topRuns(read.runs).filter(shown).map(view);
}

/** The lanes drawn, `limit` of them and no fewer than every run that is waiting on you or has a refusal in the window (those are never folded). The rest fold, finished and quiet runs first: of
 *  the others a run in a call goes before a run that is only going, and a finished run is last; among equals the newest stays. `open` draws them all. */
export function lanes<T extends { run: OverviewRun; phase: Phase; refused?: number; flying?: unknown }>(all: readonly T[], limit: number, open: boolean): { shown: T[]; folded: T[] } {
  if (open || all.length <= limit) return { shown: [...all], folded: [] };
  const must = (v: T): boolean => v.phase === "waiting" || (v.refused ?? 0) > 0;
  const rank = (v: T): number => (must(v) ? 0 : v.phase === "done" ? 3 : v.flying ? 1 : 2);
  const ordered = [...all].sort((a, b) => rank(a) - rank(b) || b.run.started_ts - a.run.started_ts);
  const keep = new Set(ordered.slice(0, Math.max(limit, all.filter(must).length)));
  return { shown: all.filter((v) => keep.has(v)), folded: all.filter((v) => !keep.has(v)) };
}
