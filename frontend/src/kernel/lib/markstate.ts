/* THE MARK'S STATE: a pure reducer. An event and the clock go in, a model comes out, and `view` says which of the nine states to draw now (`docs/specs/feel.md`, "The mark").
 *
 * It knows nothing of React, a socket or a timer: `markfeed.ts` hands it the frames `applyFrame` reads, the tray's rows, the pending cards and the link, and sets
 * the one timeout `view().until` asks for. `applyFrame` stays the one place frames become a turn; this only watches them go by.
 *
 * WHAT IT HOLDS. The runs this tab watches, each in one phase (heard, thinking, working, waiting); the runs the tray lists that this tab has no frames for; the count
 * of pending cards; whether the link is down; and the brief states (done, noted, stopped), each with the time it ends. What is shown is the highest state of those
 * by `PRIORITY`, held for `DWELL_MS` so a 50 ms tool call is still one beat. Offline, waiting and stopped never wait out a dwell.
 */
export type MarkState = "rest" | "heard" | "thinking" | "working" | "waiting" | "done" | "noted" | "stopped" | "offline";

/** Every state, in the order the spec's table draws them. */
export const STATES: readonly MarkState[] = ["rest", "heard", "thinking", "working", "waiting", "done", "noted", "stopped", "offline"];

/** What each state is called, in the accessible name ("OpenAssist: working, Reading a web page") and on the Brand page. */
export const NAMES: Record<MarkState, string> = {
  rest: "nothing running", heard: "heard you", thinking: "thinking", working: "working", waiting: "waiting for you",
  done: "done", noted: "noted", stopped: "stopped", offline: "offline",
};

/** When several hold, the first of these is shown. */
export const PRIORITY: readonly MarkState[] = ["offline", "waiting", "stopped", "working", "thinking", "heard", "noted", "done", "rest"];

/** The least a state is shown, whatever ends it. */
export const DWELL_MS = 600;

/** How long each brief state lasts before the state below it shows. */
export const RETURN_MS = { done: 1_200, noted: 1_600, stopped: 4_000 } as const;

/** These are shown at once, and never held behind a dwell. */
const AT_ONCE: ReadonlySet<MarkState> = new Set(["offline", "waiting", "stopped"]);

/** A `done` status that parks the run on a card (`chatframes.PARKED_STATUSES`). */
const PARKED: ReadonlySet<string> = new Set(["needs_approval", "needs_spec"]);

type Phase = "heard" | "thinking" | "working" | "waiting";
type Run = { phase: Phase; since: number; tool?: string; doing?: string };
/** `until` is when the brief ends, and is not known until the brief is first drawn (`drawn`): until then it is `Infinity`, so a brief held behind another state (a note while an answer is still going, a done while a note shows) is still there when its turn comes and shows for its whole time. */
type Brief = { state: "done" | "noted" | "stopped"; until: number; run?: string; text?: string };

export type MarkModel = {
  /** The runs this tab has frames for, by trace id. */
  runs: Record<string, Run>;
  /** The tray's working rows (a trace id, or the row's id where it has none) that this tab has no frames for. */
  rows: readonly string[];
  /** The cards waiting on the owner, not counting one held for Undo (`needsyou`). */
  cards: number;
  offline: boolean;
  briefs: readonly Brief[];
  /** The runs a `done` frame already ended here, so the tray's row moving to Done is not a second blink. */
  ended: readonly string[];
  shown: MarkState;
  shownSince: number;
  /** What names the shown state, as it stood when it was last wanted: a state held for its dwell keeps its words. */
  detail: Detail;
};

export type MarkEvent =
  /** `trace` is the run the frame's own stream named last (`markfeed`), for a frame that names none (`routed`, `delta`, `waiting`). */
  | { on: "frame"; name: string; payload: unknown; trace?: string }
  | { on: "rows"; working: readonly string[] }
  | { on: "finished"; run: string }
  | { on: "cards"; n: number }
  | { on: "link"; down: boolean }
  | { on: "noted"; text?: string }
  | { on: "idle" }
  | { on: "tick" };

/** What names a state. */
export type Detail = {
  /** The run that set the state (a trace id, or a tray row's key), when one did. */
  by?: string;
  /** Other runs going on that the line does not name: "+1 more". */
  more: number;
  /** The words a brief state carries itself (stopped, noted). */
  text?: string;
  /** What `by` is doing, from its `tool_started`: the tool's wire name and the server's `doing` for it. */
  tool?: string;
  doing?: string;
};

/** What is drawn now, and what it names. */
export type MarkView = Detail & {
  state: MarkState;
  /** When the view next changes with no event, or 0. */
  until: number;
};

export const fresh = (): MarkModel => ({ runs: {}, rows: [], cards: 0, offline: false, briefs: [], ended: [], shown: "rest", shownSince: 0, detail: { more: 0 } });

type Fields = {
  trace_id?: string; status?: string; tool?: string; doing?: string; kind?: string; reason?: string; allowed?: boolean;
  message_id?: number; input_summary?: string; done?: boolean; continues?: unknown;
};

const MAX_ENDED = 50;

/** One run's phase set, the run made if it was not there. A call under way is not taken back to thinking by a word: only its end does that (`thinking: false`). */
function setPhase(m: MarkModel, trace: string, phase: Phase, now: number, extra: Partial<Run> = {}): MarkModel {
  const was = m.runs[trace];
  if (was && was.phase === phase && !Object.keys(extra).length) return m;
  return { ...m, runs: { ...m.runs, [trace]: { ...was, phase, since: was?.phase === phase ? was.since : now, ...extra } } };
}

const thinking = (m: MarkModel, trace: string, now: number): MarkModel => (m.runs[trace]?.phase === "working" ? m : setPhase(m, trace, "thinking", now, { tool: undefined, doing: undefined }));

function without(runs: MarkModel["runs"], trace: string): MarkModel["runs"] {
  const { [trace]: _gone, ...rest } = runs;
  return rest;
}

function brief(m: MarkModel, state: Brief["state"], extra: Pick<Brief, "run" | "text"> = {}): MarkModel {
  return { ...m, briefs: [...m.briefs.filter((b) => b.state !== state), { state, until: Infinity, ...extra }] };
}

function ended(m: MarkModel, trace: string): MarkModel {
  return { ...m, runs: without(m.runs, trace), ended: [...m.ended.filter((t) => t !== trace), trace].slice(-MAX_ENDED) };
}

function frame(m: MarkModel, name: string, payload: unknown, streamTrace: string | undefined, now: number): MarkModel {
  const f = (payload ?? {}) as Fields;
  const trace = f.trace_id || streamTrace || "";
  switch (name) {
    case "accepted":
      /* A message this tab sent names its row; a run followed from its stream names the run alone. */
      return trace ? setPhase(m, trace, f.message_id != null ? "heard" : "thinking", now) : m;
    case "routed":
      if (!trace) return m;
      return f.allowed === false ? brief(ended(m, trace), "stopped", { run: trace, text: `Refused: ${f.reason || "not allowed"}` }) : thinking(m, trace, now);
    case "delta": case "waiting": case "queued": case "steer_taken": case "resumed":
      return trace ? thinking(m, trace, now) : m;
    case "compacting":
      return trace && !f.done ? thinking(m, trace, now) : m;
    case "tool_started":
      return trace ? setPhase(m, trace, "working", now, { tool: f.tool, doing: f.doing }) : m;
    case "tool_progress": case "finishing":
      return trace ? setPhase(m, trace, "working", now) : m;
    case "tool_settled":
      return trace ? setPhase(m, trace, "thinking", now, { tool: undefined, doing: undefined }) : m;
    case "span": {
      if (!trace) return m;
      if (f.kind === "tool_call") {
        const back = setPhase(m, trace, "thinking", now, { tool: undefined, doing: undefined });
        return f.tool === "memory_write" && f.status === "ok" ? brief(back, "noted", { text: f.input_summary }) : back;
      }
      return f.kind === "model_call" || f.kind === "thinking" ? thinking(m, trace, now) : m;
    }
    case "done": {
      const status = f.status ?? "";
      if (PARKED.has(status)) return trace ? setPhase(m, trace, "waiting", now) : m;
      if (!m.runs[trace]) return m;
      const over = ended(m, trace);
      if (f.continues && status === "cancelled") return over;
      if (status.startsWith("ok")) return brief(over, "done", { run: trace });
      return brief(over, "stopped", { run: trace, text: status === "cancelled" ? "Stopped" : "Didn't finish" });
    }
    case "error":
      return brief(ended(m, trace), "stopped", { run: trace, text: "Didn't finish" });
    default:
      return m;
  }
}

/** The highest state that holds at `now` by `PRIORITY`, and what names it. */
function wanted(m: MarkModel, now: number): { state: MarkState; detail: Detail } {
  const runs = Object.entries(m.runs).map(([trace, run]) => ({ trace, ...run, phase: run.phase === "heard" && now - run.since >= DWELL_MS ? "thinking" as const : run.phase }));
  const watching = new Set(Object.keys(m.runs));
  const elsewhere = m.rows.filter((key) => !watching.has(key));
  const all = runs.length + elsewhere.length;
  const newest = (phase: Phase) => runs.filter((r) => r.phase === phase).sort((a, b) => b.since - a.since)[0];
  const named = (phase: Phase): Detail | undefined => {
    const run = newest(phase);
    return run && { by: run.trace, more: all - 1, tool: run.tool, doing: run.doing };
  };
  const briefly = (state: Brief["state"]): Detail | undefined => {
    const b = m.briefs.filter((one) => one.state === state && one.until > now).at(-1);
    return b && { by: b.run, text: b.text, more: all };
  };
  const holds: Partial<Record<MarkState, Detail | undefined>> = {
    offline: m.offline ? { more: all } : undefined,
    waiting: named("waiting") ?? (m.cards > 0 ? { more: all } : undefined),
    stopped: briefly("stopped"),
    working: named("working"),
    thinking: named("thinking") ?? (elsewhere.length ? { by: elsewhere[0], more: elsewhere.length - 1 } : undefined),
    heard: named("heard"),
    noted: briefly("noted"),
    done: briefly("done"),
  };
  const state = PRIORITY.find((one) => holds[one]) ?? "rest";
  return { state, detail: holds[state] ?? { more: 0 } };
}

/** The shown state moves to the wanted one, unless it has not had its dwell and the wanted one is not among those shown at once. */
function settle(m: MarkModel, now: number): MarkModel {
  const want = wanted(m, now);
  /* A brief of the state already shown is drawn now, as a new one of it is: it starts its time from here. */
  if (want.state === m.shown) return { ...m, detail: want.detail, briefs: drawn(m.briefs, want.state, now) };
  if (m.shown !== "rest" && !AT_ONCE.has(want.state) && now - m.shownSince < DWELL_MS) return m;
  return { ...m, shown: want.state, shownSince: now, detail: want.detail, briefs: drawn(m.briefs, want.state, now) };
}

/** A brief state shows for its full time from when it is first drawn, not from when its event came: one that waited out the state before it, or a longer one still going, shows the spec's whole beat and is not lost. */
function drawn(briefs: readonly Brief[], state: MarkState, now: number): readonly Brief[] {
  if (!(state in RETURN_MS)) return briefs;
  return briefs.map((b) => (b.state === state && b.until === Infinity ? { ...b, until: now + RETURN_MS[b.state] } : b));
}

/** What the mark draws at `now`, and when it next changes with no event (0 when it does not). */
export function view(m: MarkModel, now: number): MarkView {
  const held = m.shown !== wanted(m, now).state && m.shown !== "rest" ? [m.shownSince + DWELL_MS] : [];
  const next = [
    ...m.briefs.map((b) => b.until).filter(Number.isFinite),
    ...Object.values(m.runs).filter((r) => r.phase === "heard").map((r) => r.since + DWELL_MS),
    ...held,
  ].filter((at) => at > now);
  return { state: m.shown, ...m.detail, until: next.length ? Math.min(...next) : 0 };
}

export function reduce(m: MarkModel, event: MarkEvent, now: number): MarkModel {
  const live = { ...m, briefs: m.briefs.filter((b) => b.until > now) };
  switch (event.on) {
    case "frame": return settle(frame(live, event.name, event.payload, event.trace, now), now);
    case "rows": return settle({ ...live, rows: event.working }, now);
    case "finished": return settle(live.ended.includes(event.run) ? live : brief(live, "done", { run: event.run }), now);
    case "cards": {
      /* NO PENDING CARD, NO WAITING: a run parked on a card that is no longer there is not waiting for anything. */
      const runs = event.n > 0 ? live.runs : Object.fromEntries(Object.entries(live.runs).filter(([, run]) => run.phase !== "waiting"));
      return settle({ ...live, cards: event.n, runs }, now);
    }
    case "link": return settle({ ...live, offline: event.down }, now);
    case "noted": return settle(brief(live, "noted", { text: event.text }), now);
    case "idle": return settle({ ...live, runs: Object.fromEntries(Object.entries(live.runs).filter(([, run]) => run.phase === "waiting")) }, now);
    case "tick": return settle(live, now);
  }
}
