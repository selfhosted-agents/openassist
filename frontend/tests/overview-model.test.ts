/* What the Overview page holds and makes of a read: new spans added by id, which span is a call, which mark a call leaves on a wall and which marks a wall keeps, which rooms are rows and when
 * they fold, which colour and lane a run takes, and what a run is doing at a moment. Pure: no browser. */
import { describe, expect, it } from "vitest";
import { assignColours, callsOf, crossings, decisionsOf, foldRooms, lanes, lastMarks, markKind, marksOf, mergeSpans, roomOfPlugin, roomState, runViews, spanKey, wallMarks, waitsOf, type Room } from "../src/surfaces/overview/model";
import { buildMap } from "../src/surfaces/overview/map/build";
import { laneOf } from "../src/surfaces/overview/timeline/marks";
import { stripOf } from "../src/surfaces/overview/strip";
import { HEAD, costLine, runStateStatus, runStateWords, spanStatusWord } from "../src/surfaces/overview/words";
import { LANES, LANES_PHONE, READERS_SHOWN, ROOMS_SHOWN, WALL_MARKS, AXIS_RECENT_MS, MIN_AXIS_MS } from "../src/surfaces/overview/scale";
import { BREAK_CLEAR_PX, liveAxis, ticks, xOf } from "../src/surfaces/overview/timeline/axis";
import { wideColumn, narrowColumn } from "../src/kernel/shell/column";
import { fitPx, measure } from "../src/surfaces/overview/map/textfit";
import { HOUR, MIN, NOW, bare, busy, card, crossed, decided, flying, idle, lan, multi, plugin, resetIds, run, span } from "./overview-fixtures";

const DAY = 24 * HOUR;

describe("what the page holds", () => {
  const now = 10 * HOUR;
  const ids = (spans: ReturnType<typeof span>[]) => spans.map((s) => s.id);
  const at = (id: number, ts: number) => ({ ...span(), id, ts });

  it("adds new spans by id, oldest first", () => {
    const have = [at(1, now - 100), at(2, now - 50)];
    expect(ids(mergeSpans(have, [at(3, now - 10), at(2, now - 50)], now, HOUR, 500))).toEqual([1, 2, 3]);
  });

  it("lets a span older than the window go", () => {
    expect(ids(mergeSpans([at(1, now - HOUR - 1)], [at(2, now)], now, HOUR, 500))).toEqual([2]);
  });

  it("keeps the newest of more than the cap it is given", () => {
    const many = Array.from({ length: 12 }, (_, i) => at(i + 1, now));
    expect(ids(mergeSpans([], many, now, HOUR, 5))).toEqual([8, 9, 10, 11, 12]);
  });

  it("is the same list when nothing is new", () => {
    const have = [at(1, now)];
    expect(mergeSpans(have, have, now, HOUR, 500)).toEqual(have);
  });
});

describe("the scale", () => {
  it("is the one the spec names", () => {
    expect([ROOMS_SHOWN, LANES, LANES_PHONE, WALL_MARKS, READERS_SHOWN]).toEqual([8, 4, 3, 5, 2]);
  });
});

describe("a call and its mark", () => {
  it("is one row for a call held and then answered, and says it was held first", () => {
    resetIds();
    const held = span({ span_id: "x", verdict: "held", status: "needs_approval" });
    const answer = span({ span_id: "x", verdict: "allowed", status: "ok" });
    const [call] = callsOf([held, answer]);
    expect(callsOf([held, answer])).toHaveLength(1);
    expect(call!.span.id).toBe(answer.id);
    expect(call!.heldFirst).toBe(true);
    expect(markKind(call!, new Map())).toBe("approved");
  });

  it("reads a hold as waiting, a refusal as refused and a critic's return as sent back, which is not a refusal", () => {
    resetIds();
    const none = new Map();
    const kind = (over: Parameters<typeof span>[0]) => markKind(callsOf([span(over)])[0]!, none);
    expect(kind({ verdict: "held", status: "needs_approval" })).toBe("held");
    expect(kind({ verdict: "denied", status: "denied" })).toBe("denied");
    expect(kind({ verdict: "denied", status: "challenged" })).toBe("sent-back");
    expect(kind({})).toBe("allowed");
  });

  it("is approved when the owner's tap said so, and refused when it said no", () => {
    resetIds();
    const a = span({ span_id: "a" }), b = span({ span_id: "b", verdict: "denied", status: "denied" });
    const decisions = decisionsOf([decided({ span_id: "a", trace_id: "t1", decision: "approved" }), decided({ id: 2, span_id: "b", trace_id: "t1", decision: "denied" })]);
    expect(marksOf(callsOf([a, b]), decisions).map((m) => m.kind)).toEqual(["approved", "denied"]);
  });

  it("is drawn on the door the call went out of: its connector, the edge or the built-in tools", () => {
    resetIds();
    const marks = marksOf(callsOf([span({ origin: "gmail" }), span({ origin: "edge", tool: "web_search" }), span({ origin: "built-in", tool: "memory_search" })]), new Map());
    expect(marks.map((m) => m.room)).toEqual(["gmail", "edge", "built-in"]);
  });
});

describe("what a wall keeps", () => {
  it("is the newest five of a room, oldest first, with the newest refusal always among them", () => {
    resetIds();
    const refusal = span({ ts: NOW - 100_000, verdict: "denied", status: "denied" });
    const later = Array.from({ length: 9 }, (_, i) => span({ ts: NOW - 50_000 + i * 1000 }));
    const marks = wallMarks(marksOf(callsOf([refusal, ...later]), new Map())).get("gmail")!;
    expect(marks).toHaveLength(WALL_MARKS);
    expect(marks.map((m) => m.kind)).toEqual(["denied", "allowed", "allowed", "allowed", "allowed"]);
    expect(marks.slice(1).map((m) => m.t)).toEqual(later.slice(-4).map((s) => s.ts - s.latency_ms));
  });

  it("keeps a list as it is when it is short enough, and cuts nothing it needs", () => {
    expect(lastMarks([{ t: 2 }, { t: 1 }], () => false)).toEqual([{ t: 1 }, { t: 2 }]);
  });
});

describe("what crossed", () => {
  it("is what each call's window held, the web the edge fetched for a call and the connections no call owns; a call the broker could not be asked about draws nothing", () => {
    resetIds();
    const spans = [
      span({ crossed: [crossed("gmail.googleapis.com", NOW), crossed("evil.example", NOW + 5, { allowed: false, reason: "not on the list", bytes_in: null, bytes_out: null })] }),
      span({ origin: "edge", tool: "web_fetch", host: "example.com", outcome: "broker-fetched" }),
      span({ origin: "ledger", crossed: null }),
    ];
    const between = [{ host: "x.example", allowed: true, reason: "", error: "", bytes_in: 1, bytes_out: 2, opened_ms: NOW, closed_ms: null, outlived: true, room: "r-1", plugin: "github", trace_id: null, span_id: null, tool: null }];
    const got = crossings(spans, between);
    expect(got.map((c) => `${c.room}:${c.host}:${c.allowed}`)).toEqual(["gmail:gmail.googleapis.com:true", "gmail:evil.example:false", "edge:example.com:true", "github:x.example:true"]);
    expect(got[3]!.open).toBe(true);
    expect(got[0]!.bytes).toBe(13_200);
  });
});

describe("the rooms", () => {
  const rooms = (n: number): Room[] => Array.from({ length: n }, (_, i) => roomOfPlugin(plugin(`p${i}`, i % 3 === 0 ? { hosts: [], lan: [lan(`p${i}.lan`, "10.0.0.1")] } : i % 3 === 1 ? {} : { hosts: [], secrets: [] })));

  it("stay rows up to the limit", () => {
    const { kept, groups } = foldRooms(rooms(ROOMS_SHOWN), () => 0, () => false);
    expect([kept.length, groups.length]).toEqual([ROOMS_SHOWN, 0]);
  });

  it("fold past it, the least recent first, into one row for each group, and the rows never pass the limit", () => {
    const all = rooms(12);
    const { kept, groups } = foldRooms(all, (r) => Number(r.key.slice(1)), () => false);
    expect(kept.length + groups.length).toBeLessThanOrEqual(ROOMS_SHOWN);
    expect(groups.length).toBeGreaterThan(0);
    expect(groups.every((g) => g.members && g.members.length > 0 && g.members.every((m) => m.group === g.group))).toBe(true);
    expect(kept.length + groups.flatMap((g) => g.members!).length).toBe(12);
    const keptKeys = kept.map((r) => Number(r.key.slice(1)));
    const folded = groups.flatMap((g) => g.members!).map((r) => Number(r.key.slice(1)));
    expect(Math.min(...keptKeys)).toBeGreaterThan(Math.max(...folded));
  });

  it("keep a busy room whatever its age", () => {
    const all = rooms(12);
    const { kept } = foldRooms(all, (r) => Number(r.key.slice(1)), (r) => r.key === "p0");
    expect(kept.map((r) => r.key)).toContain("p0");
  });

  it("are lan with a pin, public with hosts and sealed with neither", () => {
    expect(rooms(3).map((r) => r.group)).toEqual(["lan", "public", "sealed"]);
  });

  it("read as busy, idle or stopped, and as not known where the broker could not be asked", () => {
    const up = roomOfPlugin(plugin("a", { live: true })), down = roomOfPlugin(plugin("b"));
    expect(roomState(up, new Set(), true)).toBe("idle");
    expect(roomState(up, new Set(["a"]), true)).toBe("busy");
    expect(roomState(down, new Set(), true)).toBe("stopped");
    expect(roomState(down, new Set(), false)).toBe("unknown");
  });

  it("read of a moment in the past by what was in flight then and not by what is up now: busy only for a call under way, up if it had made one, else not known", () => {
    const live = roomOfPlugin(plugin("a", { live: true, busy: true }));
    expect(roomState(live, new Set(), true, new Set())).toBe("unknown");
    expect(roomState(live, new Set(), true, new Set(["a"]))).toBe("idle");
    expect(roomState(live, new Set(["a"]), true, new Set(["a"]))).toBe("busy");
  });
});

describe("the runs", () => {
  it("keep a colour while others come and go, and a reader wears its parent's", () => {
    const a = run({ trace_id: "a", started_ts: 1 }), b = run({ trace_id: "b", started_ts: 2 }), kid = run({ trace_id: "k", parent_trace_id: "a", started_ts: 3 });
    const first = assignColours([a, b, kid], new Map());
    expect([first.get("a"), first.get("b"), first.has("k")]).toEqual([1, 2, false]);
    const c = run({ trace_id: "c", started_ts: 4 });
    const later = assignColours([b, c], first);
    expect([later.get("b"), later.get("c")]).toEqual([2, 1]);
  });

  it("fold to the lanes that fit, waiting first, and all of them when asked", () => {
    const views = ["a", "b", "c", "d", "e", "f"].map((id, i) => ({ run: run({ trace_id: id, started_ts: i }), phase: id === "a" ? ("waiting" as const) : i < 3 ? ("done" as const) : ("running" as const) }));
    const folded = lanes(views, LANES, false);
    expect(folded.shown).toHaveLength(LANES);
    expect(folded.folded).toHaveLength(2);
    expect(folded.shown.map((v) => v.run.trace_id)).toContain("a");
    expect(lanes(views, LANES_PHONE, false).shown).toHaveLength(LANES_PHONE);
    expect(lanes(views, LANES, true)).toEqual({ shown: views, folded: [] });
  });

  it("are waiting while a card is open for them, and going or done by the run's own state", () => {
    const world = multi(NOW);
    const colours = assignColours(world.runs, new Map());
    const views = runViews(world, colours, NOW, false, 15_000);
    const by = (t: string) => views.find((v) => v.run.trace_id === t)!;
    expect(by("r3").phase).toBe("waiting");
    expect(by("r1").phase).toBe("running");
    expect(by("r1").readers.map((k) => k.run.trace_id)).toEqual(["r1b"]);
    expect(by("r1").refused).toBe(1);
    expect(views.map((v) => v.run.trace_id)).not.toContain("r1a");
  });

  it("show the waits of the past too: a run waits between the card filed and the tap", () => {
    const waits = waitsOf({ needs: [card(1, { requested_at: NOW - 10 })], decided: [decided({ trace_id: "t1", requested_at: NOW - 100, decided_at: NOW - 50 })] });
    expect(waits).toHaveLength(2);
    expect(waits.map((w) => w.to)).toEqual([null, NOW - 50]);
  });

  it("know a reader in flight by the bus", () => {
    const world = { ...multi(NOW), flying: [flying("r1", { last: "routed" })] };
    const v = runViews(world, assignColours(world.runs, new Map()), NOW, false, 0).find((x) => x.run.trace_id === "r1")!;
    expect(v.flying?.last).toBe("routed");
  });
});

describe("the fixtures hold what the tests say they do", () => {
  it("has twelve rooms in the busy day, and nothing live in the idle one", () => {
    expect(busy(NOW).plugins).toHaveLength(12);
    expect(idle(NOW).runs.filter((r) => r.live)).toEqual([]);
    expect(spanKey(span())).toMatch(/\|s/);
  });
});

describe("the lanes that fold", () => {
  const view = (id: string, over: Partial<{ phase: "waiting" | "readers" | "running" | "done"; refused: number; flying: unknown; started: number }> = {}) =>
    ({ run: run({ trace_id: id, started_ts: over.started ?? 0 }), phase: over.phase ?? ("running" as const), refused: over.refused ?? 0, flying: over.flying ?? null });

  it("fold the finished and the quiet first, and never a run that waits on you or has a refusal", () => {
    const all = [view("old-refused", { refused: 1, started: 1 }), view("quiet-job", { started: 2 }), view("done-a", { phase: "done", started: 3 }), view("in-call", { flying: {}, started: 4 }),
                 view("waiting", { phase: "waiting", started: 5 }), view("done-b", { phase: "done", started: 6 })];
    const got = lanes(all, LANES, false);
    expect(got.shown.map((v) => v.run.trace_id)).toEqual(["old-refused", "quiet-job", "in-call", "waiting"]);
    expect(got.folded.map((v) => v.run.trace_id)).toEqual(["done-a", "done-b"]);
  });

  it("show every waiting run and refused one even past the limit, and fold only what is left", () => {
    const all = [view("a", { phase: "waiting" }), view("b", { phase: "waiting" }), view("c", { refused: 2 }), view("d", { refused: 1 }), view("e", { phase: "waiting" }), view("quiet")];
    expect(lanes(all, LANES, false).shown.map((v) => v.run.trace_id)).toEqual(["a", "b", "c", "d", "e"]);
    expect(lanes(all, LANES, false).folded.map((v) => v.run.trace_id)).toEqual(["quiet"]);
  });
});

describe("what the header says of the asks in a past moment", () => {
  const asked = (at: number): number => buildMap({ read: multi(NOW), spans: multi(NOW).spans, at, scrubbed: true, colours: new Map(), roomsOpen: false }).asked;

  it("counts the asks filed by then, answered or not, and says so", () => {
    expect(asked(NOW - 200_000)).toBe(0);
    expect(asked(NOW - 60_000)).toBe(1);            // the one answered at -103 s was filed at -110 s; the card still waiting is filed at -30 s
    expect(asked(NOW - 20_000)).toBe(2);
    expect(HEAD.asked(1)).toBe("you had been asked once by then");
    expect(HEAD.asked(2)).toBe("you had been asked twice by then");
    expect(HEAD.asked(3)).toBe("you had been asked 3 times by then");
  });
});

describe("a run waiting on you is not working", () => {
  /** A held plan: parked a week ago, no card filed for it (the plan is answered in the chat), and still the run's status says it waits. */
  const stale = () => run({ trace_id: "plan", title: "Plan, without running anything", state: "waiting", status: "needs_spec", live: true, started_ts: NOW - 7 * DAY, ended_ts: NOW - 7 * DAY + 5_000 });
  const map = (read: ReturnType<typeof bare>) => buildMap({ read, spans: read.spans, at: NOW, scrubbed: false, colours: assignColours(read.runs, new Map()), roomsOpen: false });

  it("reads as waiting by its own status, with no card and however old, and is not counted as working", () => {
    const read = { ...bare(NOW), runs: [stale()] };
    const [view] = runViews(read, assignColours(read.runs, new Map()), NOW, false, 15_000);
    expect(view!.phase).toBe("waiting");
    expect(map(read).working).toBe(0);
  });

  it("does not hold the map out of quiet: the day's marks and crossings draw, and the run stays on it as waiting", () => {
    const read = { ...idle(NOW), runs: [stale()] };
    const got = map(read);
    expect(got.quiet).toBe(true);
    expect(got.runs.map((s) => s.view.phase)).toEqual(["waiting"]);
    expect(got.rows.some((r) => r.smoke.length > 0)).toBe(true);
  });

  it("is quiet no longer once a run is going, and counts only the runs that are going", () => {
    const read = { ...bare(NOW), runs: [stale(), run({ trace_id: "go", state: "running", status: "running", live: true, started_ts: NOW - 20_000, ended_ts: null })] };
    const got = map(read);
    expect([got.quiet, got.working]).toEqual([false, 1]);
  });

  it("is counted out of the working runs of a busy page, a card or not", () => {
    expect(map(multi(NOW)).working).toBe(4);            // five top-level runs, one of them held on a card
    expect(map(busy(NOW)).working).toBe(3);             // six, three of them held
  });

  it("makes the run that is only waiting for a reader waiting too, when the reader waits on you", () => {
    const parent = run({ trace_id: "p", state: "running", status: "running", live: true, started_ts: NOW - 60_000, ended_ts: null });
    const reader = run({ trace_id: "k", state: "waiting", status: "needs_approval", live: true, parent_trace_id: "p", depth: 1, started_ts: NOW - 50_000, ended_ts: null });
    const read = { ...bare(NOW), runs: [parent, reader], needs: [card(1, { trace_id: "k", span_id: "h" })] };
    const [view] = runViews(read, assignColours(read.runs, new Map()), NOW, false, 15_000);
    expect([view!.phase, view!.readers[0]!.phase]).toEqual(["waiting", "waiting"]);
    const going = { ...read, runs: [parent, { ...reader, state: "running" as const, status: "running" }], needs: [] };
    expect(runViews(going, assignColours(going.runs, new Map()), NOW, false, 15_000)[0]!.phase).toBe("readers");
  });

  it("is going while the bus says it is in a call, whatever a stale status says: the live frame outranks the row", () => {
    const read = { ...bare(NOW), runs: [stale()], flying: [flying("plan", { last: "routed" })] };
    const [view] = runViews(read, assignColours(read.runs, new Map()), NOW, false, 15_000);
    expect(view!.phase).toBe("running");
  });

  it("is a held run with no card when it is waiting and no card is open for it or its readers, and only then", () => {
    const readers = (read: ReturnType<typeof bare>) => map(read).held;
    expect(readers({ ...bare(NOW), runs: [stale()] })).toBe(1);
    expect(readers({ ...bare(NOW), runs: [stale()], needs: [card(1, { trace_id: "plan", span_id: "x" })] })).toBe(0);
    expect(readers(multi(NOW))).toBe(0);                  // the held call of the busy page has its card
    expect(readers({ ...bare(NOW), runs: [run({ trace_id: "go", state: "running", status: "running", live: true, started_ts: NOW - 20_000, ended_ts: null })] })).toBe(0);
  });

  it("is waiting in the past only by the cards of the time: the status is of now", () => {
    const read = { ...bare(NOW), runs: [stale()] };
    const past = runViews(read, assignColours(read.runs, new Map()), NOW - 7 * DAY + 1_000, true, 0);
    expect(past.map((v) => v.phase)).toEqual(["running"]);
  });
});

describe("a waiting run in its lane", () => {
  const ctx = (read: ReturnType<typeof multi>) => ({ read, spans: read.spans, cut: NOW });
  const viewOf = (read: ReturnType<typeof multi>, trace: string) => runViews(read, assignColours(read.runs, new Map()), NOW, false, Infinity).find((v) => v.run.trace_id === trace)!;

  it("has an open amber band from the moment it parked when no card is filed for it, and no 'run ended' tick, since it has not ended", () => {
    const parked = run({ trace_id: "plan", state: "waiting", status: "needs_spec", live: true, started_ts: NOW - 10 * MIN, ended_ts: NOW - 9 * MIN });
    const read = { ...bare(NOW), runs: [parked] };
    const marks = laneOf(viewOf(read as ReturnType<typeof multi>, "plan"), ctx(read as ReturnType<typeof multi>)).marks;
    const band = marks.find((m) => m.kind === "band");
    expect([band?.open, band?.a, band?.b]).toEqual([true, NOW - 9 * MIN, NOW]);
    expect(marks.some((m) => m.label === "run ended")).toBe(false);
  });

  it("draws one band, the card's, when a card is filed", () => {
    const read = multi(NOW);
    const marks = laneOf(viewOf(read, "r3"), ctx(read)).marks;
    expect(marks.filter((m) => m.kind === "band" && m.open)).toHaveLength(1);
  });

  it("draws the 'run ended' tick under the calls, so a call that ends with the run can be pressed", () => {
    const done = run({ trace_id: "t1", started_ts: NOW - 4_000, ended_ts: NOW - 1_000 });
    const read = { ...bare(NOW), runs: [done], spans: [span({ trace_id: "t1", kind: "model_call", provider: "freellm", model: "m", tool: null, origin: null, ts: NOW - 1_000, latency_ms: 900 })] };
    const marks = laneOf(viewOf(read as ReturnType<typeof multi>, "t1"), ctx(read as ReturnType<typeof multi>)).marks;
    const ended = marks.findIndex((m) => m.label === "run ended"), model = marks.findIndex((m) => m.kind === "model");
    expect(ended).toBeGreaterThanOrEqual(0);
    expect(ended).toBeLessThan(model);
  });
});

describe("the runs earlier today", () => {
  it("are the day's runs that are not a lane of the strip, from the same rows the count comes from", () => {
    const read = multi(NOW);                              // 12 since midnight, five of them on the strip
    const strip = stripOf(read, read.spans, assignColours(read.runs, new Map()), NOW, false);
    expect(strip.earlier).toBe(7);
    expect(strip.earlierRuns.map((r) => r.trace_id)).toEqual(["e1", "e2", "e3", "e4", "e5", "e6", "e7"]);
    expect(strip.views.map((v) => v.run.trace_id)).toEqual(expect.not.arrayContaining(["e1"]));
  });

  it("do not lose a place to a lane that began before midnight: only the lanes of the day come off the day's count", () => {
    const m = multi(NOW);
    const overnight = run({ trace_id: "night", title: "Overnight watch", state: "running", status: "running", live: true, started_ts: m.spend.since - HOUR, ended_ts: null });
    const read = { ...m, runs: [...m.runs, overnight] };
    const strip = stripOf(read, read.spans, assignColours(read.runs, new Map()), NOW, false);
    expect(strip.views.map((v) => v.run.trace_id)).toContain("night");
    expect(strip.earlier).toBe(7);
    expect(strip.earlierRuns).toHaveLength(7);
  });

  it("are none in a replay", () => {
    const read = multi(NOW);
    const strip = stripOf(read, read.spans, assignColours(read.runs, new Map()), NOW, true);
    expect([strip.earlier, strip.earlierRuns]).toEqual([0, []]);
  });
});

describe("axis", () => {
  describe("the axis", () => {
    it("shows ninety seconds when nothing is older, so a call of a second is a bar", () => {
      const axis = liveAxis(NOW, HOUR, null, NOW - 8 * HOUR, false);
      expect(NOW - axis.start).toBe(MIN_AXIS_MS);
      expect(MIN_AXIS_MS).toBeLessThanOrEqual(90_000);
      expect(axis.compressed).toBe(false);
    });

    it("widens to the oldest recent run and no further than the hour", () => {
      expect(NOW - liveAxis(NOW, HOUR, NOW - 4 * 60_000, NOW - 8 * HOUR, false).start).toBe(4 * 60_000 + 10_000);
      expect(NOW - liveAxis(NOW, HOUR, NOW - 3 * HOUR, NOW - 8 * HOUR, false).start).toBe(HOUR);
      expect(AXIS_RECENT_MS).toBe(10 * 60_000);
    });

    it("compresses the day before it into the left of the strip only when there is a day before it", () => {
      const axis = liveAxis(NOW, HOUR, NOW - 4 * 60_000, NOW - 8 * HOUR, true);
      expect(axis.compressed).toBe(true);
      expect(xOf(axis, axis.start)).toBeCloseTo(axis.segs[0]!.x1);
      expect(liveAxis(NOW, HOUR, NOW - 4 * 60_000, NOW - 5 * 60_000, true).compressed).toBe(false);
    });

    it("keeps every label clear of the break, whatever the width and the time of day: 32 px for a clock time, 40 for one with seconds", () => {
      expect(BREAK_CLEAR_PX).toEqual({ clock: 32, seconds: 40 });
      // Every second of a minute, so the first label past the break falls at each distance from it that a live page meets.
      for (let shift = 0; shift < 60_000; shift += 1_000) {
        const now = NOW + shift;
        const axis = liveAxis(now, HOUR, now - 4 * 60_000, now - 8 * HOUR, true);
        for (const width of [400, 640, 900, 1100]) {
          const brk = axis.segs[1]!.x0 * width;
          for (const t of ticks(axis, width, now)) {
            expect(Math.abs(t.f * width - brk), `${width} at +${shift} ms`).toBeGreaterThanOrEqual(t.seconds ? 40 : 32);
          }
        }
      }
    });
  });

  describe("the page column", () => {
    it("is the content area's whole width for the Overview and the prototype's for the rest", () => {
      expect(wideColumn("/overview")).toBe(true);
      expect(wideColumn("/overview/")).toBe(true);
      expect(wideColumn("/today")).toBe(false);
      expect(wideColumn("/chat")).toBe(false);
      expect(narrowColumn("/overview")).toBe(false);
    });
  });
});

describe("state words", () => {
  describe("runStateWords", () => {
    it("says a run parked for the owner as waiting on them, with what it waits for", () => {
      expect(runStateWords("waiting", "needs_approval")).toBe("waiting on you · a card is waiting for your tap");
      expect(runStateWords("waiting", "needs_spec")).toBe("waiting on you · it needs your answer before it goes on");
    });

    it("says the other states as a person would, and a failure with its reason in words", () => {
      expect(runStateWords("ok", "ok")).toBe("finished");
      expect(runStateWords("running", "running")).toBe("working");
      expect(runStateWords("cancelled", "cancelled")).toBe("stopped");
      expect(runStateWords("failed", "error:rate_limited")).toBe("failed · rate limited");
      expect(runStateWords("unknown", "")).toBe("not recorded");
    });

    it("never prints a word the server wrote: a state it does not know is said as not known", () => {
      expect(runStateWords("something_new", "x_y")).toBe("not known");
    });
  });

  describe("spanStatusWord", () => {
    it("says what became of an allowed call as a person would, and a status it has no word for as nothing", () => {
      expect(spanStatusWord("ok")).toBe("ran");
      expect(spanStatusWord("error")).toBe("failed");
      expect(spanStatusWord(null)).toBeNull();
      expect(spanStatusWord("a_status_nobody_worded")).toBeNull();
    });

    it("leaves a held or refused call to its verdict, which already says it", () => {
      for (const status of ["needs_approval", "parked", "denied", "challenged"]) expect(spanStatusWord(status), status).toBeNull();
    });
  });

  describe("runStateStatus", () => {
    it("words a run the page holds no view of (one scrubbed back to before it began) as the lane would, never as the key the server wrote", () => {
      expect(runStateStatus({ state: "ok" })).toBe("done");
      expect(runStateStatus({ state: "cancelled" })).toBe("stopped");
      expect(runStateStatus({ state: "failed" })).toBe("failed");
      expect(runStateStatus({ state: "waiting" })).toBe("waiting on you");
      expect(runStateStatus({ state: "running" })).toBe("running");
      expect(runStateStatus({ state: "unknown" })).toBe("ended");
    });
  });

  describe("costLine", () => {
    it("says $0 only for a call that stayed here, and not priced for one that left for an endpoint declared free or recorded no place", () => {
      const call = { kind: "model_call" as const, provider: "custom", status: "ok", cost: 0, tokens_in: 900, cache_read: 2_800, tokens_out: 40 };
      expect(costLine({ ...call, on_machine: true })).toBe("$0.00 · stayed on this machine");
      expect(costLine({ ...call, on_machine: false })).toBe("not priced · it left this machine for an endpoint declared free of charge");
      expect(costLine({ ...call, on_machine: null })).toBe("not priced · where it ran is not recorded");
      expect(costLine({ ...call, on_machine: false, cost: 0.0012 })).toBe("$0.0012");
      expect(costLine({ ...call, on_machine: false, tokens_in: 0, cache_read: 0, tokens_out: 0 })).toBe("none recorded");
    });
  });
});

describe("textfit", () => {
  const TITLE = "Any messages worth replying to, given what I planned for this week?";

  describe("fitting a title", () => {
    it("keeps all of it where there is room", () => {
      expect(fitPx(TITLE, 2000, 13, 600)).toBe(TITLE);
    });

    it("cuts it with an ellipsis to the width it is given, and a wider column keeps more", () => {
      const narrow = fitPx(TITLE, 220, 13, 600);
      const wide = fitPx(TITLE, 400, 13, 600);
      expect(narrow.endsWith("…") && wide.endsWith("…")).toBe(true);
      expect(measure(narrow, 13, 600, false)).toBeLessThanOrEqual(220);
      expect(measure(wide, 13, 600, false)).toBeLessThanOrEqual(400);
      expect(wide.length).toBeGreaterThan(narrow.length);
      expect(TITLE.startsWith(narrow.slice(0, -1))).toBe(true);
    });

    it("writes out a character that acts before it measures, as the card does", () => {
      expect(fitPx("a‮b", 2000, 13)).toBe("a\\u202eb");
    });

    it("is an ellipsis alone where nothing fits", () => {
      expect(fitPx(TITLE, 1, 13, 600)).toBe("…");
    });
  });
});
