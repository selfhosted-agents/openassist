/* A message sent while the agent works is sent to the run, not put in a line: the one chat route answers `steered` (the run took it), the bubble reads
 * Sending, then Sent, then Read when the loop's own `steer_taken` says so. A run that had just ended answers `accepted` and the server runs the message as a new turn;
 * a run that is not answering says so and the words stay in the box; a run stopped with a message waiting hands over to the next run, and this tab follows it in
 * place. Nothing waits in the browser. */
import { act, renderHook, waitFor, render, cleanup, fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { useChatTurn, followRun, reattach } from "../src/kernel/lib/useChatTurn";
import { mergeThread } from "../src/surfaces/chat/merge";
import { Thread } from "../src/surfaces/chat/Thread";
import type { Message, Turn, TraceLine } from "../src/kernel/lib/turntypes";
import { ApiError } from "../src/kernel/lib/api";
import { promptStep } from "../src/kernel/lib/tracesteps";
import type { TraceStep } from "../src/contract/wire";
import { dropHolds, HOLD_MS, setHoldMs } from "../src/kernel/lib/decidehold";
import { PausedForApproval } from "../src/surfaces/chat/Turn";

const mocks = vi.hoisted(() => ({ stream: vi.fn(), follow: vi.fn(), api: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  stream: mocks.stream,
  follow: mocks.follow,
  api: mocks.api,
}));

type FrameHandler = (name: string, payload: unknown) => void;

function wrapper({ children }: { children: React.ReactNode }) {
  return <TurnProvider>{children}</TurnProvider>;
}

/** A first message whose run stays open until `end()`: its handler is how the run's own frames arrive. */
function runningTurn() {
  const held: { frames?: FrameHandler; end: () => void } = { end: () => {} };
  const calls: { path: string; body: Record<string, unknown> }[] = [];
  const answers: Array<(onFrame: FrameHandler) => void | Promise<void>> = [];
  mocks.stream.mockImplementation(async (path: string, body: Record<string, unknown>, onFrame: FrameHandler) => {
    calls.push({ path, body });
    if (calls.length === 1) {
      held.frames = onFrame;
      onFrame("accepted", { trace_id: "t-run", message_id: 1 });
      await new Promise<void>((resolve) => { held.end = resolve; });
      return;
    }
    await answers.shift()?.(onFrame);
  });
  return { held, calls, answers };
}

async function start(result: { current: ReturnType<typeof useChatTurn> }) {
  let first!: Promise<void | "kept">;
  await act(async () => { first = result.current.send("summarise every folder", "s1", async () => "s1"); });
  expect(result.current.turns[0]?.state).toBe("running");
  return { first };                                                      // wrapped: a bare promise returned from an async function would be awaited, and the run is still going
}

beforeEach(() => { mocks.stream.mockReset(); mocks.follow.mockReset(); mocks.api.mockReset(); });

describe("a message sent while the agent works", () => {
  it("goes to the same chat route with an id of its own, and reads Sent and then Read, never queued", async () => {
    const { held, calls, answers } = runningTurn();
    answers.push((onFrame) => onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: true, session: "s1" }));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    const { first } = await start(result);

    let sent: unknown;
    await act(async () => { sent = await result.current.send("only 2026", "s1", async () => "s1"); });

    expect(sent).toBeUndefined();
    expect(calls[1]!.path).toBe("/sessions/s1/chat");
    expect(calls[1]!.body.content).toBe("only 2026");
    expect(String(calls[1]!.body.client_msg_id)).toMatch(/^c/);
    expect(result.current.turns).toHaveLength(1);                       // one turn: the message is drawn inside it, not as a second turn waiting
    expect(result.current.turns[0]!.steers).toEqual([
      expect.objectContaining({ text: "only 2026", state: "sent", messageId: 2 })]);
    expect(result.current.turns[0]!.steers![0]!.trusted).toBeUndefined();   // confirmed is the ordinary case and says nothing

    await act(async () => { held.frames!("steer_taken", { trace_id: "t-run", message_ids: [2], skipped_calls: [] }); });
    expect(result.current.turns[0]!.steers![0]!.state).toBe("read");
    expect(result.current.turns[0]!.state).toBe("running");              // the same run carries on

    await act(async () => { held.frames!("done", { status: "ok", output: "done", trace_id: "t-run" }); held.end(); await first; });
    expect(result.current.busy).toBe(false);
  });

  it("is Read even when the run's `steer_taken` arrives before the door's `steered`", async () => {
    const { held, answers } = runningTurn();
    answers.push(async (onFrame) => {
      held.frames!("steer_taken", { trace_id: "t-run", message_ids: [2], skipped_calls: [] });
      onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: true, session: "s1" });
    });
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);

    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });

    expect(result.current.turns[0]!.steers![0]!.state).toBe("read");
    await act(async () => { held.end(); });
  });

  it("says when the sentinel did not confirm it as the owner's own words, and still sends it", async () => {
    const { held, answers } = runningTurn();
    answers.push((onFrame) => onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: false, session: "s1" }));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);

    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });

    expect(result.current.turns[0]!.steers![0]).toMatchObject({ state: "sent", trusted: false });
    await act(async () => { held.end(); });
  });

  it("is a new turn on the server when the run had just ended (`accepted`): the bubble is withdrawn from the old turn, nothing is lost", async () => {
    const { held, answers } = runningTurn();
    answers.push((onFrame) => onFrame("accepted", { trace_id: "t-next", message_id: 3 }));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);

    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });

    expect(result.current.turns[0]!.steers ?? []).toEqual([]);
    await act(async () => { held.end(); });
  });

  it("stays in the box when the run is not answering: the server says so (`queued` with a reason) and wrote nothing", async () => {
    const { held, answers } = runningTurn();
    answers.push((onFrame) => onFrame("queued", { trace_id: "t-run", reason: "agent_not_responding", note: "Not delivered yet." }));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);

    let sent: unknown;
    await act(async () => { sent = await result.current.send("only 2026", "s1", async () => "s1"); });

    expect(sent).toBe("kept");
    expect(result.current.turns[0]!.steers ?? []).toEqual([]);
    await act(async () => { held.end(); });
  });

  it("marks the bubble Not sent when the door cannot be reached, with the words still in it", async () => {
    const { held, answers } = runningTurn();
    answers.push(() => { throw new Error("offline"); });
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);

    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });

    expect(result.current.turns[0]!.steers).toEqual([expect.objectContaining({ text: "only 2026", state: "failed" })]);
    await act(async () => { held.end(); });
  });

  it("sends a bubble that was not sent again under the id it had, in the same bubble, so a message the server already saved is one message", async () => {
    const { held, calls, answers } = runningTurn();
    answers.push(() => { throw new Error("offline"); });
    answers.push((onFrame) => onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: true, session: "s1", duplicate: true }));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);
    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });
    const failed = result.current.turns[0]!.steers![0]!;
    expect(failed.state).toBe("failed");

    await act(async () => { await result.current.send(failed.text, "s1", async () => "s1", { clientMsgId: failed.id }); });

    expect(calls[2]!.body.client_msg_id).toBe(calls[1]!.body.client_msg_id);
    expect(calls[2]!.body.client_msg_id).toBe(failed.id);
    expect(result.current.turns[0]!.steers).toEqual([expect.objectContaining({ id: failed.id, text: "only 2026", state: "sent" })]);
    await act(async () => { held.end(); });
  });

  it("keeps the words in the box while the conversation is still being made: there is no run to take them", async () => {
    let release!: (id: string) => void;
    mocks.stream.mockImplementation(async () => {});
    const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
    const making = new Promise<string>((resolve) => { release = resolve; });
    let first!: Promise<void | "kept">;
    await act(async () => { first = result.current.send("one", undefined, () => making); });

    let second: unknown;
    await act(async () => { second = await result.current.send("two", undefined, async () => "other"); });

    expect(second).toBe("kept");
    await act(async () => { release("s9"); await first; });
  });

  it("is withdrawn with the door's DELETE, and leaves the thread when it worked", async () => {
    const { held, answers } = runningTurn();
    answers.push((onFrame) => onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: true, session: "s1" }));
    mocks.api.mockResolvedValue({ withdrawn: true });
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);
    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });

    await act(async () => { await result.current.withdraw("s1", 2); });

    expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/steers/2", { method: "DELETE" });
    expect(result.current.turns[0]!.steers ?? []).toEqual([]);
    await act(async () => { held.end(); });
  });
});

describe("two tabs on one conversation", () => {
  it("shows a message the other tab sent inside the running turn, as Sent and then Read, from the run's own frames", async () => {
    const { held } = runningTurn();
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await start(result);

    await act(async () => { held.frames!("steered", { trace_id: "t-run", message_id: 5, trusted: true, text: "from the phone" }); });

    expect(result.current.turns).toHaveLength(1);
    expect(result.current.turns[0]!.steers).toEqual([expect.objectContaining({ text: "from the phone", state: "sent", messageId: 5 })]);

    await act(async () => { held.frames!("steer_taken", { trace_id: "t-run", message_ids: [5], skipped_calls: [] }); });
    expect(result.current.turns[0]!.steers![0]!.state).toBe("read");
    await act(async () => { held.end(); });
  });
});

describe("a run stopped with a message waiting", () => {
  it("is carried on by the next run in the same flow: one turn per run, this tab follows it, and the first ends on a quiet marker", async () => {
    const { held, answers } = runningTurn();
    answers.push((onFrame) => onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: true, session: "s1" }));
    mocks.follow.mockImplementation(async (path: string, onFrame: FrameHandler) => {
      onFrame("accepted", { trace_id: "t-next", message_id: 3 });
      onFrame("done", { status: "ok", output: "2026 only", trace_id: "t-next" });
    });
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    mocks.api.mockResolvedValue({ status: "cancelling" });
    const { first } = await start(result);
    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });
    await act(async () => { result.current.stop(); });
    expect(result.current.stopping).toBe(true);                         // Esc was pressed: the box says it is being cut

    await act(async () => {
      held.frames!("done", { status: "cancelled", output: "stopped by you", trace_id: "t-run", continues: { trace_id: "t-next", message_id: 3, text: "only 2026" },
                             stopped: { cut: [], let_finish: [], children: 0, interrupted: true, says: "Interrupted to read your message." } });
      held.end();
      await first;
    });

    expect(mocks.follow).toHaveBeenCalledWith("/runs/t-next/stream", expect.any(Function), expect.anything());
    const [stopped, next] = result.current.turns;
    expect(stopped).toMatchObject({ state: "done", continues: { traceId: "t-next", messageId: 3, text: "only 2026" },
                                    stopped: { interrupted: true, says: "Interrupted to read your message." } });
    expect(stopped!.output).toBe("");                                   // no "stopped" sentence: the flow did not stop
    expect(next).toMatchObject({ prompt: "only 2026", state: "done", output: "2026 only", traceId: "t-next" });
    expect(stopped!.steers ?? []).toEqual([]);                         // its unread bubble is now the next turn's question, drawn once
    expect(result.current.busy).toBe(false);
    expect(result.current.stopping).toBe(false);
  });

  it("is not being stopped itself: while it runs the box says Stop again and is busy", async () => {
    const { held, answers } = runningTurn();
    answers.push((onFrame) => onFrame("steered", { trace_id: "t-run", message_id: 2, trusted: true, session: "s1" }));
    let release!: () => void;
    mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
      onFrame("accepted", { trace_id: "t-next", message_id: 3 });
      await new Promise<void>((resolve) => { release = resolve; });
      onFrame("done", { status: "ok", output: "ok", trace_id: "t-next" });
    });
    mocks.api.mockResolvedValue({ status: "cancelling" });
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    const { first } = await start(result);
    await act(async () => { await result.current.send("only 2026", "s1", async () => "s1"); });
    await act(async () => { result.current.stop(); });

    await act(async () => {
      held.frames!("done", { status: "cancelled", output: "stopped by you", trace_id: "t-run", continues: { trace_id: "t-next", message_id: 3, text: "only 2026" } });
      held.end();
      await Promise.resolve();
    });
    await waitFor(() => expect(mocks.follow).toHaveBeenCalled());

    expect(result.current.busy).toBe(true);
    expect(result.current.stopping).toBe(false);
    await act(async () => { release(); await first; });
  });
});

describe("live order", () => {
  type FrameHandler = (name: string, payload: unknown) => void;

  class Watcher {
    observe() {}
    disconnect() {}
    unobserve() {}
  }

  const wrapper = ({ children }: { children: React.ReactNode }) => <TurnProvider>{children}</TurnProvider>;

  const Q = "Explain how a refrigerator keeps food cold.";
  const FIRST = "A refrigerator moves heat out of the box with a refrigerant that is compressed, cooled, expanded and warmed again, which takes a good many words to say properly.";
  const STEER = "Actually, keep it under 100 words please.";
  const SECOND = "It pumps heat out of the box with a refrigerant.";
  /** The one answer the run stores when it read the message after it had answered: what it had said, and what it said after (`core/agent/turn.py`, `_folded`). */
  const BOTH = `${FIRST}\n\n${SECOND}`;
  /** That answer as the reader reads it: its paragraphs' words, run together by `textContent`. */
  const ONE = `assistant: ${FIRST}${SECOND}`;

  const ROUTED = { ns: "work", tier: "cheap", adapter: "provider:x", model: "claude/haiku", allowed: true, local_only: false, rules_fired: [], goal: "", compiler: "passthrough" };
  const CALL = { kind: "model_call", trace_id: "t1", provider: "ollama-local", model: "qwen2.5:7b-instruct", status: "ok", cost: 0, ts: 1 };
  const word = (block: string, text: string) => ({ label: "answer", channel: "answer", block, text });
  /** Stored rows are stamped by the server's clock and live turns by this tab's: in a real conversation the rows of a run come after the turn began, so they do here. */
  const BASE = Date.now() + 100_000;
  const at = (n: number) => BASE + n * 1_000;

  function message(extra: Partial<Message>): Message {
    return { id: 1, seq: 0, role: "user", content: "", created_ms: at(1), ...extra } as Message;
  }

  /** What a reader reads, in order: each question, each message sent mid-run with its quiet line, each answer, and the line a Stop or an interrupt leaves under one. Nothing about how the turn was drawn. */
  function transcript(root: HTMLElement): string[] {
    return [...root.querySelectorAll('[data-testid="asked"], [data-testid="steer"], [data-testid="steer-state"], [data-testid="interrupted"], [data-testid="stop-says"], .answer-type')].map((el) => {
      const id = el.getAttribute("data-testid");
      if (id === "steer-state") return `  (${el.getAttribute("data-state")})`;
      if (id === "interrupted" || id === "stop-says") return `  [${id === "interrupted" ? "interrupted" : "stopped"}] ${(el.textContent ?? "").trim()}`;
      const text = (el.textContent ?? "").replace(/\s+/g, " ").trim();
      return id === "asked" || id === "steer" ? `you: ${text}` : `assistant: ${text}`;
    });
  }

  /** The thread as `Chat.tsx` draws it: the tab's turns merged with the rows it last read (`served`, which may be older than the turns). */
  function screen(turns: Turn[], served: Message[] = []) {
    const { shown, messages } = mergeThread(turns, served, "s1", undefined);
    return (
      <MemoryRouter>
        <Thread messages={messages} turns={shown} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
  }

  /** The screen mounted inside `act`, so the reads it makes of its own (the forks and tasks under an answer) settle before the test looks. */
  async function mount(node: React.ReactElement) {
    let view!: ReturnType<typeof render>;
    await act(async () => { view = render(node); });
    return view;
  }

  /** A first message whose run stays open until `end()`; later calls to the chat route are the steers, answered by `answers`. */
  function openRun() {
    const held: { frames?: FrameHandler; end: () => void } = { end: () => {} };
    const calls: { path: string; body: Record<string, unknown> }[] = [];
    const answers: Array<(onFrame: FrameHandler) => void | Promise<void>> = [];
    mocks.stream.mockImplementation(async (path: string, body: Record<string, unknown>, onFrame: FrameHandler) => {
      calls.push({ path, body });
      if (calls.length === 1) {
        held.frames = onFrame;
        onFrame("accepted", { trace_id: "t1", message_id: 1, session: "s1" });
        await new Promise<void>((resolve) => { held.end = resolve; });
        return;
      }
      await answers.shift()?.(onFrame);
    });
    return { held, calls, answers };
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.stream.mockReset(); mocks.follow.mockReset(); mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      if (path === "/providers") return Promise.resolve({ providers: [] });
      if (path.endsWith("/cancel")) return Promise.resolve({ status: "cancelling" });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  /** Send the first message and the steer: the run's own topic tells the tab about the steer as the door takes it (`steered`, with the id the tab gave it). */
  async function steered(hook: { current: ReturnType<typeof useChatTurn> }, run: ReturnType<typeof openRun>, messageId = 2) {
    let first!: Promise<void | "kept">;
    await act(async () => { first = hook.current.send(Q, "s1", async () => "s1"); });
    run.answers.push((onFrame) => onFrame("steered", { trace_id: "t1", message_id: messageId, trusted: true, session: "s1" }));
    return { first, sendSteer: async () => {
      await act(async () => { await hook.current.send(STEER, "s1", async () => "s1"); });
      const id = String(run.calls[1]!.body.client_msg_id);
      await act(async () => { run.held.frames!("steered", { trace_id: "t1", message_id: messageId, client_msg_id: id, trusted: true, text: STEER }); });
    } };
  }

  describe("a message the agent read after it had answered", () => {
    const stored = [
      message({ id: 1, seq: 0, content: Q }),
      message({ id: 2, seq: 1, content: STEER, trace_id: "t1", kind: "steer", steer: "read", created_ms: at(2) }),
      message({ id: 4, seq: 2, role: "assistant", content: BOTH, trace_id: "t1", status: "ok", created_ms: at(3) }),
    ];

    async function replay() {
      const run = openRun();
      const { result } = renderHook(() => useChatTurn("openassist-auto", false, "s1"), { wrapper });
      const { first, sendSteer } = await steered(result, run);
      const view = await mount(screen(result.current.turns));
      const paint = () => act(async () => { view.rerender(screen(result.current.turns)); });
      const frame = async (name: string, payload: unknown) => { await act(async () => { run.held.frames!(name, payload); }); await paint(); return transcript(view.container); };
      return { run, result, first, sendSteer, view, frame, paint };
    }

    it("keeps the answer it had given and goes on with it under the message, one answer, as the run goes", async () => {
      const live = await replay();
      await live.frame("routed", ROUTED);
      await live.frame("delta", word("b1", FIRST));
      await live.frame("span", { ...CALL, span_id: "m1" });
      await live.sendSteer();
      await live.paint();
      expect(transcript(live.view.container), "sent while it writes: below what is being written").toEqual([`you: ${Q}`, `assistant: ${FIRST}`, `you: ${STEER}`, "  (sent)"]);

      expect(await live.frame("steer_taken", { trace_id: "t1", message_ids: [2], skipped_calls: [], answered: true })).toEqual(
        [`you: ${Q}`, `you: ${STEER}`, "  (read)", `assistant: ${FIRST}`]);

      expect(await live.frame("delta", word("b2", "It pumps heat"))).toEqual(
        [`you: ${Q}`, `you: ${STEER}`, "  (read)", `assistant: ${FIRST}It pumps heat`]);

      await live.frame("span", { ...CALL, span_id: "m2" });
      await live.frame("delta", word("b2", " out of the box with a refrigerant."));
      await act(async () => { live.run.held.frames!("done", { status: "ok", output: BOTH, trace_id: "t1", message_id: 4, model: "qwen2.5:7b-instruct" }); live.run.held.end(); await live.first; });
      await live.paint();
      expect(transcript(live.view.container)).toEqual([`you: ${Q}`, `you: ${STEER}`, "  (read)", ONE]);
    });

    it("reads the same live as after a reload", async () => {
      const live = await replay();
      await live.frame("routed", ROUTED);
      await live.frame("delta", word("b1", FIRST));
      await live.sendSteer();
      await live.frame("span", { ...CALL, span_id: "m1" });
      await live.frame("steer_taken", { trace_id: "t1", message_ids: [2], skipped_calls: [], answered: true });
      await live.frame("delta", word("b2", SECOND));
      await live.frame("span", { ...CALL, span_id: "m2" });
      await act(async () => { live.run.held.frames!("done", { status: "ok", output: BOTH, trace_id: "t1", message_id: 4, model: "qwen2.5:7b-instruct" }); live.run.held.end(); await live.first; });
      await live.paint();
      const drawn = transcript(live.view.container);
      live.view.unmount();

      const reloaded = await mount(screen([], stored));
      expect(drawn).toEqual(transcript(reloaded.container));
    });

    it("is read the same when the thread behind the tab was read before the run went on", async () => {
      const live = await replay();
      await live.frame("delta", word("b1", FIRST));
      await live.sendSteer();
      await live.frame("steer_taken", { trace_id: "t1", message_ids: [2], skipped_calls: [], answered: true });
      await live.frame("delta", word("b2", SECOND));
      await act(async () => { live.run.held.frames!("done", { status: "ok", output: BOTH, trace_id: "t1", message_id: 4 }); live.run.held.end(); await live.first; });
      // the rows the tab read mid-run: the question and the message (still `sent` then)
      const behind = [stored[0]!, { ...stored[1]!, steer: "sent" as const }];
      await act(async () => { live.view.rerender(screen(live.result.current.turns, behind)); });
      expect(transcript(live.view.container)).toEqual([`you: ${Q}`, `you: ${STEER}`, "  (read)", ONE]);
    });
  });

  describe("a message the agent read between two tool calls", () => {
    it("is drawn after the question and before the answer, as the thread stores it (no answer was given before it)", async () => {
      const run = openRun();
      const { result } = renderHook(() => useChatTurn("openassist-auto", false, "s1"), { wrapper });
      const { first, sendSteer } = await steered(result, run);
      const view = await mount(screen(result.current.turns));
      const frame = async (name: string, payload: unknown) => {
        await act(async () => { run.held.frames!(name, payload); });
        await act(async () => { view.rerender(screen(result.current.turns)); });
      };

      await frame("delta", word("b1", "Let me list the folder first."));
      await sendSteer();
      await frame("span", { outcome: "ran", kind: "tool_call", trace_id: "t1", span_id: "c1", tool: "list_dir", status: "ok", allowed: 1, ts: 2 });
      await frame("steer_taken", { trace_id: "t1", message_ids: [2], skipped_calls: [], answered: false });
      await frame("delta", word("b2", SECOND));
      await act(async () => { run.held.frames!("done", { status: "ok", output: SECOND, trace_id: "t1", message_id: 4 }); run.held.end(); await first; });
      await act(async () => { view.rerender(screen(result.current.turns)); });
      const drawn = transcript(view.container);
      view.unmount();

      const reloaded = await mount(screen([], [
        message({ id: 1, seq: 0, content: Q }),
        message({ id: 2, seq: 1, content: STEER, trace_id: "t1", kind: "steer", steer: "read", created_ms: at(2) }),
        message({ id: 4, seq: 2, role: "assistant", content: SECOND, trace_id: "t1", status: "ok", created_ms: at(3) }),
      ]));
      expect(drawn).toEqual([`you: ${Q}`, `you: ${STEER}`, "  (read)", `assistant: ${SECOND}`]);
      expect(drawn).toEqual(transcript(reloaded.container));
    });
  });

  describe("two messages read together", () => {
    it("are drawn together, in the order sent, above the one answer that goes on", async () => {
      const run = openRun();
      const { result } = renderHook(() => useChatTurn("openassist-auto", false, "s1"), { wrapper });
      const { first, sendSteer } = await steered(result, run);
      const view = await mount(screen(result.current.turns));
      const frame = async (name: string, payload: unknown) => {
        await act(async () => { run.held.frames!(name, payload); });
        await act(async () => { view.rerender(screen(result.current.turns)); });
      };

      await frame("delta", word("b1", FIRST));
      await sendSteer();
      await act(async () => { run.held.frames!("steered", { trace_id: "t1", message_id: 3, client_msg_id: "c-other-tab", trusted: true, text: "and use metric units" }); });
      await frame("steer_taken", { trace_id: "t1", message_ids: [2, 3], skipped_calls: [], answered: true });
      await frame("delta", word("b2", SECOND));

      expect(transcript(view.container)).toEqual(
        [`you: ${Q}`, `you: ${STEER}`, "  (read)", "you: and use metric units", "  (read)", ONE]);
      await act(async () => { run.held.end(); await first; });
    });
  });

  describe("Interrupt: a run stopped with a message waiting", () => {
    const PARTIAL = "The Roman aqueduct system was a marvel of engineering that allowed the ancient Romans to transport water over long distances, and let's delve into the key aspects of";
    /* What the door writes when a Stop finds a message waiting (`stopfacts.interrupted`), on the `done` frame and, as the same facts, on the stopped run's thread row. */
    const MARKER = "Interrupted to read your message.";
    const stoppedFacts = { cut: [], let_finish: [], children: 0, interrupted: true, says: MARKER };

    async function interrupted() {
      const run = openRun();
      mocks.follow.mockImplementation(async (path: string, onFrame: FrameHandler) => {
        expect(path).toBe("/runs/t2/stream");
        // `GET /runs/{id}/stream` opens with its own `accepted`, which names the run and nothing else
        onFrame("accepted", { trace_id: "t2" });
        onFrame("routed", ROUTED);
        onFrame("delta", word("b9", "Blue."));
        onFrame("done", { status: "ok", output: "Blue.", trace_id: "t2", message_id: 5, model: "qwen2.5:7b-instruct" });
      });
      const { result } = renderHook(() => useChatTurn("openassist-auto", false, "s1"), { wrapper });
      const { first, sendSteer } = await steered(result, run);
      await act(async () => { run.held.frames!("delta", word("b1", PARTIAL)); });
      await sendSteer();
      await act(async () => { result.current.stop(); });
      await act(async () => {
        run.held.frames!("done", { status: "cancelled", output: PARTIAL, trace_id: "t1", message_id: 3, stopped: stoppedFacts,
                                   continues: { trace_id: "t2", message_id: 2, text: STEER } });
        run.held.end();
        await first;
      });
      return result;
    }

    // what the server holds once the run has handed over: the question, the partial answer, and the message that became the next run's question
    const partial = message({ id: 3, seq: 1, role: "assistant", content: PARTIAL, trace_id: "t1", status: "cancelled", created_ms: at(1.5), stopped: stoppedFacts });
    const handedOver = message({ id: 2, seq: 2, content: STEER, created_ms: at(2) });

    it("draws the message once, as the next run's question, while the thread behind the tab still holds it", async () => {
      const result = await interrupted();
      expect(mocks.follow).toHaveBeenCalledWith("/runs/t2/stream", expect.any(Function), expect.anything());

      const view = await mount(screen(result.current.turns, [message({ id: 1, seq: 0, content: Q }), partial, handedOver]));

      expect(transcript(view.container).filter((line) => line === `you: ${STEER}`)).toHaveLength(1);
    });

    it("reads the same live as after a reload", async () => {
      const result = await interrupted();
      const view = await mount(screen(result.current.turns, [message({ id: 1, seq: 0, content: Q }), partial, handedOver]));
      const drawn = transcript(view.container);
      view.unmount();

      const reloaded = await mount(screen([], [
        message({ id: 1, seq: 0, content: Q }), partial, handedOver,
        message({ id: 5, seq: 3, role: "assistant", content: "Blue.", trace_id: "t2", status: "ok", created_ms: at(3) }),
      ]));
      expect(drawn).toEqual([`you: ${Q}`, `assistant: ${PARTIAL}`, `  [interrupted] ${MARKER}`, `you: ${STEER}`, "assistant: Blue."]);
      expect(drawn).toEqual(transcript(reloaded.container));
    });

    it("keeps the next run's question tied to the row the server wrote for it", async () => {
      const result = await interrupted();

      expect(result.current.turns[1]).toMatchObject({ prompt: STEER, messageId: 2, traceId: "t2", state: "done" });
    });
  });

  describe("the calls a run made before it read a message", () => {
    it("go with the answer under it, live and after a reload, never as an empty block above the message", async () => {
      const run = openRun();
      const { result } = renderHook(() => useChatTurn("openassist-auto", false, "s1"), { wrapper });
      const { first, sendSteer } = await steered(result, run);
      const view = await mount(screen(result.current.turns));
      const frame = async (name: string, payload: unknown) => {
        await act(async () => { run.held.frames!(name, payload); });
        await act(async () => { view.rerender(screen(result.current.turns)); });
      };
      const call = (id: string, tool: string, ended: number) => ({ outcome: "ran", kind: "tool_call", trace_id: "t1", span_id: id, tool, status: "ok", allowed: 1, ts: at(ended), latency_ms: 100 });
      const order = (root: HTMLElement) => [...root.querySelectorAll('[data-testid="steps"], [data-testid="asked"], [data-testid="steer"], .answer-type')].map((el) => (
        el.getAttribute("data-testid") === "steps" ? `steps: ${el.textContent}` : el.classList.contains("answer-type") ? "answer" : "you"));

      await frame("span", call("c1", "spawn", 1.2));
      await frame("span", call("c2", "join", 1.5));
      await sendSteer();
      await frame("steer_taken", { trace_id: "t1", message_ids: [2], skipped_calls: [], answered: false });
      expect(order(view.container)[1], "read: no block of calls alone above the message").toBe("you");
      await frame("span", call("c3", "join", 2.5));
      await frame("delta", word("b2", SECOND));
      await act(async () => { run.held.frames!("done", { status: "ok", output: SECOND, trace_id: "t1", message_id: 4 }); run.held.end(); await first; });
      await act(async () => { view.rerender(screen(result.current.turns)); });
      const drawn = order(view.container);
      view.unmount();
      expect(drawn).toEqual(["you", "you", "steps: Used 3 tools", "answer"]);

      const work = [call("c1", "spawn", 1.2), call("c2", "join", 1.5), call("c3", "join", 2.5)];
      const reloaded = await mount(screen([], [
        message({ id: 1, seq: 0, content: Q }),
        message({ id: 2, seq: 1, content: STEER, trace_id: "t1", kind: "steer", steer: "read", created_ms: at(2), work }),
        message({ id: 4, seq: 2, role: "assistant", content: SECOND, trace_id: "t1", status: "ok", created_ms: at(3), work }),
      ]));
      expect(order(reloaded.container)).toEqual(drawn);
    });
  });
});

describe("recovery", () => {
  type FrameHandler = (name: string, payload: unknown) => void;

  function wrapper({ children }: { children: React.ReactNode }) {
    return <TurnProvider>{children}</TurnProvider>;
  }

  /** A sink that applies what it is given to one turn, as the hook's own sink does. */
  function turnFixture(start: Partial<Turn> = {}) {
    let turn = { key: 1, session: "s", prompt: "q", output: "", trace: [] as TraceLine[], state: "running",
                 approvals: [], spent: 0, startedMs: 0, thinking: [] as string[],
                 steps: [promptStep("q", 0)] as TraceStep[], ...start } as Turn;
    const states: string[] = [];
    const sink = {
      patch: (change: Partial<Turn>) => { if (change.state) states.push(change.state); turn = { ...turn, ...change }; },
      trace: (line: TraceLine) => { turn = { ...turn, trace: [...turn.trace, line] }; },
      addThinking: () => {},
      addStream: (_channel: string | undefined, block: string | undefined, text: string | undefined) => {
        if (!text) return;
        turn = { ...turn, streamBlock: block, output: turn.streamBlock === block ? turn.output + text : text };
      },
      addUse: (tin: number, tout: number) => {
        turn = { ...turn, tokensIn: (turn.tokensIn || 0) + tin, tokensOut: (turn.tokensOut || 0) + tout };
      },
      addStep: (update: (steps: TraceStep[]) => TraceStep[]) => { turn = { ...turn, steps: update(turn.steps) }; },
    };
    return { sink, turn: () => turn, states };
  }

  beforeEach(() => {
    vi.useFakeTimers();
    mocks.follow.mockReset();
    mocks.stream.mockReset();
    mocks.api.mockReset();
  });
  afterEach(() => { vi.useRealTimers(); });

  describe("followRun, a followed run whose stream breaks", () => {
    it("rejoins it and settles the turn when the run's ending arrives", async () => {
      let call = 0;
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        call += 1;
        if (call === 1) throw new Error("network changed");
        onFrame("done", { status: "ok", output: "The bike is Nimbus." });
      });
      const t = turnFixture();
      const done = followRun("t-run", new AbortController().signal, t.sink);
      await vi.advanceTimersByTimeAsync(1_000);
      expect(await done).toBe(true);
      expect(t.turn().state).toBe("done");
      expect(t.turn().output).toBe("The bike is Nimbus.");
    });

    it("rejoins a stream that ends without any ending, which is what a server going away looks like", async () => {
      let call = 0;
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        call += 1;
        if (call === 1) { onFrame("routed", { model: "m", allowed: true }); return; }
        onFrame("done", { status: "ok", output: "answered" });
      });
      const t = turnFixture();
      const done = followRun("t-run", new AbortController().signal, t.sink);
      await vi.advanceTimersByTimeAsync(1_000);
      await done;
      expect(mocks.follow).toHaveBeenCalledTimes(2);
      expect(t.turn().state).toBe("done");
    });

    it("does not rejoin a run that ended, and does not when the tab let go on purpose", async () => {
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("done", { status: "ok", output: "answered" });
      });
      await followRun("t-run", new AbortController().signal, turnFixture().sink);
      expect(mocks.follow).toHaveBeenCalledTimes(1);

      mocks.follow.mockReset();
      mocks.follow.mockRejectedValue(new DOMException("aborted", "AbortError"));
      const gone = new AbortController();
      gone.abort();
      expect(await followRun("t-run", gone.signal, turnFixture().sink)).toBe(true);
      expect(mocks.follow).toHaveBeenCalledTimes(1);
    });

    it("gives up in words after the last attempt, as a failed turn and not a spinner", async () => {
      mocks.follow.mockRejectedValue(new Error("down"));
      const t = turnFixture();
      const done = followRun("t-run", new AbortController().signal, t.sink);
      await vi.advanceTimersByTimeAsync(130_000);
      expect(await done).toBe(false);
      expect(t.turn().state).toBe("failed");
      expect(t.turn().output).toMatch(/could not be rejoined/);
    });
  });

  describe("watch, a run this tab adopted", () => {
    it("adopts the run again after giving up on it, in the same turn and not as a second one", async () => {
      mocks.follow.mockRejectedValue(new Error("down"));
      const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
      await act(async () => { result.current.watch("t-run", "what is the bike called?"); });
      await act(async () => { await vi.advanceTimersByTimeAsync(130_000); });
      expect(result.current.turns.find((x) => x.traceId === "t-run")?.state).toBe("failed");

      mocks.follow.mockReset();
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("done", { status: "ok", output: "The bike is Nimbus.", trace_id: "t-run" });
      });
      await act(async () => { result.current.watch("t-run", "what is the bike called?"); await vi.advanceTimersByTimeAsync(10); });

      const turns = result.current.turns.filter((x) => x.traceId === "t-run");
      expect(turns).toHaveLength(1);
      expect(turns[0].state).toBe("done");
    });

    it("does not adopt a run it is already following", async () => {
      mocks.follow.mockImplementation(() => new Promise<void>(() => {}));
      const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
      await act(async () => {
        result.current.watch("t-run", "q");
        result.current.watch("t-run", "q");
      });
      expect(mocks.follow).toHaveBeenCalledTimes(1);
    });
  });

  describe("reattach, a rejoined turn", () => {
    it("is running again, with the dropped notice gone and the answer rebuilt from empty, once the replay starts", async () => {
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("delta", { label: "answer", channel: "answer", block: "b1", text: "The bike " });
        onFrame("delta", { label: "answer", channel: "answer", block: "b1", text: "is Nimbus." });
        await new Promise(() => {});                    // and the stream stays open: the run is still going
      });
      const t = turnFixture({ state: "reconnecting", streamBlock: "b1", output: "The bike is" });
      void reattach("t-run", new AbortController().signal, t.sink);
      await vi.advanceTimersByTimeAsync(1_000);

      expect(t.turn().state).toBe("running");
      expect(t.turn().output).toBe("The bike is Nimbus.");
      expect(t.turn().output).not.toMatch(/connection dropped/);
    });

    it("starts the trace over, so a replayed `resumed` line is not counted twice", async () => {
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("resumed", { trace_id: "t-run" });
        onFrame("done", { status: "ok", output: "ok" });
      });
      const t = turnFixture({ trace: [{ label: "resumed" }, { label: "routed" }] as TraceLine[] });
      const done = reattach("t-run", new AbortController().signal, {
        ...t.sink, trace: (line: TraceLine) => t.sink.trace(line) });
      await vi.advanceTimersByTimeAsync(1_000);
      await done;
      expect(t.turn().trace.filter((line) => line.label === "resumed")).toHaveLength(1);
    });

    it("counts a replayed span's tokens once", async () => {
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("span", { kind: "model_call", span_id: "a", trace_id: "t-run", ts: 1, latency_ms: 1, model: "m",
                          provider: "p", tokens_in: 10, tokens_out: 5 });
        onFrame("done", { status: "ok", output: "ok" });
      });
      const t = turnFixture({ tokensIn: 10, tokensOut: 5 });
      const done = reattach("t-run", new AbortController().signal, t.sink);
      await vi.advanceTimersByTimeAsync(1_000);
      await done;
      expect([t.turn().tokensIn, t.turn().tokensOut]).toEqual([10, 5]);
    });
  });

  describe("send(), a chat POST that times out before `accepted`", () => {
    const timeout = () => new ApiError(0, "no response within 20s");
    const ASKED = { id: 7, role: "user", content: "what is the bike called?", created_ms: 1_000 };

    /** The door, asked BY THE POST'S OWN ID what it took (`GET /sessions/s1/sent/{client_msg_id}`): by default this POST's question, which started
     *  `t-late`, still running. `took: null` is a 404, whatever the thread holds; `thread` is what `/sessions/s1` serves, which the send no longer reads. */
    function serve(over: { took?: unknown; thread?: unknown } = {}) {
      mocks.api.mockImplementation(async (path: string) => {
        const posted = (mocks.stream.mock.calls[0]?.[1] as { client_msg_id?: string } | undefined)?.client_msg_id;
        if (path.startsWith("/sessions/s1/sent/")) {
          const took = "took" in over ? over.took : { trace_id: "t-late", message_id: ASKED.id, started: true, live: "running" };
          if (posted && path === `/sessions/s1/sent/${encodeURIComponent(posted)}` && took) return took;
          throw new ApiError(404, "not_sent");
        }
        if (path === "/sessions/s1") return over.thread ?? { messages: [ASKED], live: { state: "running", trace_id: "t-late", asked_id: ASKED.id } };
        throw new Error(`unexpected ${path}`);
      });
    }
    const sendOnce = async (result: { current: ReturnType<typeof useChatTurn> }) => {
      const sent = act(async () => { await result.current.send("what is the bike called?", "s1", async () => "s1"); });
      await vi.advanceTimersByTimeAsync(1_000);
      await sent;
    };

    it("follows the run the door had already started instead of calling the turn failed", async () => {
      mocks.stream.mockRejectedValue(timeout());
      serve();
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("done", { status: "ok", output: "The bike is Nimbus." });
      });
      const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
      await sendOnce(result);

      expect(mocks.follow).toHaveBeenCalledWith("/runs/t-late/stream", expect.anything(), expect.anything());
      const turn = result.current.turns.find((x) => x.session === "s1")!;
      expect(turn.state).toBe("done");
      expect(turn.output).toBe("The bike is Nimbus.");
      // AND THE QUESTION'S ROW, so the thread matches this turn by its id and never by its words.
      expect(turn.messageId).toBe(ASKED.id);
    });

    it.each([
      ["the door took nothing under this POST's id", { took: null }],
      ["the run this POST started has ended", { took: { trace_id: "t-late", message_id: 7, started: true, live: null } }],
      ["this POST was a steer into another tab's run, which is not this POST's to follow", { took: { trace_id: "t-late", message_id: 7, started: false, live: "running" } }],
      ["the run it started is parked on a card", { took: { trace_id: "t-late", message_id: 7, started: true, live: "paused" } }],
      // the thread's last question has these very words and the live run was started for it, but it was another send (an earlier
      // one, or another tab's): this POST's id was never taken, so the run is not this POST's.
      ["the same words are the thread's last question and its run is live, under another send's id", { took: null }],
    ])("is failed as before when %s", async (_why, over) => {
      mocks.stream.mockRejectedValue(timeout());
      serve(over);
      const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
      await sendOnce(result);

      expect(mocks.follow).not.toHaveBeenCalled();
      expect(result.current.turns.find((x) => x.session === "s1")?.state).toBe("failed");
    });

    it("asks the door by the id the POST carried, a new one for every send", async () => {
      mocks.stream.mockRejectedValue(timeout());
      serve({ took: null });
      const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
      await sendOnce(result);
      await sendOnce(result);
      const ids = mocks.stream.mock.calls.map((call) => (call[1] as { client_msg_id?: string }).client_msg_id);
      expect(ids).toHaveLength(2);
      expect(ids[0]).toBeTruthy();
      expect(ids[0]).not.toBe(ids[1]);
      const asked = mocks.api.mock.calls.map(([path]) => path as string).filter((path) => path.includes("/sent/"));
      expect(asked).toEqual(ids.map((id) => `/sessions/s1/sent/${id}`));
    });

    it("does not take a run this tab is already following, which would draw one run in two bubbles", async () => {
      mocks.stream.mockRejectedValue(timeout());
      serve();
      mocks.follow.mockImplementation(() => new Promise<void>(() => {}));
      const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
      await act(async () => { result.current.watch("t-late", "something asked in another tab"); });
      expect(mocks.follow).toHaveBeenCalledTimes(1);

      await sendOnce(result);
      expect(mocks.follow).toHaveBeenCalledTimes(1);
      expect(result.current.turns.filter((x) => x.traceId === "t-late")).toHaveLength(1);
      /* The adopted run is a run going here, so the message is a steer into it (a bubble inside that turn) and not a turn of its own: its failure is the bubble's. */
      expect(result.current.turns.filter((x) => x.session === "s1")).toHaveLength(1);
      expect(result.current.turns[0]!.steers).toEqual([expect.objectContaining({ text: "what is the bike called?", state: "failed" })]);
    });

    it("does not look for a run after any other failure", async () => {
      mocks.stream.mockRejectedValue(new ApiError(500, "boom"));
      const { result } = renderHook(() => useChatTurn("openassist-auto"), { wrapper });
      await act(async () => { await result.current.send("q", "s1", async () => "s1"); });
      expect(mocks.api).not.toHaveBeenCalled();
      expect(result.current.turns.find((x) => x.session === "s1")?.state).toBe("failed");
    });
  });
});

describe("hold resume", () => {
  type FrameHandler = (name: string, payload: unknown) => void;

  function card(id: number, trace: string) {
    return {
      id, trace_id: trace, span_id: `call-${id}`, ns: "work", tool: "web_fetch", rule: "WEB:fetch", reason: "held",
      requested_at: 1_700_000_000_000, input_digest: "web_fetch http://stub:9000/_found",
      preview: { kind: "tool_call", tool: "web_fetch", action: "http://stub:9000/_found" }, risk: "contained",
      actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
      kind: "tool", scopes: ["once", "run"], run_title: null, parent_trace_id: null, sentence: "fetch a page",
    };
  }

  const posts = () => mocks.api.mock.calls.filter(([path, init]) => /\/decide$/.test(path as string) && (init as { method?: string })?.method === "POST");

  afterEach(() => { dropHolds(); cleanup(); setHoldMs(0); vi.useRealTimers(); mocks.stream.mockReset(); mocks.follow.mockReset(); mocks.api.mockReset(); });

  describe("J1's two cards with the hold", () => {
    it("posts and resumes when each hold ends, and the answer lands after the second", async () => {
      vi.useFakeTimers();
      setHoldMs(HOLD_MS);
      const trace = "t-j1";
      mocks.stream.mockImplementation(async (_p: string, _b: unknown, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: trace });
        onFrame("done", { status: "needs_approval", approvals: [card(1, trace)], trace_id: trace });
      });
      let legs = 0;
      mocks.follow.mockImplementation(async (_p: string, onFrame: FrameHandler) => {
        legs += 1;
        onFrame("accepted", { trace_id: trace });
        onFrame("done", { status: "needs_approval", approvals: [card(1, trace)], trace_id: trace });
        onFrame("resumed", {});
        if (legs === 1) {
          onFrame("done", { status: "needs_approval", approvals: [card(2, trace)], trace_id: trace });
          return;
        }
        onFrame("done", { status: "needs_approval", approvals: [card(2, trace)], trace_id: trace });
        onFrame("resumed", {});
        onFrame("done", { status: "ok", output: "answering on the key ending 1234", trace_id: trace });
      });
      mocks.api.mockImplementation((path: string) => {
        const id = Number(/\/approvals\/(\d+)\/decide/.exec(path)?.[1]);
        return Promise.resolve({ id, decision: "approved", resumed: true, status: "ok" });
      });

      const { result } = renderHook(() => {
        const chat = useChatTurn("openassist-auto", "s1");
        return chat;
      }, { wrapper: ({ children }: { children: React.ReactNode }) => <MemoryRouter><TurnProvider>{children}</TurnProvider></MemoryRouter> });

      function Thread() {
        const t = result.current.turns.find((x) => x.prompt === "go");
        return t ? <PausedForApproval approvals={t.approvals} traceId={t.traceId}
          onDecided={(tr, verb, answered) => result.current.resume(tr, verb !== "deny", answered)} /> : null;
      }
      const view = render(<MemoryRouter><Thread /></MemoryRouter>);
      const rerender = () => view.rerender(<MemoryRouter><Thread /></MemoryRouter>);

      await act(async () => { await result.current.send("go", "s1", async () => "s1"); });
      rerender();
      expect(result.current.turns[0]!.state).toBe("paused");
      expect(posts()).toHaveLength(0);

      fireEvent.click(screen.getByRole("button", { name: /^Allow for this task/ }));
      await act(async () => { await vi.advanceTimersByTimeAsync(HOLD_MS - 100); });
      expect(posts()).toHaveLength(0);                          // held: nothing sent, nothing followed
      expect(mocks.follow).not.toHaveBeenCalled();
      await act(async () => { await vi.advanceTimersByTimeAsync(150); });
      rerender();
      expect(posts()).toHaveLength(1);
      expect(mocks.follow).toHaveBeenCalledTimes(1);
      expect(result.current.turns[0]!.state).toBe("paused");
      expect(result.current.turns[0]!.approvals.map((a) => a.id)).toEqual([2]);

      rerender();
      fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
      await act(async () => { await vi.advanceTimersByTimeAsync(HOLD_MS + 50); });
      rerender();
      expect(posts()).toHaveLength(2);
      expect(mocks.follow).toHaveBeenCalledTimes(2);
      expect(result.current.turns[0]!.state).toBe("done");
      expect(result.current.turns[0]!.output).toContain("answering on the key ending");
    });
  });
});

describe("resume before decide", () => {
  type FrameHandler = (name: string, payload: unknown) => void;

  function card(id: number, trace: string) {
    return {
      id, trace_id: trace, span_id: `call-${id}`, ns: "work", tool: "web_fetch", rule: "WEB:fetch", reason: "held",
      requested_at: 1_700_000_000_000, input_digest: "web_fetch http://stub:9000/_found",
      preview: { kind: "tool_call", tool: "web_fetch", action: "http://stub:9000/_found" }, risk: "contained",
      actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
      kind: "tool", scopes: ["once", "run"], run_title: null, parent_trace_id: null, sentence: "fetch a page",
    };
  }

  afterEach(() => { dropHolds(); cleanup(); setHoldMs(0); mocks.stream.mockReset(); mocks.follow.mockReset(); mocks.api.mockReset(); });

  /** A turn paused on card 1, its card on screen, and the tap's answer in the test's hands. */
  async function pausedOnTheFirstCard(trace: string, first: number) {
    mocks.stream.mockImplementation(async (_p: string, _b: unknown, onFrame: FrameHandler) => {
      onFrame("accepted", { trace_id: trace });
      onFrame("done", { status: "needs_approval", approvals: [card(first, trace)], trace_id: trace });
    });
    let answer!: (out: unknown) => void;
    let refuse!: (error: unknown) => void;
    mocks.api.mockImplementation(() => new Promise((resolve, reject) => { answer = resolve; refuse = reject; }));
    const { result } = renderHook(() => useChatTurn("openassist-auto", "s1"), {
      wrapper: ({ children }: { children: React.ReactNode }) => <MemoryRouter><TurnProvider>{children}</TurnProvider></MemoryRouter>,
    });
    function Thread() {
      const t = result.current.turns.find((x) => x.prompt === "go");
      return t ? <PausedForApproval approvals={t.approvals} traceId={t.traceId}
        onDecided={(tr, verb, answered) => result.current.resume(tr, verb !== "deny", answered)} /> : null;
    }
    const view = render(<MemoryRouter><Thread /></MemoryRouter>);
    const rerender = () => view.rerender(<MemoryRouter><Thread /></MemoryRouter>);
    await act(async () => { await result.current.send("go", "s1", async () => "s1"); });
    rerender();
    return { result, rerender, answer: (out: unknown) => answer(out), refuse: (error: unknown) => refuse(error) };
  }

  describe("a leg followed before the decision landed", () => {
    it("follows again once the tap is answered, and the second pause's card is drawn", async () => {
      const trace = "t-early";
      const { result, rerender, answer } = await pausedOnTheFirstCard(trace, 11);
      let streams = 0;
      mocks.follow.mockImplementation(async (_p: string, onFrame: FrameHandler) => {
        streams += 1;
        onFrame("accepted", { trace_id: trace });
        onFrame("done", { status: "needs_approval", approvals: [card(11, trace)], trace_id: trace });
        if (streams === 1) return;                                   // the topic was still closed: the pause replayed, and the end
        onFrame("resumed", {});
        onFrame("done", { status: "needs_approval", approvals: [card(12, trace)], trace_id: trace });
      });

      fireEvent.click(screen.getByRole("button", { name: /^Allow for this task/ }));
      await act(async () => { await Promise.resolve(); });
      expect(mocks.follow).toHaveBeenCalledTimes(1);
      expect(result.current.busy).toBe(true);                         // not settled on a leg nobody has yet seen

      await act(async () => { answer({ id: 11, decision: "approved", resumed: true, status: "running" }); });
      rerender();
      expect(mocks.follow).toHaveBeenCalledTimes(2);
      expect(result.current.turns[0]!.state).toBe("paused");
      expect(result.current.turns[0]!.approvals.map((a) => a.id)).toEqual([12]);
      expect(result.current.busy).toBe(true);                         // it is paused on card 2, and the box is still its Stop
    });

    /** The stream replays the pause and ends, as it does before the decision lands. */
    const endsOnThePause = (trace: string, first: number) => mocks.follow.mockImplementation(async (_p: string, onFrame: FrameHandler) => {
      onFrame("accepted", { trace_id: trace });
      onFrame("done", { status: "needs_approval", approvals: [card(first, trace)], trace_id: trace });
    });

    it("does not follow again when the tap took no leg up", async () => {
      const trace = "t-withdrawn";
      const { answer } = await pausedOnTheFirstCard(trace, 21);
      endsOnThePause(trace, 21);
      fireEvent.click(screen.getByRole("button", { name: /^Allow for this task/ }));
      await act(async () => { await Promise.resolve(); });
      await act(async () => { answer({ id: 21, decision: "approved", resumed: false, status: "withdrawn" }); });
      expect(mocks.follow).toHaveBeenCalledTimes(1);
    });

    it("keeps the turn paused and its box held when the card changed under the tap and came back", async () => {
      const trace = "t-changed";
      const { result, rerender, refuse } = await pausedOnTheFirstCard(trace, 51);
      endsOnThePause(trace, 51);
      fireEvent.click(screen.getByRole("button", { name: /^Allow for this task/ }));
      await act(async () => { await Promise.resolve(); });
      await act(async () => { refuse(new ApiError(409, "This action changed since the card was shown, so nothing was decided.", "changed")); });
      rerender();
      expect(screen.getByTestId("approval-transient-note").textContent).toMatch(/changed since the card was shown/);
      expect(screen.getByRole("button", { name: /^Allow for this task/ })).toBeTruthy();
      expect(result.current.turns[0]!.state).toBe("paused");
      expect(result.current.busy).toBe(true);                         // a card is waiting on the run, so the box is still its Stop and no queued ask goes out
    });

    it("keeps a Deny's box held too when the card changed under it", async () => {
      const trace = "t-changed-deny";
      const { result, rerender, refuse } = await pausedOnTheFirstCard(trace, 61);
      fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ }));
      await act(async () => { await Promise.resolve(); });
      await act(async () => { refuse(new ApiError(409, "This action changed since the card was shown, so nothing was decided.", "changed")); });
      rerender();
      expect(result.current.turns[0]!.state).toBe("paused");
      expect(result.current.busy).toBe(true);
    });

    it("does not follow again when the tap's answer never came", async () => {
      const trace = "t-lost";
      const { refuse } = await pausedOnTheFirstCard(trace, 31);
      endsOnThePause(trace, 31);
      fireEvent.click(screen.getByRole("button", { name: /^Allow for this task/ }));
      await act(async () => { await Promise.resolve(); });
      await act(async () => { refuse(new TypeError("failed to fetch")); });
      expect(mocks.follow).toHaveBeenCalledTimes(1);
    });

    it("does not let watch() add a second turn for the run this tab is following, and still finds one whose leg ended unseen", async () => {
      // A read that says "running" while the tap is being answered (or the leg followed) must not draw the run twice; one that comes after the
      // follow has ended on a lost answer is the only way left to find the leg, and it must.
      const trace = "t-watch";
      const { result, answer, refuse } = await pausedOnTheFirstCard(trace, 41);
      let release!: () => void;
      mocks.follow.mockImplementation(async (_p: string, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: trace });
        onFrame("done", { status: "needs_approval", approvals: [card(41, trace)], trace_id: trace });
        await new Promise<void>((resolve) => { release = resolve; });                // the leg's stream stays open
      });
      fireEvent.click(screen.getByRole("button", { name: /^Allow for this task/ }));
      await act(async () => { await Promise.resolve(); });
      expect(mocks.follow).toHaveBeenCalledTimes(1);
      const turns = result.current.turns.length;

      act(() => { result.current.watch(trace, "go"); });
      expect(result.current.turns).toHaveLength(turns);
      expect(mocks.follow).toHaveBeenCalledTimes(1);                                  // no second follower either

      // The tap's answer is lost, the stream ends: nothing follows the leg any more, and the next read is let to.
      await act(async () => { refuse(new TypeError("failed to fetch")); release(); });
      void answer;
      await act(async () => { await Promise.resolve(); });
      act(() => { result.current.watch(trace, "go"); });
      expect(result.current.turns).toHaveLength(turns + 1);
      expect(mocks.follow).toHaveBeenCalledTimes(2);
    });
  });
});

describe("deny follows the leg", () => {
  type FrameHandler = (name: string, payload: unknown) => void;
  const TRACE = "t-deny";

  const card = {
    id: 7, trace_id: TRACE, span_id: "call-7", ns: "work", tool: "mcp__filesystem__write_file", rule: "PLUGIN:write", reason: "held",
    requested_at: 1_700_000_000_000, input_digest: "write_file /mnt/docs/a.txt", preview: { kind: "tool_call", tool: "write_file", action: "/mnt/docs/a.txt" },
    risk: "contained", actionable: true, decided_at: null, decision: null, content_sha256: "0".repeat(64), preview_verified: true,
    kind: "tool", scopes: ["once"], run_title: null, parent_trace_id: null, sentence: "write a file",
  };
  const PAUSED = { status: "needs_approval", approvals: [card], trace_id: TRACE, output: "Paused: write file needs your approval before it can run." };

  const wrapper = ({ children }: { children: React.ReactNode }) => <MemoryRouter><TurnProvider>{children}</TurnProvider></MemoryRouter>;

  afterEach(() => { cleanup(); mocks.stream.mockReset(); mocks.follow.mockReset(); mocks.api.mockReset(); });

  async function pausedTurn() {
    mocks.stream.mockImplementation(async (_p: string, _b: unknown, onFrame: FrameHandler) => {
      onFrame("accepted", { trace_id: TRACE, message_id: 4 });
      onFrame("done", PAUSED);
    });
    const hook = renderHook(() => useChatTurn("openassist-auto", "s1"), { wrapper });
    await act(async () => { await hook.result.current.send("write the line", "s1", async () => "s1"); });
    expect(hook.result.current.turns[0]!.state).toBe("paused");
    return hook;
  }

  describe("a Deny on a tool call", () => {
    it("follows the leg that writes the closing words in the same turn, and leaves no second turn or stale pause", async () => {
      const { result } = await pausedTurn();
      mocks.follow.mockImplementation(async (_p: string, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: TRACE });
        onFrame("done", PAUSED);
        onFrame("resumed", {});
        onFrame("done", { status: "ok", output: "I could not write the line because the write was denied.", trace_id: TRACE });
      });
      const answered = Promise.resolve({ id: 7, decision: "denied", resumed: true, status: "running" });

      await act(async () => { result.current.resume(TRACE, false, answered); await answered; });

      expect(mocks.follow).toHaveBeenCalledTimes(1);
      expect(result.current.turns).toHaveLength(1);
      expect(result.current.turns[0]!.state).toBe("done");
      expect(result.current.turns[0]!.output).toBe("I could not write the line because the write was denied.");
      expect(result.current.turns[0]!.approvals).toEqual([]);
      expect(result.current.busy).toBe(false);
    });

    it("does not let the thread adopt the running leg as a second turn while the answer is on its way", async () => {
      const { result } = await pausedTurn();
      let answer!: (out: object) => void;
      const answered = new Promise<{ id: number; decision: string; resumed: boolean }>((resolve) => { answer = resolve as typeof answer; });
      mocks.follow.mockResolvedValue(undefined);

      act(() => { result.current.resume(TRACE, false, answered); });
      act(() => { result.current.watch(TRACE, "write the line"); });

      expect(result.current.turns).toHaveLength(1);
      expect(mocks.follow).not.toHaveBeenCalled();
      // THE CARD IS DECIDED, so the turn reads as running before the server answers: no pause sentence, no card waiting.
      expect(result.current.turns[0]!).toMatchObject({ state: "running", approvals: [], output: "" });
      await act(async () => { answer({ id: 7, decision: "denied", resumed: false }); await answered; });
      expect(result.current.turns[0]!).toMatchObject({ state: "paused", output: PAUSED.output });
      expect(result.current.turns[0]!.approvals).toHaveLength(1);
    });

    it("follows nothing when the deny closed the run (a cloud ask, a task's card), and frees the composer", async () => {
      const { result } = await pausedTurn();
      const answered = Promise.resolve({ id: 7, decision: "denied", resumed: false, status: "refused" });

      await act(async () => { result.current.resume(TRACE, false, answered); await answered; });

      expect(mocks.follow).not.toHaveBeenCalled();
      expect(result.current.turns).toHaveLength(1);
      expect(result.current.busy).toBe(false);
    });

    it("frees the composer when the decide request itself failed", async () => {
      const { result } = await pausedTurn();
      const answered = Promise.reject(new Error("network down"));
      answered.catch(() => {});

      await act(async () => { result.current.resume(TRACE, false, answered); await answered.catch(() => {}); });

      expect(mocks.follow).not.toHaveBeenCalled();
      expect(result.current.busy).toBe(false);
    });
  });
});
