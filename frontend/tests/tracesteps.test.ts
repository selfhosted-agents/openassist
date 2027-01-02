/* The client's trace reducer, against the same fixture the Python side pins
 * (`tests/test_trace.py::test_the_wire_fixture_is_what_the_generator_writes_today`).
 * `deploy/wire-contract.py` writes `frames` (what the bus published) and `trace` (what
 * `steps_of` reads back) from ONE canonical run; a reducer over `frames` must produce
 * `trace.steps`, or the client and the server have quietly drawn two different pictures of
 * the same turn.
 */
import { describe, expect, it } from "vitest";

import { reduce } from "../src/kernel/lib/tracesteps";

import fixture from "./fixtures/wire/turn-trace.json";

import type { TraceStep } from "../src/contract/wire";

/** `ts` is never compared: the reducer's prompt step is stamped with this tab's own clock,
 *  and a `done`/`error` frame carries no server timestamp for the moment the run settled
 *  (see `tracesteps.ts`'s own note on `applyDone`). `span_id` on a `thinking` step would be
 *  the one field a sloppy implementation could leak from the span it came from — the type
 *  has no such key, so this only ever strips it defensively. `timings` is no longer stripped:
 *  `span_frame` sets it live off the same `Event.timings` the stored reading carries, so the
 *  fixture's `span-leg-1` agrees on both sides and this proves it. */
function normalize(steps: TraceStep[]): unknown {
  return JSON.parse(JSON.stringify(steps, function replacer(key, value) {
    if (key === "ts") return undefined;
    /* Stored-only: a live frame cannot say whether its text will be kept. */
    if (key === "retention") return undefined;
    /* Stored-only: the wall a pause was held under is its card's row (`core/reads/trace.py`), which no span frame carries; a live tab holds the card
       itself, and the panel reads the stored record once the turn settles (`TurnInspector.tsx`). */
    if ((key === "rule" || key === "why") && (this as { kind?: string }).kind === "tool_call") return undefined;
    if (key === "span_id" && (this as { kind?: string }).kind === "thinking") return undefined;
    return value;
  }));
}

describe("the client's trace reducer", () => {
  it("builds the same steps `steps_of` does, from the frames a live turn actually streams", () => {
    const prompt = (fixture.trace.steps[0] as { text: string }).text;
    const built = reduce(fixture.frames as [string, unknown][], prompt);
    expect(normalize(built)).toEqual(normalize(fixture.trace.steps as TraceStep[]));
  });

  it("is not fooled by a resumed pause: the trailing needs_-status answer is undone", () => {
    const paused: [string, unknown][] = [
      ["span", { kind: "tool_call", span_id: "call-1", tool: "x", outcome: "held", status: "needs_approval",
                allowed: 0, says: "" }],
      ["done", { status: "needs_approval", output: "Waiting for you to approve it." }],
    ];
    const held = reduce(paused, "do the thing");
    expect(held.at(-1)?.kind).toBe("answer");

    const resumed = reduce([...paused, ["resumed", {}],
      ["span", { kind: "tool_call", span_id: "call-1", tool: "x", outcome: "ran", status: "ok", allowed: 1,
                says: "done" }],
      ["done", { status: "ok", output: "Done." }]], "do the thing");
    expect(resumed.map((s) => s.kind)).toEqual(["prompt", "tool_call", "tool_call", "answer"]);
    expect(resumed.at(-1)).toMatchObject({ kind: "answer", status: "ok", text: "Done." });
  });

  it("a resumed frame's decision lands on the pause it answered, not on a new step", () => {
    const paused: [string, unknown][] = [
      ["span", { kind: "tool_call", span_id: "call-1", tool: "x", outcome: "held", status: "needs_approval",
                allowed: 0, says: "" }],
      ["done", { status: "needs_approval", output: "Waiting for you to approve it." }],
    ];
    const resumed = reduce([...paused, ["resumed", {
      approval_id: 7, decision: "approved", decided_at: 1_700_000_000_000,
      decided_by: "you", decided_via: "single", scope: "once",
    }]], "do the thing");
    // No new step for the decision — the pause step itself is the only `tool_call` here,
    // and the `needs_`-status answer above it is still undone the same way.
    expect(resumed.map((s) => s.kind)).toEqual(["prompt", "tool_call"]);
    expect(resumed[1]).toMatchObject({
      status: "needs_approval", approval_id: 7, decision: "approved",
      decided_at: 1_700_000_000_000, decided_by: "you", decided_via: "single", scope: "once",
    });
  });

  it("a crash-recovery resume carries no decision, so it folds nothing onto the pause", () => {
    const paused: [string, unknown][] = [
      ["span", { kind: "tool_call", span_id: "call-1", tool: "x", outcome: "held", status: "needs_approval",
                allowed: 0, says: "" }],
    ];
    const resumed = reduce([...paused, ["resumed", {}]], "do the thing");
    expect(resumed[1]).not.toHaveProperty("decision");
    expect(resumed[1]).not.toHaveProperty("approval_id");
  });

  it("an error frame ends the steps with an answer carrying the exception, as the run row "
    + "does", () => {
    // `runbus.launch`'s crash arm: the exception in `error`, the sentence in `output`, the
    // word in `reason`. The answer step's `text` is `runs.output`, and `settle_run` writes the
    // exception there, so the live step carries the same text a reopened trace will — the
    // sentence is the bubble's (`chatframes.ts`), not the step's.
    const built = reduce([
      ["span", { kind: "model_call", span_id: "m1", model: "stub-large", provider: "custom",
                 ts: 1, latency_ms: 10, status: "ok" }],
      ["error", { error: "RuntimeError: boom", reason: "crash",
                  output: "This turn stopped on an unexpected error (RuntimeError: boom)." }],
    ], "do the thing");
    expect(built.at(-1)).toEqual({ seq: 2, kind: "answer", ts: null,
                                   text: "RuntimeError: boom", status: "error" });
  });

  it("does not turn a delta into a step", () => {
    const built = reduce([
      ["delta", { label: "answer", channel: "answer", text: "hello" }],
      ["delta", { label: "intent", says: "reading your question" }],
    ], "hi");
    expect(built.map((s) => s.kind)).toEqual(["prompt"]);
  });

  it("carries a chain's skipped member as its own step, ahead of the model that answered",
    () => {
    const skip = { kind: "model_skip", span_id: "s0", model: "gemini-3.6-pro",
                   provider: "custom", ts: 1_000, latency_ms: 0,
                   input_summary: JSON.stringify({ model: "custom/gemini-3.6-pro",
                                                    status: 429, reason: "rate-limited",
                                                    unavailable_until: null }) };
    const call = { kind: "model_call", span_id: "s1", model: "gemini-3.6-flash",
                   provider: "custom", tokens_in: 640, tokens_out: 172, cost: 0,
                   latency_ms: 2_100, ts: 3_100 };
    const built = reduce([["span", skip], ["span", call]], "weather in Fernhollow");
    expect(built.map((s) => s.kind)).toEqual(["prompt", "model_skip", "model_call"]);
    const skipped = built[1];
    expect(skipped).toMatchObject({ kind: "model_skip", model: "gemini-3.6-pro",
                                    provider: "custom" });
    // `model_skip` carries no `allowed` narrower than the span sent — this pins that the
    // reducer does not invent one, the same way `_call_step` does not server-side.
    expect((skipped as { allowed?: unknown }).allowed ?? null).toBeNull();
    expect((skipped as { input_summary?: string }).input_summary).toContain("rate-limited");
  });

  it("inserts a memory step right after prompt when the routed frame carries one", () => {
    const items = [
      { path: "memory/2026-09-01.md", line_no: 3, claim: "a claim", bytes: 40,
        reason: "hit" as const, score: -1.5 },
    ];
    const built = reduce([
      ["routed", { ns: "work", tier: "cheap", started_ts: 500, memory: items }],
      ["span", { kind: "model_call", span_id: "s1", model: "m", provider: "custom",
                tokens_in: 1, tokens_out: 1, cost: 0, latency_ms: 1, ts: 600 }],
    ], "hi");
    expect(built.map((s) => s.kind)).toEqual(["prompt", "memory", "model_call"]);
    expect(built[1]).toMatchObject({ kind: "memory", items, bytes: 40, count: 1 });
  });

  it("adds no memory step when the routed frame's memory is null or empty", () => {
    const withNull = reduce([["routed", { ns: "work", tier: "cheap", memory: null }]], "hi");
    expect(withNull.map((s) => s.kind)).toEqual(["prompt"]);

    const withEmpty = reduce([["routed", { ns: "work", tier: "cheap", memory: [] }]], "hi");
    expect(withEmpty.map((s) => s.kind)).toEqual(["prompt"]);
  });

  it("reports bytes as null, not 0, when nothing in the list is sized", () => {
    // A `"pinned"` row carried from before this item shape existed: only `path` and
    // `reason` survive — the same "unsizable, not a confident zero" rule
    // `core/reads/runs.py`'s `memory_bytes` follows.
    const items = [{ path: "gone.md", reason: "pinned" as const }];
    const built = reduce([
      ["routed", { ns: "work", tier: "cheap", memory: items }],
    ], "hi");
    expect(built[1]).toMatchObject({ kind: "memory", bytes: null, count: 1 });
  });

  it("carries a bash call's isolated:false onto the step, and omits it where no claim was made", () => {
    const frames: [string, unknown][] = [
      ["span", { kind: "tool_call", span_id: "c1", tool: "bash", outcome: "ran", status: "ok", allowed: 1,
                says: "exit 0\nok", isolated: false }],
      ["span", { kind: "tool_call", span_id: "c2", tool: "memory_search", outcome: "ran", status: "ok",
                allowed: 1, says: "x" }],
    ];
    const steps = reduce(frames, "go").filter((s) => s.kind === "tool_call");
    expect((steps[0] as { isolated?: boolean }).isolated).toBe(false);
    expect("isolated" in steps[1]).toBe(false);
  });

  it("carries the platform's notice for a sign-in or folder failure onto the step, and omits it on every other call", () => {
    const notice = { kind: "credential", code: "credential_refused", plugin: "github", tool: "search_issues", what: "GitHub rejected the token.", fix: { label: "Replace token", href: "/plugins/github" } };
    const frames: [string, unknown][] = [
      ["span", { outcome: "failed", kind: "tool_call", span_id: "c1", tool: "mcp__github__search_issues", status: "error", allowed: 1, says: "x", reason: "credential_refused", notice }],
      ["span", { outcome: "ran", kind: "tool_call", span_id: "c2", tool: "memory_search", status: "ok", allowed: 1, says: "x" }],
    ];
    const steps = reduce(frames, "go").filter((s) => s.kind === "tool_call");
    expect((steps[0] as { notice?: unknown }).notice).toEqual(notice);
    expect("notice" in steps[1]).toBe(false);
  });

  it("carries the box a bash call ran in onto the step, and omits it where there is none", () => {
    const frames: [string, unknown][] = [
      ["span", { kind: "tool_call", span_id: "c1", tool: "bash", outcome: "ran", status: "ok", allowed: 1,
                says: "exit 0\nok", isolated: true, box: "0123456789abcdef" }],
      ["span", { kind: "tool_call", span_id: "c2", tool: "bash", outcome: "ran", status: "ok", allowed: 1,
                says: "exit 0\nok", isolated: false }],
    ];
    const steps = reduce(frames, "go").filter((s) => s.kind === "tool_call");
    expect((steps[0] as { box?: string }).box).toBe("0123456789abcdef");
    expect("box" in steps[1]).toBe(false);
  });

  it("types a reopened step's box the same as the live one", () => {
    const reopened: TraceStep = {
      seq: 1, kind: "tool_call", ts: 0, span_id: "c1", parent_id: null, tool: "bash",
      input: null, says: "", outcome: "ran", allowed: 1, status: "ok", latency_ms: 0, step: 1, isolated: true,
      box: "0123456789abcdef",
    };
    expect(reopened.kind === "tool_call" && reopened.box).toBe("0123456789abcdef");
  });

  it("types a reopened step's isolated the same as the live one", () => {
    const reopened: TraceStep = {
      seq: 1, kind: "tool_call", ts: 0, span_id: "c1", parent_id: null, tool: "bash",
      input: null, says: "", outcome: "ran", allowed: 1, status: "ok", latency_ms: 0, step: 1, isolated: false,
    };
    expect(reopened.kind === "tool_call" && reopened.isolated).toBe(false);
  });
});
