/* `reattach()` (runfollow.ts): a dropped stream, rejoined. `runbus.follow` replays its
 * ring from the very first frame on every subscribe (`core/loop/runbus.py`), so a second
 * reconnect that just kept appending to what the first had already built would double every
 * span in between — this is the fix, tested directly rather than through the whole hook.
 */
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ follow: vi.fn() }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  follow: mocks.follow,
}));

import { reattach } from "../src/kernel/lib/useChatTurn";
import { promptStep } from "../src/kernel/lib/tracesteps";

import type { TraceStep } from "../src/contract/wire";

type FrameHandler = (name: string, payload: unknown) => void;

function turnFixture() {
  let steps: TraceStep[] = [promptStep("what is my bike called?", 0)];
  let stepsGap: boolean | undefined;
  const sink = {
    patch: (change: Record<string, unknown>) => {
      if ("stepsGap" in change) stepsGap = change.stepsGap as boolean;
    },
    trace: () => {},
    addThinking: () => {},
    addStream: () => {},
    addUse: () => {},
    addStep: (update: (s: TraceStep[]) => TraceStep[]) => { steps = update(steps); },
  };
  return { sink, steps: () => steps, gap: () => stepsGap };
}

describe("reattach", () => {
  it("rebuilds from each replay's own start, so a second reconnect does not double the first's steps", async () => {
    vi.useFakeTimers();
    const turn = turnFixture();
    let call = 0;
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      call += 1;
      if (call === 1) {
        // The ring's replay from its own start, as far as this attempt got before dropping
        // again.
        onFrame("span", { kind: "model_call", span_id: "a", ts: 1, latency_ms: 10,
                          model: "stub-large", provider: "custom" });
        throw new Error("dropped mid-replay");
      }
      // The SAME ring, replayed again from its own start (`runbus.follow` never resumes
      // from a tail) — now with the run's remaining frames too.
      onFrame("span", { kind: "model_call", span_id: "a", ts: 1, latency_ms: 10,
                        model: "stub-large", provider: "custom" });
      onFrame("span", { kind: "tool_call", span_id: "b", parent_id: "a", ts: 2, tool: "memory_search",
                        says: "1 file(s) match", outcome: "ran", allowed: 1, status: "ok", latency_ms: 5 });
      onFrame("done", { status: "ok", output: "It is called the Falcon." });
    });

    const controller = new AbortController();
    const settled = reattach("t-reconnect", controller.signal, turn.sink);
    await vi.advanceTimersByTimeAsync(1_000);   // first backoff delay: attempt 1 runs and drops
    await vi.advanceTimersByTimeAsync(2_000);   // second backoff delay: attempt 2 runs and finishes
    await settled;
    vi.useRealTimers();

    expect(mocks.follow).toHaveBeenCalledTimes(2);
    const kinds = turn.steps().map((s) => s.kind);
    // Exactly one model_call and one tool_call — not two of either, which is what
    // appending the second replay on top of the first's partial build would have left.
    expect(kinds).toEqual(["prompt", "model_call", "tool_call", "answer"]);
    // A replay that saw the whole run clears the gap note.
    expect(turn.gap()).toBe(false);
  });

  it("leaves the gap set when the ring rolled and the replay is a surviving tail, not the whole run",
    async () => {
    vi.useFakeTimers();
    const turn = turnFixture();
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      onFrame("lost", { frames: 12, reason: "the replay ring rolled" });
      onFrame("done", { status: "ok", output: "It is called the Falcon." });
    });

    const controller = new AbortController();
    const settled = reattach("t-rolled", controller.signal, turn.sink);
    await vi.advanceTimersByTimeAsync(1_000);
    await settled;
    vi.useRealTimers();

    expect(turn.gap()).toBe(true);
  });

  /* A RING RECREATED AT THE RESUME (a restart) starts at `resumed`: the replay has no pause
   * for that frame's decision to land on, and nothing sends a `lost` frame about it. The
   * rebuild is missing a step it knows it should have, so the gap stays set rather than
   * being cleared by the replay's own ending. */
  it("keeps the gap when the replay's decision had no pause to land on", async () => {
    vi.useFakeTimers();
    const turn = turnFixture();
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      onFrame("resumed", { trace_id: "t-recreated", approval_id: 7, decision: "approved",
                           decided_at: 1_760_000_001_200, decided_by: "session:3f9a1c2e@127.0.0.1",
                           decided_via: "single", scope: "once" });
      onFrame("done", { status: "ok", output: "It is called the Falcon." });
    });

    const controller = new AbortController();
    const settled = reattach("t-recreated", controller.signal, turn.sink);
    await vi.advanceTimersByTimeAsync(1_000);
    await settled;
    vi.useRealTimers();

    expect(turn.gap()).toBe(true);
  });

  it("the control: a replay that holds the pause lands the decision and clears the gap",
    async () => {
    vi.useFakeTimers();
    const turn = turnFixture();
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      onFrame("span", { kind: "tool_call", span_id: "call-1", tool: "web_search",
                        outcome: "held", status: "needs_approval", allowed: 0, says: "", ts: 1, latency_ms: 0 });
      onFrame("done", { status: "needs_approval" });
      onFrame("resumed", { trace_id: "t-whole", approval_id: 7, decision: "approved",
                           decided_at: 1_760_000_001_200, decided_via: "single",
                           scope: "once" });
      onFrame("done", { status: "ok", output: "It is called the Falcon." });
    });

    const controller = new AbortController();
    const settled = reattach("t-whole", controller.signal, turn.sink);
    await vi.advanceTimersByTimeAsync(1_000);
    await settled;
    vi.useRealTimers();

    expect(turn.gap()).toBe(false);
    expect(turn.steps().find((s) => s.kind === "tool_call")).toMatchObject({
      decision: "approved" });
  });
});

describe("afterStreamBroke", () => {
  it("shows a server's refusal of the turn in its own sentence, not as an unreachable assistant", async () => {
    const { afterStreamBroke } = await import("../src/kernel/lib/runfollow");
    const { ApiError } = await import("../src/kernel/lib/api");
    const said: Record<string, unknown>[] = [];
    const sink = { ...turnFixture().sink, patch: (change: Record<string, unknown>) => { said.push(change); } };

    await afterStreamBroke(new ApiError(422, "x/none is not a model any provider lists, so this turn did not run."), false, undefined,
      sink as never, new AbortController().signal);

    expect(said).toEqual([{ state: "failed", output: "x/none is not a model any provider lists, so this turn did not run." }]);
  });
});
