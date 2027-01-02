/* `useChatTurn.ts`'s `send()`: a connection error that arrives AFTER the turn already
 * settled must not call `reattach()`. Before this fix, the catch checked only whether
 * `liveTrace.current` still held a trace id — which it does until `finally`, well after
 * `done` has already set the turn's real state — so a late socket error under an answer
 * that had already landed flashed "reattaching…" under a turn that was, in fact, over.
 */
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ stream: vi.fn(), follow: vi.fn(), api: vi.fn() }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  stream: mocks.stream,
  follow: mocks.follow,
  api: mocks.api,
}));

import { useChatTurn } from "../src/kernel/lib/useChatTurn";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { asShown, turnSink } from "../src/kernel/lib/turnsink";
import { applyFrame } from "../src/kernel/lib/chatframes";
import TurnInspector from "../src/surfaces/chat/TurnInspector";

import type { Turn } from "../src/kernel/lib/turntypes";

type FrameHandler = (name: string, payload: unknown) => void;

function wrapper({ children }: { children: React.ReactNode }) {
  return <TurnProvider>{children}</TurnProvider>;
}

describe("send(), a late connection error after the turn already ended", () => {
  it("does not reattach — the turn's own state is already the truth, not `reconnecting`",
    async () => {
    mocks.stream.mockImplementation(
      async (_path: string, _body: unknown, onFrame: FrameHandler) => {
        onFrame("done", { status: "ok", output: "It is called the Falcon." });
        // The stream frame arrived and the turn is over; the socket itself still throws
        // on its way down — a proxy timing the connection out, a container recycling.
        throw new Error("socket reset after close");
      });

    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });

    await act(async () => {
      await result.current.send("what is my bike called?", "s1", async () => "s1");
    });

    expect(mocks.follow).not.toHaveBeenCalled();
    const turn = result.current.turns.find((t) => t.session === "s1");
    expect(turn?.state).toBe("done");
    expect(turn?.output).toBe("It is called the Falcon.");
  });

  it("still reattaches a stream that drops before the turn has settled", async () => {
    vi.useFakeTimers();
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      onFrame("done", { status: "ok", output: "It is called the Falcon." });
    });
    mocks.stream.mockImplementation(
      async (_path: string, _body: unknown, onFrame: FrameHandler) => {
        // The run is named and a span has landed, but nothing has finished it yet.
        onFrame("routed", { model: "stub-large", tier: "cheap", ns: "work", rules_fired: [],
                            allowed: true });
        onFrame("span", { kind: "model_call", span_id: "s1", trace_id: "t-dropped",
                          ts: 1, latency_ms: 10, model: "stub-large", provider: "custom" });
        throw new Error("dropped mid-run");
      });

    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });

    const sent = act(async () => {
      await result.current.send("what is my bike called?", "s2", async () => "s2");
    });
    await vi.advanceTimersByTimeAsync(1_000);   // reattach's first backoff delay
    await sent;
    vi.useRealTimers();

    expect(mocks.follow).toHaveBeenCalledTimes(1);
    const turn = result.current.turns.find((t) => t.session === "s2");
    expect(turn?.state).toBe("done");
  });
});

/* A paused turn is not a finished one. `send()`'s `finally` holds the box while a card is pending, and `resume()` carries the paused turn to its second leg, IN PLACE, on
 * `/runs/{trace}/stream`; only THAT settling (or a deny, which has no second leg) lets the box go. A message typed while the card waits is not queued behind it: it goes
 * out at once, and the server closes the card (`supersede_held_runs`), what it held does not run. */
describe("a paused turn holds the box, and resume() carries its second leg", () => {
  it("carries the second leg in place, and lets the box go when it ends", async () => {
    vi.useFakeTimers();
    mocks.stream.mockImplementation(
      async (_path: string, _body: { content: string }, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: "t-pause", message_id: 10 });
        onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }], trace_id: "t-pause" });
      });
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      onFrame("resumed", {});
      onFrame("done", { status: "ok", output: "64°F", message_id: 42, trace_id: "t-pause" });
    });

    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });

    await act(async () => {
      await result.current.send("what's the weather", "s1", async () => "s1");
    });
    expect(result.current.turns.find((t) => t.prompt === "what's the weather")?.state).toBe("paused");
    expect(result.current.busy).toBe(true);

    await act(async () => {
      result.current.resume("t-pause");
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(mocks.follow).toHaveBeenCalledTimes(1);
    const resumed = result.current.turns.find((t) => t.prompt === "what's the weather");
    expect(resumed?.state).toBe("done");
    expect(resumed?.output).toBe("64°F");
    expect(resumed?.answerId).toBe(42);                     // the done frame's message_id
    expect(result.current.busy).toBe(false);
    vi.useRealTimers();
  });

  it("sends a message typed while a card waits at once, and the card is closed, not queued behind", async () => {
    vi.useFakeTimers();
    let calls = 0;
    mocks.stream.mockImplementation(
      async (_path: string, body: { content: string }, onFrame: FrameHandler) => {
        calls += 1;
        if (calls === 1) {
          onFrame("accepted", { trace_id: "t-pause", message_id: 10 });
          onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }], trace_id: "t-pause" });
        } else {
          onFrame("accepted", { trace_id: "t-next", message_id: 11 });
          onFrame("done", { status: "ok", output: `answered: ${body.content}` });
        }
      });

    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await act(async () => {
      await result.current.send("what's the weather", "s1", async () => "s1");
    });

    await act(async () => {
      await result.current.send("never mind, what is the time?", "s1", async () => "s1");
    });

    expect(mocks.stream).toHaveBeenCalledTimes(2);          // it went out, no waiting
    const held = result.current.turns.find((t) => t.prompt === "what's the weather");
    expect(held?.state).toBe("stopped");                    // the card this tab held is closed
    expect(held?.approvals).toEqual([]);
    const sent = result.current.turns.find((t) => t.prompt === "never mind, what is the time?");
    expect(sent?.state).toBe("done");
    expect(sent?.output).toBe("answered: never mind, what is the time?");
    expect(result.current.busy).toBe(false);
    vi.useRealTimers();
  });

  it("a deny lets go of the box with no second leg to follow", async () => {
    vi.useFakeTimers();
    mocks.stream.mockImplementation(
      async (_path: string, _body: { content: string }, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: "t-deny" });
        onFrame("done", { status: "needs_approval", approvals: [{ id: 3 }], trace_id: "t-deny" });
      });

    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });

    await act(async () => {
      await result.current.send("do it", "s1", async () => "s1");
    });
    expect(result.current.busy).toBe(true);

    await act(async () => {
      // `close_denied_run` (`core/security/approvals.py`) ends the run inside the SAME
      // decide request, so `resume()`'s deny path opens no stream at all.
      result.current.resume("t-deny", false);
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(mocks.follow).not.toHaveBeenCalled();
    expect(result.current.busy).toBe(false);
    vi.useRealTimers();
  });

  it("lets a paused trace be followed even while a DIFFERENT conversation is running", async () => {
    vi.useFakeTimers();
    mocks.stream.mockImplementation(
      async (_path: string, body: { content: string }, onFrame: FrameHandler) => {
        if (body.content === "weather") {
          onFrame("accepted", { trace_id: "t-pause2" });
          onFrame("done", { status: "needs_approval", approvals: [{ id: 2 }],
                            trace_id: "t-pause2" });
          return;
        }
        // session "s2"'s own run: deliberately never settles, to stand in for "something
        // else is in flight" while "s1"'s pause is resumed.
        await new Promise(() => {});
      });
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      // A REAL replay always carries the `resumed` frame first — `reopen()`
      // (`core/loop/runbus.py`) publishes it into the ring before the decide route ever
      // answers, so it is always there by the time this GET subscribes.
      onFrame("resumed", {});
      onFrame("done", { status: "ok", output: "sunny", message_id: 7, trace_id: "t-pause2" });
    });

    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });

    await act(async () => {
      await result.current.send("weather", "s1", async () => "s1");
    });
    act(() => { void result.current.send("a long task", "s2", async () => "s2"); });

    await act(async () => {
      // `resume()` checks only `resuming` (per trace) — not `inflight`, which is keyed by
      // CONVERSATION and, right now, holds "s2"'s still-running controller. A guard copied
      // from `watch()`'s would wrongly refuse this call.
      result.current.resume("t-pause2");
      await vi.advanceTimersByTimeAsync(0);
    });

    const resumed = result.current.turns.find((t) => t.prompt === "weather");
    expect(resumed?.state).toBe("done");
    expect(resumed?.output).toBe("sunny");
    vi.useRealTimers();
  });
});

/* A RESUMED TURN SHOWS EACH LEG ONCE, AND SURVIVES A DROPPED CONNECTION.
 *
 * `runbus.follow` (`core/loop/runbus.py`) replays a topic's WHOLE frame ring from the run's
 * start on every subscribe — routed/span/delta/done included, never a tail this call
 * missed — so `resume()`'s own subscription replays every leg this turn already reflects
 * live, not just the leg the tap is waiting on. Applying all of it, as `followRun` correctly
 * does for a cold `watch()`, doubled every step and every token counted before the tap, and
 * left the pause's own "answer" step stranded once the genuinely-new `resumed` frame only
 * undid the freshly-doubled copy of it, not the original.
 */
describe("resume() sees the same replay runbus.follow actually sends", () => {
  it("does not double a single pause's steps or tokens", async () => {
    vi.useFakeTimers();
    mocks.stream.mockImplementation(
      async (_path: string, _body: unknown, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: "t-dedup" });
        onFrame("routed", { model: "stub-large", tier: "cheap", ns: "work", rules_fired: [],
                            allowed: true });
        onFrame("span", { kind: "model_call", span_id: "a1", trace_id: "t-dedup", ts: 1,
                          latency_ms: 10, model: "stub-large", provider: "custom",
                          tokens_in: 10, tokens_out: 5 });
        onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }],
                          trace_id: "t-dedup" });
      });
    // THE REAL SHAPE: a resume's replay is the WHOLE ring, leg 1 included — never just the
    // `resumed` + `done` tail a less honest mock would offer.
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      onFrame("routed", { model: "stub-large", tier: "cheap", ns: "work", rules_fired: [],
                          allowed: true });
      onFrame("span", { kind: "model_call", span_id: "a1", trace_id: "t-dedup", ts: 1,
                        latency_ms: 10, model: "stub-large", provider: "custom",
                        tokens_in: 10, tokens_out: 5 });
      onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }], trace_id: "t-dedup" });
      onFrame("resumed", {});
      onFrame("span", { kind: "model_call", span_id: "a2", trace_id: "t-dedup", ts: 2,
                        latency_ms: 12, model: "stub-large", provider: "custom",
                        tokens_in: 20, tokens_out: 8 });
      onFrame("done", { status: "ok", output: "the answer", trace_id: "t-dedup" });
    });

    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
    await act(async () => {
      await result.current.send("do it", "s1", async () => "s1");
    });
    await act(async () => {
      result.current.resume("t-dedup");
      await vi.advanceTimersByTimeAsync(0);
    });

    const turn = result.current.turns.find((t) => t.prompt === "do it");
    expect(turn?.state).toBe("done");
    expect(turn?.output).toBe("the answer");
    // NOT 40/26 and not three steps: the leg-1 frames the replay repeats are walked past
    // rather than reapplied.
    expect(turn?.tokensIn).toBe(30);
    expect(turn?.tokensOut).toBe(13);
    expect(turn?.steps.filter((s) => s.kind === "model_call")).toHaveLength(2);
    expect(turn?.steps.filter((s) => s.kind === "answer")).toHaveLength(1);
    expect(turn?.trace.filter((line) => line.label === "resumed")).toHaveLength(1);
    vi.useRealTimers();
  });

  it("still shows each leg once when the same run pauses twice", async () => {
    vi.useFakeTimers();
    mocks.stream.mockImplementation(
      async (_path: string, _body: unknown, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: "t-double" });
        onFrame("span", { kind: "model_call", span_id: "a1", trace_id: "t-double", ts: 1,
                          latency_ms: 10, model: "stub-large", provider: "custom",
                          tokens_in: 10, tokens_out: 5 });
        onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }],
                          trace_id: "t-double" });
      });
    let calls = 0;
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      calls += 1;
      // THE RING NEVER FORGETS A LEG: the second resume's own replay starts from the run's
      // start too, now carrying leg 1 AND leg 2 both — this is what a run that pauses twice
      // actually hands back, not a fixture that only ever shows the newest leg.
      onFrame("span", { kind: "model_call", span_id: "a1", trace_id: "t-double", ts: 1,
                        latency_ms: 10, model: "stub-large", provider: "custom",
                        tokens_in: 10, tokens_out: 5 });
      onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }], trace_id: "t-double" });
      onFrame("resumed", {});
      onFrame("span", { kind: "model_call", span_id: "a2", trace_id: "t-double", ts: 2,
                        latency_ms: 12, model: "stub-large", provider: "custom",
                        tokens_in: 20, tokens_out: 8 });
      onFrame("done", { status: "needs_approval", approvals: [{ id: 2 }], trace_id: "t-double" });
      if (calls === 1) return;                   // the first resume's replay stops here
      onFrame("resumed", {});
      onFrame("span", { kind: "model_call", span_id: "a3", trace_id: "t-double", ts: 3,
                        latency_ms: 14, model: "stub-large", provider: "custom",
                        tokens_in: 30, tokens_out: 13 });
      onFrame("done", { status: "ok", output: "final", trace_id: "t-double" });
    });

    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
    await act(async () => {
      await result.current.send("multi-step", "s1", async () => "s1");
    });

    await act(async () => {
      result.current.resume("t-double");
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.turns.find((t) => t.prompt === "multi-step")?.state).toBe("paused");

    await act(async () => {
      result.current.resume("t-double");
      await vi.advanceTimersByTimeAsync(0);
    });
    const turn = result.current.turns.find((t) => t.prompt === "multi-step");
    expect(turn?.state).toBe("done");
    expect(turn?.output).toBe("final");
    expect(turn?.tokensIn).toBe(60);
    expect(turn?.tokensOut).toBe(26);
    expect(turn?.steps.filter((s) => s.kind === "model_call")).toHaveLength(3);
    expect(turn?.steps.filter((s) => s.kind === "answer")).toHaveLength(1);
    expect(turn?.trace.filter((line) => line.label === "resumed")).toHaveLength(2);
    vi.useRealTimers();
  });

  it("reattaches a resumed leg that drops, rather than letting the box go on a run that "
    + "is still going", async () => {
    vi.useFakeTimers();
    mocks.stream.mockImplementation(
      async (_path: string, body: { content: string }, onFrame: FrameHandler) => {
        if (body.content !== "do it") {
          onFrame("done", { status: "ok", output: `answered: ${body.content}` });
          return;
        }
        onFrame("accepted", { trace_id: "t-resume-drop" });
        onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }],
                          trace_id: "t-resume-drop" });
      });
    let calls = 0;
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      calls += 1;
      if (calls === 1) {
        // The second leg starts — and then the connection drops before it says anything else.
        onFrame("resumed", {});
        throw new Error("dropped mid-resume");
      }
      // `reattach()`'s own retry: the run's own honest rebuild, replayed once.
      onFrame("resumed", {});
      onFrame("done", { status: "ok", output: "the answer landed after reattach",
                        trace_id: "t-resume-drop" });
    });

    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await act(async () => {
      await result.current.send("do it", "s1", async () => "s1");
    });
    expect(result.current.busy).toBe(true);

    await act(async () => {
      result.current.resume("t-resume-drop");
      await vi.advanceTimersByTimeAsync(0);
    });
    // DROPPED, NOT SETTLED: the run is still going server-side, so the box must still be
    // held rather than let go on a connection error with no frame behind it.
    expect(result.current.busy).toBe(true);
    expect(result.current.turns.find((t) => t.prompt === "do it")?.state).not.toBe("done");

    await act(async () => {
      // The backoff delay, and every zero-delay timer either side of it.
      await vi.runAllTimersAsync();
    });

    expect(mocks.follow).toHaveBeenCalledTimes(2);
    const turn = result.current.turns.find((t) => t.prompt === "do it");
    expect(turn?.state).toBe("done");
    expect(turn?.output).toBe("the answer landed after reattach");
    expect(result.current.busy).toBe(false);
    vi.useRealTimers();
  });
});

/* STOP DURING A PAUSE STOPS THAT RUN.
 *
 * `send()`'s own `finally` used to clear `liveTrace` and `inflight` even for a turn that
 * parked, so `stop()` (`TurnStore.tsx`) — which reads `liveTrace` to find what to cancel —
 * found nothing at all: it set `stopping: true` and never reached the server, and the
 * Composer went on claiming "the step that is running finishes first" over a card with
 * nothing running. A stop against a PARKED run has no stream to wait for either — the
 * server ends it inside the same transaction that answers the cancel POST — so this settles
 * locally the moment that POST lands, through the one settle helper every other ending uses.
 */
describe("stop() during a pause stops that run", () => {
  it("POSTs the same cancel a live stop uses, settles the turn and clears busy", async () => {
    vi.useFakeTimers();
    mocks.stream.mockImplementation(
      async (_path: string, body: { content: string }, onFrame: FrameHandler) => {
        if (body.content !== "do it") {
          onFrame("done", { status: "ok", output: `answered: ${body.content}` });
          return;
        }
        onFrame("accepted", { trace_id: "t-stop-pause" });
        onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }],
                          trace_id: "t-stop-pause" });
      });
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/runs/t-stop-pause/cancel" && init?.method === "POST") {
        return Promise.resolve({});
      }
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });

    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await act(async () => {
      await result.current.send("do it", "s1", async () => "s1");
    });
    expect(result.current.turns.find((t) => t.prompt === "do it")?.state).toBe("paused");
    // BUSY THROUGH THE PAUSE, as it is today — which is why the Stop button already reads
    // as pressable over a parked card, and the defect was only in what pressing it did.
    expect(result.current.busy).toBe(true);

    await act(async () => {
      result.current.stop();
      await vi.runAllTimersAsync();
    });

    expect(mocks.api).toHaveBeenCalledWith("/runs/t-stop-pause/cancel", { method: "POST" });
    const turn = result.current.turns.find((t) => t.prompt === "do it");
    expect(turn?.state).toBe("stopped");
    // THE CARD GOES DEAD: no approvals left for `PausedForApproval` to render.
    expect(turn?.approvals).toEqual([]);
    expect(result.current.busy).toBe(false);
    expect(result.current.stopping).toBe(false);
    vi.useRealTimers();
  });

  it("surfaces a refused cancel on the card itself, and does not claim the run stopped",
    async () => {
      vi.useFakeTimers();
      mocks.stream.mockImplementation(
        async (_path: string, _body: unknown, onFrame: FrameHandler) => {
          onFrame("accepted", { trace_id: "t-stop-refused" });
          onFrame("done", { status: "needs_approval", approvals: [{ id: 1 }],
                            trace_id: "t-stop-refused" });
        });
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === "/runs/t-stop-refused/cancel" && init?.method === "POST") {
          return Promise.reject(new Error("not_paused"));
        }
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });

      const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"),
                                    { wrapper });
      await act(async () => {
        await result.current.send("do it", "s1", async () => "s1");
      });
      expect(result.current.turns.find((t) => t.prompt === "do it")?.state).toBe("paused");

      await act(async () => {
        result.current.stop();
        await vi.runAllTimersAsync();
      });

      expect(mocks.api).toHaveBeenCalledWith("/runs/t-stop-refused/cancel", { method: "POST" });
      const turn = result.current.turns.find((t) => t.prompt === "do it");
      // NOT `stopped` — the server refused it, so nothing here may claim otherwise.
      expect(turn?.state).toBe("paused");
      // The card is still live: `PausedForApproval` renders off `approvals`, untouched.
      expect(turn?.approvals).toEqual([{ id: 1 }]);
      // AND THE OWNER CAN SEE WHY: the refusal is on the turn, not only in a console.
      expect(turn?.output).toContain("not_paused");
      expect(turn?.output).toContain("still live");
      vi.useRealTimers();
    });
});

/* A DENY LANDS ON ITS PAUSE. A deny opens no second leg for this tab (`resume(…, false)`), so
 * no `resumed` frame ever carries its decision: the decide route's own answer, handed on from
 * the card's tap, is the only account of it. Before this the live tab's pill read "waiting"
 * over a card already answered. */
describe("a deny, folded onto the pause it closed", () => {
  /** The first leg of a held search, exactly as the room streams it: the held call's span
   *  (`allowed: 0`, `needs_approval`) and the parked ending. */
  function heldTurnStream(traceId: string) {
    mocks.stream.mockImplementation(
      async (_path: string, _body: unknown, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: traceId });
        onFrame("span", { kind: "tool_call", span_id: "call-web_search", trace_id: traceId,
                          tool: "web_search", outcome: "held", status: "needs_approval", allowed: 0, says: "",
                          ts: 1, latency_ms: 0, step: 1 });
        onFrame("done", { status: "needs_approval", approvals: [{ id: 473 }],
                          trace_id: traceId,
                          output: "Paused: web_search needs your approval before it can run." });
      });
  }

  function pillOf(turn: Turn): string {
    render(<TurnInspector turn={turn} question={turn.prompt} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("tab", { name: "Tools" }));
    return screen.getByTestId("tool-pill").textContent || "";
  }

  it("the decide route's answer lands on the pause: the pill reads held · denied", async () => {
    vi.useFakeTimers();
    heldTurnStream("t-deny-fold");
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s9"), { wrapper });
    await act(async () => {
      await result.current.send("any recall notice?", "s9", async () => "s9");
    });
    // The plain deny's REAL shape (`close_denied_run`'s arm of `decide_approval`).
    const answered = Promise.resolve({
      id: 473, decision: "denied", resumed: false, trace_id: "t-deny-fold",
      status: "refused", span_id: "call-web_search", decided_at: 1_760_000_001_200,
      decided_via: "single" as const, scope: null,
    });
    await act(async () => {
      result.current.resume("t-deny-fold", false, answered);
      await vi.advanceTimersByTimeAsync(0);
    });
    vi.useRealTimers();

    const turn = result.current.turns.find((t) => t.traceId === "t-deny-fold")!;
    const pause = turn.steps.find((s) => s.kind === "tool_call");
    expect(pause).toMatchObject({ status: "needs_approval", approval_id: 473,
                                  decision: "denied", decided_at: 1_760_000_001_200,
                                  decided_via: "single", scope: null });
    const pill = pillOf(turn);
    expect(pill).toBe("held · denied");
    expect(pill).not.toContain("waiting");
  });

  it("the control: an answer that is not this tap's deny folds nothing, and the card still "
    + "waits", async () => {
    vi.useFakeTimers();
    heldTurnStream("t-deny-withdrawn");
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s10"),
                                  { wrapper });
    await act(async () => {
      await result.current.send("any recall notice?", "s10", async () => "s10");
    });
    // `_withdrawn_if_stale`'s shape: the run moved past the card; no `decision` at all.
    const answered = Promise.resolve({
      id: 473, resumed: false, trace_id: "t-deny-withdrawn", status: "withdrawn",
      reason: "withdrawn: superseded by a later call in the same run",
      note: "This card was withdrawn — a later call in the same run replaced it.",
    });
    await act(async () => {
      result.current.resume("t-deny-withdrawn", false, answered);
      await vi.advanceTimersByTimeAsync(0);
    });
    vi.useRealTimers();

    const turn = result.current.turns.find((t) => t.traceId === "t-deny-withdrawn")!;
    expect(turn.steps.find((s) => s.kind === "tool_call")).not.toHaveProperty("decision");
    expect(pillOf(turn)).toBe("held · waiting approval");
  });
});

/* A DECISION WITH NO PAUSE TO LAND ON IS A HOLE. A reloaded tab picks a run up from its ring
 * (`watch`); when a restart recreated the topic at the resume, the ring starts at `resumed`
 * and holds no pause for the decision to land on, so this tab's steps cannot draw what was
 * decided — they are marked gapped, which is what sends the Timeline to `/trace`. */
describe("a resumed frame whose decision has no pause in the array", () => {
  const DECIDED = { trace_id: "t-ring", approval_id: 7, decision: "approved",
                    decided_at: 1_760_000_001_200, decided_by: "session:3f9a1c2e@127.0.0.1",
                    decided_via: "single", scope: "once" };
  const PAUSE = { kind: "tool_call", span_id: "call-1", trace_id: "t-ring", tool: "web_search",
                  outcome: "held", status: "needs_approval", allowed: 0, says: "", ts: 1, latency_ms: 0,
                  step: 1 };

  async function watched(traceId: string, frames: [string, unknown][]): Promise<Turn> {
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      for (const [name, payload] of frames) onFrame(name, payload);
    });
    const { result } = renderHook(() => useChatTurn("openassist-auto", `w-${traceId}`),
                                  { wrapper });
    await act(async () => {
      result.current.watch(traceId, "any recall notice?");
      await Promise.resolve();
    });
    return result.current.turns.find((t) => t.traceId === traceId)!;
  }

  it("marks the steps gapped", async () => {
    const turn = await watched("t-ring-rolled", [
      ["resumed", { ...DECIDED, trace_id: "t-ring-rolled" }],
      ["done", { status: "ok", output: "Nothing was found.", trace_id: "t-ring-rolled" }],
    ]);
    expect(turn.stepsGap).toBe(true);
  });

  it("the control: with the pause in the ring, the decision lands and nothing is a hole",
    async () => {
    const turn = await watched("t-ring-whole", [
      ["span", { ...PAUSE, trace_id: "t-ring-whole" }],
      ["done", { status: "needs_approval", trace_id: "t-ring-whole" }],
      ["resumed", { ...DECIDED, trace_id: "t-ring-whole" }],
      ["done", { status: "ok", output: "Nothing was found.", trace_id: "t-ring-whole" }],
    ]);
    expect(turn.stepsGap).toBeFalsy();
    expect(turn.steps.find((s) => s.kind === "tool_call")).toMatchObject({
      decision: "approved", scope: "once" });
  });

  it("the control: a crash-recovery resume carries no decision, so no pause is owed",
    async () => {
    const turn = await watched("t-ring-recovery", [
      ["resumed", { trace_id: "t-ring-recovery" }],
      ["done", { status: "ok", output: "Nothing was found.", trace_id: "t-ring-recovery" }],
    ]);
    expect(turn.stepsGap).toBeFalsy();
  });
});

describe("send(), a second message while the first one's conversation is still being made", () => {
  it("is not sent, there being no run yet to take it, and says so by leaving the words to the box", async () => {
    mocks.stream.mockImplementation(
      async (_path: string, _body: unknown, onFrame: FrameHandler) => {
        onFrame("done", { status: "ok", output: "answered" });
      });
    vi.useFakeTimers();
    let release: (v: string | null) => void = () => undefined;
    const first = vi.fn(() => new Promise<string | null>((r) => { release = r; }));
    const second = vi.fn(async () => "s9");
    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
    let firstSend: Promise<void | "kept"> = Promise.resolve();
    await act(async () => { firstSend = result.current.send("one", undefined, first); });
    let kept: void | "kept" = undefined;
    await act(async () => { kept = await result.current.send("two", undefined, second); });
    expect(kept).toBe("kept");
    expect(second).not.toHaveBeenCalled();
    expect(result.current.turns.find((t) => t.prompt === "two")).toBeUndefined();
    await act(async () => { release("s1"); await firstSend; await vi.runAllTimersAsync(); });
    vi.useRealTimers();
    expect(result.current.turns.find((t) => t.prompt === "one")?.state).toBe("done");
  });

  it("lets go of the box when the conversation could not be made", async () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
    await act(async () => { await result.current.send("one", undefined, async () => null); });
    vi.useRealTimers();
    expect(result.current.busy).toBe(false);
  });
});


describe("stop(), on a run that is writing", () => {
  it("a cancel the server refused lets the run go on showing, with every word that arrived while the stop was pending", async () => {
    let emit!: FrameHandler;
    let refuse!: (e: unknown) => void;
    mocks.stream.mockImplementation((_path: string, _body: unknown, onFrame: FrameHandler) => {
      emit = onFrame;
      onFrame("accepted", { trace_id: "t-refused", message_id: 1 });
      onFrame("delta", { label: "answer", block: "b1", text: "Once upon" });
      return new Promise<void>(() => undefined);
    });
    mocks.api.mockImplementation((path: string) => (path === "/runs/t-refused/cancel" ? new Promise((_r, reject) => { refuse = reject; }) : Promise.resolve({})));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s-refused"), { wrapper });
    act(() => { void result.current.send("tell me a story", "s-refused", async () => "s-refused"); });
    await vi.waitFor(() => expect(result.current.turns.find((t) => t.session === "s-refused")?.output).toBe("Once upon"));
    const turn = () => result.current.turns.find((t) => t.session === "s-refused")!;
    act(() => { result.current.stop(); });
    act(() => { emit("delta", { label: "answer", block: "b1", text: " a time" }); });
    expect(asShown(turn()).output).toBe("Once upon");
    await act(async () => { refuse(new Error("refused")); await Promise.resolve(); });
    expect(turn().stop, "the stop is gone with the refusal").toBeUndefined();
    expect(asShown(turn()).output, "the words held back while it was pending are back").toBe("Once upon a time");
    act(() => { emit("delta", { label: "answer", block: "b1", text: ", there was" }); });
    expect(asShown(turn()).output).toBe("Once upon a time, there was");
  });

  it("a stream that reattached after Stop rebuilds the answer from the replay, and a run that carried on with a message ends on it, never blank", () => {
    let turns: Turn[] = [{ key: 1, session: "s", prompt: "q", output: "Once upon", trace: [], state: "running", approvals: [], spent: 0,
                           startedMs: 0, thinking: [], steps: [], stop: "asked", frozen: { output: "Once upon", earlier: [] } } as Turn];
    const setTurns = (u: (prev: Turn[]) => Turn[]) => { turns = u(turns); };
    const sink = { ...turnSink(setTurns, 1), addCost: () => undefined, rememberTrace: () => undefined };
    sink.patch({ state: "running", output: "", earlier: [], streamBlock: undefined });       // what `reattach` does before the replay
    applyFrame("delta", { label: "answer", block: "b1", text: "Once upon a time" }, sink as never);
    expect(asShown(turns[0]!).output, "still the words at the press while it stops").toBe("Once upon");
    applyFrame("done", { status: "cancelled", trace_id: "t", continues: { trace_id: "t2", message_id: 2, text: "and then?" } }, sink as never);
    expect(turns[0]!.state).toBe("done");
    expect(asShown(turns[0]!).output, "the replayed answer, not blank").toBe("Once upon a time");
  });


  it("freezes the words at the press, drops the deltas behind it, and reads Stopped once the server took the cancel", async () => {
    let emit!: FrameHandler;
    let end!: () => void;
    let heard!: (v: unknown) => void;
    mocks.stream.mockImplementation((_path: string, _body: unknown, onFrame: FrameHandler) => {
      emit = onFrame;
      onFrame("accepted", { trace_id: "t-freeze", message_id: 1 });
      onFrame("delta", { label: "answer", block: "b1", text: "Once upon" });
      return new Promise<void>((resolve) => { end = resolve; });
    });
    mocks.api.mockImplementation((path: string) => (path === "/runs/t-freeze/cancel" ? new Promise((resolve) => { heard = resolve; }) : Promise.resolve({})));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s-freeze"), { wrapper });
    let sent!: Promise<unknown>;
    act(() => { sent = result.current.send("tell me a story", "s-freeze", async () => "s-freeze"); });
    await vi.waitFor(() => expect(result.current.turns.find((t) => t.session === "s-freeze")?.output).toBe("Once upon"));
    act(() => { result.current.stop(); });
    act(() => { emit("delta", { label: "answer", block: "b1", text: " a time, more words" }); });
    const turn = () => result.current.turns.find((t) => t.session === "s-freeze")!;
    expect(asShown(turn()).output, "nothing after the press is shown").toBe("Once upon");
    expect(turn().stop).toBe("asked");
    await act(async () => { heard({}); });
    expect(turn().stop, "the cancel was taken").toBe("heard");
    expect(turn().state, "the stream is still closing").toBe("running");
    await act(async () => { emit("done", { status: "cancelled", output: "Stopped.", kept: "Once upon" }); end(); await sent; });
    expect(turn().state).toBe("stopped");
  });
});
