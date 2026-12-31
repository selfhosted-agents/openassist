/* The mark's reducer: frames and the clock in, one of nine states out. Every case drives `reduce` with explicit times, so none depends on a timer. */
import { describe, expect, it } from "vitest";

import { DWELL_MS, fresh, PRIORITY, reduce, RETURN_MS, STATES, view, type MarkEvent, type MarkModel } from "../src/kernel/lib/markstate";

const T = "t1";
const frame = (name: string, payload: Record<string, unknown> = {}): MarkEvent => ({ on: "frame", name, payload: { trace_id: T, ...payload } });
const sent = frame("accepted", { message_id: 7 });
const tool = frame("tool_started", { tool: "web_fetch", span_id: "s1" });
const toolEnd = frame("span", { kind: "tool_call", tool: "web_fetch", status: "ok" });
const done = (status = "ok") => frame("done", { status });

/** Plays events at the times given and returns the model after the last. */
function play(steps: [number, MarkEvent][], from: MarkModel = fresh()): MarkModel {
  return steps.reduce((m, [at, event]) => reduce(m, event, at), from);
}
/** The model with the clock moved on, as `markfeed`'s timer does at `view().until`. */
const tick = (m: MarkModel, now: number) => reduce(m, { on: "tick" }, now);
const at = (m: MarkModel, now: number) => view(tick(m, now), now).state;

describe("the states", () => {
  it("are nine, in the order the spec draws them, and the priority orders the same nine", () => {
    expect(STATES).toHaveLength(9);
    expect([...PRIORITY].sort()).toEqual([...STATES].sort());
    expect(PRIORITY[0]).toBe("offline");
    expect(PRIORITY.at(-1)).toBe("rest");
  });
});

describe("a turn this tab sent", () => {
  it("is heard, then thinking, then working on a tool, then thinking again, then done, then rest", () => {
    let m = play([[0, sent]]);
    expect(view(m, 0).state).toBe("heard");
    m = play([[100, frame("routed", { allowed: true })]], m);
    expect(view(m, 100).state).toBe("heard");
    m = tick(m, 600);
    expect(view(m, 600).state).toBe("thinking");
    m = play([[1000, frame("delta", { label: "answer" })], [1300, tool]], m);
    expect(view(m, 1300).state).toBe("working");
    m = tick(play([[2000, toolEnd]], m), 2000);
    expect(view(m, 2000).state).toBe("thinking");
    m = play([[3000, done()]], m);
    expect(view(m, 3000).state).toBe("done");
    expect(at(m, 3000 + RETURN_MS.done)).toBe("rest");
  });

  it("is thinking, not heard, when it is a run this tab only follows", () => {
    expect(view(play([[0, frame("accepted")]]), 0).state).toBe("thinking");
  });

  it("is thinking on a model call, a thought, a wait, a compaction, a queue and a steer, and working on progress and a stop's finish", () => {
    for (const next of [frame("span", { kind: "model_call" }), frame("span", { kind: "thinking" }), frame("waiting"), frame("compacting", { done: false }), frame("queued"), frame("steer_taken")]) {
      expect(view(play([[0, next]]), 0).state).toBe("thinking");
    }
    for (const next of [frame("tool_progress"), frame("finishing")]) expect(view(play([[0, next]]), 0).state).toBe("working");
  });

  it("is working for a whole beat when a call lasts 50 ms", () => {
    const m = play([[0, frame("routed", { allowed: true })], [1000, tool], [1050, toolEnd]]);
    expect(view(m, 1050).state).toBe("working");
    expect(at(m, 1000 + DWELL_MS - 1)).toBe("working");
    expect(at(m, 1000 + DWELL_MS)).toBe("thinking");
  });

  it("is waiting at once on a pause, and not before the card is gone", () => {
    let m = play([[0, frame("routed", { allowed: true })], [10, tool], [20, done("needs_approval")]]);
    expect(view(m, 20).state).toBe("waiting");
    m = play([[30, { on: "cards", n: 1 }], [5000, { on: "cards", n: 0 }]], m);
    expect(at(m, 5000)).toBe("rest");
  });

  it("is stopped for four seconds when it is cancelled, refused or failed, and says so in its own words", () => {
    const cases: [MarkEvent, string][] = [
      [done("cancelled"), "Stopped"], [done("error"), "Didn't finish"], [done("failed"), "Didn't finish"],
      [frame("error"), "Didn't finish"], [frame("routed", { allowed: false, reason: "this chat is private" }), "Refused: this chat is private"],
    ];
    for (const [event, words] of cases) {
      const m = play([[0, frame("routed", { allowed: true })], [10, event]]);
      expect(view(m, 10)).toMatchObject({ state: "stopped", text: words });
      expect(at(m, 10 + RETURN_MS.stopped - 1)).toBe("stopped");
      expect(at(m, 10 + RETURN_MS.stopped)).toBe("rest");
    }
  });

  it("is not stopped when a stop carried on into the next run", () => {
    const m = play([[0, frame("routed", { allowed: true })], [10, frame("done", { status: "cancelled", continues: { trace_id: "t2" } })]]);
    expect(at(m, DWELL_MS)).toBe("rest");
  });

  it("is noted for 1.6 s after a memory write, once nothing above it holds", () => {
    const early = play([[0, frame("routed", { allowed: true })], [10, frame("span", { kind: "tool_call", tool: "memory_write", status: "ok", input_summary: "Theo starts at the library" })], [700, done()]]);
    expect(view(tick(early, 700), 700)).toMatchObject({ state: "noted", text: "Theo starts at the library" });
    // its time runs from when it is drawn (700), not from the write (10)
    expect(at(early, 700 + RETURN_MS.noted - 1)).toBe("noted");
    // the done that came with it was held behind the note, not lost: it follows
    expect(at(early, 700 + RETURN_MS.noted)).toBe("done");
    expect(at(tick(early, 700 + RETURN_MS.noted), 700 + RETURN_MS.noted + RETURN_MS.done)).toBe("rest");
  });

  it("is not noted by a memory write that failed", () => {
    const m = play([[10, frame("span", { kind: "tool_call", tool: "memory_write", status: "error" })]]);
    expect(at(m, 11)).toBe("thinking");
    expect(at(m, 11 + DWELL_MS)).toBe("thinking");
  });
});

describe("the brief states", () => {
  it("show for their whole time from when they are drawn, not from the event, when the state before them is held for its dwell", () => {
    // thinking is drawn at 0; the answer ends at 100; `done` waits out the dwell and is drawn at 600
    const m = play([[0, frame("routed", { allowed: true })], [100, done()]]);
    expect(view(m, 100).state).toBe("thinking");
    expect(at(m, DWELL_MS)).toBe("done");
    const drawn = tick(m, DWELL_MS);
    expect(at(drawn, DWELL_MS + RETURN_MS.done - 1), "1.2 s of done, not the 0.7 s the dwell left").toBe("done");
    expect(at(drawn, DWELL_MS + RETURN_MS.done)).toBe("rest");
    expect(view(drawn, DWELL_MS).until).toBe(DWELL_MS + RETURN_MS.done);
    // and a note held the same way
    const noted = play([[0, frame("routed", { allowed: true })], [100, { on: "noted", text: "x" }], [150, done()]]);
    expect(at(noted, DWELL_MS)).toBe("noted");
    expect(at(tick(noted, DWELL_MS), DWELL_MS + RETURN_MS.noted - 1)).toBe("noted");
  });

  it("keep a done that came while a note shows, and show it for its whole time when the note ends", () => {
    const m = play([[0, frame("routed", { allowed: true })], [100, { on: "noted", text: "x" }], [150, done()], [DWELL_MS, { on: "tick" }]]);
    const noteEnds = DWELL_MS + RETURN_MS.noted;
    expect(view(m, DWELL_MS).state).toBe("noted");
    expect(at(m, noteEnds - 1), "the done is not lapsing behind the note").toBe("noted");
    const after = tick(m, noteEnds);
    expect(view(after, noteEnds).state).toBe("done");
    expect(at(after, noteEnds + RETURN_MS.done - 1)).toBe("done");
    expect(at(after, noteEnds + RETURN_MS.done)).toBe("rest");
  });

  it("keep a note written during a long answer until the answer is over, then show it for its whole time", () => {
    const m = play([[0, frame("routed", { allowed: true })], [100, { on: "noted", text: "x" }], [10_000, frame("delta")], [30_000, done()]]);
    expect(view(m, 30_000).state, "the note was written 30 s ago and is the first thing said once the answer ends").toBe("noted");
    expect(at(m, 30_000 + RETURN_MS.noted - 1)).toBe("noted");
    const next = tick(m, 30_000 + RETURN_MS.noted);
    expect(view(next, 30_000 + RETURN_MS.noted).state, "the done follows it").toBe("done");
    expect(at(next, 30_000 + RETURN_MS.noted + RETURN_MS.done)).toBe("rest");
  });

  it("show a later brief of the state already shown for its own whole time", () => {
    const m = play([[0, { on: "noted", text: "a" }], [1_000, { on: "noted", text: "b" }]]);
    expect(at(m, 1_000 + RETURN_MS.noted - 1)).toBe("noted");
    expect(at(m, 1_000 + RETURN_MS.noted)).toBe("rest");
  });

  it("return at 1.2, 1.6 and 4 s", () => {
    expect(RETURN_MS).toEqual({ done: 1200, noted: 1600, stopped: 4000 });
    const noted = play([[0, { on: "noted", text: "x" }]]);
    expect(at(noted, 1599)).toBe("noted");
    expect(at(noted, 1600)).toBe("rest");
  });

  it("show a tray row moving to Done as done, unless the stream already said so", () => {
    expect(at(play([[0, { on: "finished", run: "t9" }]]), 0)).toBe("done");
    const m = play([[0, frame("routed", { allowed: true })], [1000, done()], [3000, { on: "finished", run: T }]]);
    expect(at(m, 3000)).toBe("rest");
  });
});

describe("what holds the mark", () => {
  it("is waiting over working, and offline over everything", () => {
    let m = play([[0, frame("routed", { allowed: true })], [10, tool], [20, { on: "cards", n: 1 }]]);
    expect(view(m, 20).state).toBe("waiting");
    m = play([[30, { on: "link", down: true }]], m);
    expect(view(m, 30).state).toBe("offline");
    m = play([[40, { on: "link", down: false }]], m);
    expect(at(m, 40 + DWELL_MS)).toBe("waiting");
  });

  it("is stopped over working, and working over thinking", () => {
    const m = tick(play([[0, frame("routed", { allowed: true })], [700, tool]]), 700);
    expect(view(m, 700).state).toBe("working");
    const other = { on: "frame" as const, name: "routed", payload: { trace_id: "t2" } };
    const cancelled = { on: "frame" as const, name: "done", payload: { trace_id: "t2", status: "cancelled" } };
    expect(view(play([[705, other], [710, cancelled]], m), 710)).toMatchObject({ state: "stopped", by: "t2" });
  });

  it("is a run the tray lists and this tab has no frames for: thinking, named by its row", () => {
    const m = play([[0, { on: "rows", working: ["r1", "r2"] }]]);
    expect(view(m, 0)).toMatchObject({ state: "thinking", by: "r1", more: 1 });
  });

  it("is rest when no run is in flight and no row is working", () => {
    let m = play([[0, frame("routed", { allowed: true })], [10, tool]]);
    m = play([[2000, { on: "idle" }], [2001, { on: "rows", working: [] }]], m);
    expect(at(m, 2001)).toBe("rest");
  });

  it("keeps a waiting run through the idle sweep", () => {
    const m = play([[0, done("needs_spec")], [5000, { on: "idle" }]]);
    expect(at(m, 5000)).toBe("waiting");
  });

  it("names the run that set the state, and counts the others", () => {
    const m = play([[0, frame("routed", { allowed: true })], [700, { on: "frame", name: "tool_started", payload: { trace_id: "t2", tool: "bash" } }]]);
    expect(view(m, 700)).toMatchObject({ state: "working", by: "t2", more: 1, tool: "bash" });
  });

  it("is held for its dwell before a lower state takes over, but never for offline, waiting or stopped", () => {
    const m = play([[0, frame("routed", { allowed: true })], [700, tool], [710, toolEnd]]);
    expect(view(m, 710)).toMatchObject({ state: "working", until: 700 + DWELL_MS });
    expect(view(reduce(m, { on: "link", down: true }, 720), 720).state).toBe("offline");
    expect(view(reduce(m, { on: "cards", n: 1 }, 720), 720).state).toBe("waiting");
  });

  it("says when it next changes, and 0 when it will not", () => {
    expect(view(fresh(), 0).until).toBe(0);
    expect(view(play([[0, { on: "noted" }]]), 0).until).toBe(RETURN_MS.noted);
  });
});
