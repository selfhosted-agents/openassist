/* The `waiting` frame (`frames.waiting_frame`): the chain is about to wait out a rate limit.
 * One status line on the turn — "waiting N s for <model> — rate-limited" — from the moment
 * the frame lands until whichever frame comes next, drawn by the working line whether or
 * not the turn has run a step yet.
 */
import { cleanup, render, screen, act, fireEvent, renderHook } from "@testing-library/react";
import { describe, expect, it, afterEach, beforeEach, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { applyFrame, type FrameSink } from "../src/kernel/lib/chatframes";
import { WorkingLine } from "../src/surfaces/chat/TurnParts";
import type { Turn } from "../src/kernel/lib/turntypes";
import { FailedTurn } from "../src/surfaces/chat/FailedTurn";
import { ASK_AGAIN, DENIED } from "../src/surfaces/chat/failed";
import { busyReason, modelBackAt, useSecondsUntil, waitWords } from "../src/surfaces/chat/countdown";
import { ModelPick, AUTO_MODEL } from "../src/surfaces/chat/ModelPick";
import { Elapsed, Reading, ThinkingMark } from "../src/kernel/ui/Thinking";
import { Answered, Asked } from "../src/surfaces/chat/Turn";
import { useUndoAfterTurn } from "../src/surfaces/chat/sayWithUndo";
import type { ToolProgressFrame } from "../src/contract/wire";
import { LiveTail } from "../src/surfaces/chat/LiveTail";

function sinkOver(turn: Record<string, unknown>): FrameSink {
  return {
    patch: (fields) => { Object.assign(turn, fields); },
    trace: () => {},
    addThinking: () => {},
    addCost: () => {},
    rememberTrace: () => {},
    addStream: () => {},
    addUse: () => {},
    addStep: () => {},
  };
}

const WAITING = { model: "gpt-oss-120b", seconds: 30, until_ms: 1_760_000_030_000,
                  reason: "rate-limited" };

function aTurn(fields: Partial<Turn> = {}): Turn {
  return {
    key: 1, startedMs: Date.now(), session: "s", prompt: "what time does it open?",
    output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [],
    model: "gpt-oss-120b", ...fields,
  };
}

describe("the waiting frame", () => {
  it("puts one status line on the turn, naming the wait, the model and why", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("waiting", WAITING, sinkOver(turn));
    expect(turn.waitingFor).toBe("waiting 30 s for gpt-oss-120b — rate-limited");
  });

  it("shows a model that is loading as its own sentence, with no countdown in front of it", () => {
    const turn: Record<string, unknown> = {};
    const reason = "qwen3.8:latest is loading — the first answer can take a minute or two";
    applyFrame("waiting", { ...WAITING, model: "qwen3.8:latest", seconds: 300, reason }, sinkOver(turn));
    expect(turn.waitingFor).toBe(reason);
  });

  it("keeps the line only until the next frame, whichever frame that is", () => {
    for (const [name, payload] of [
      ["delta", { label: "answer", channel: "answer", block: "b1", text: "It" }],
      ["span", { kind: "model_call", span_id: "s1", model: "gpt-oss-120b" }],
      ["done", { status: "ok", output: "It opens at nine." }],
    ] as [string, unknown][]) {
      const turn: Record<string, unknown> = {};
      const sink = sinkOver(turn);
      applyFrame("waiting", WAITING, sink);
      applyFrame(name, payload, sink);
      expect(turn.waitingFor, `after ${name}`).toBeUndefined();
    }
  });

  it("is the working line's status before any step has run", () => {
    render(<WorkingLine turn={aTurn({ waitingFor: "waiting 30 s for gpt-oss-120b — rate-limited" })} />);
    expect(screen.getByTestId("working-line").textContent)
      .toContain("waiting 30 s for gpt-oss-120b — rate-limited");
  });

  it("and after one has, in place of the last step's label", () => {
    render(<WorkingLine turn={aTurn({
      stepCount: 1,
      trace: [{ label: "web_search", detail: "library hours" }],
      waitingFor: "waiting 2 s for stub-large — rate-limited",
    })} />);
    const line = screen.getByTestId("working-line").textContent || "";
    expect(line).toContain("waiting 2 s for stub-large — rate-limited");
    expect(line).not.toContain("web_search");
  });
});

/* The `done` frame ends a turn on the words the server stored, not on the ones that streamed (#115): the line the store puts under an answer that says it kept something when nothing
 * was kept ("Nothing was saved to memory in this turn.", `core/chat.py`) is in the open chat when the turn ends, with no reload. */
describe("the done frame's words", () => {
  it("replace what streamed, so a line the server added under the answer is on screen without a reload", () => {
    const streamed = "I've noted that you are allergic to penicillin.";
    const stored = `${streamed}\n\nNothing was saved to memory in this turn.`;
    const turn: Record<string, unknown> = { output: streamed, state: "running" };
    applyFrame("done", { status: "ok", output: stored, message_id: 9 }, sinkOver(turn));
    expect(turn.output).toBe(stored);
    expect(turn.state).toBe("done");
  });
});

/* The `subagent` frame (`frames.subagent_frame`): this turn started a background task. One
 * trace line naming it; the turn's own output and state are left alone, because the task's
 * report lands later as its own row in the thread. */
describe("the subagent frame", () => {
  it("adds one background line and leaves the turn's answer alone", () => {
    const turn: Record<string, unknown> = { output: "partial answer", state: "running" };
    const lines: Array<{ label: string; detail?: string }> = [];
    const sink = { ...sinkOver(turn), trace: (line: { label: string; detail?: string }) => {
      lines.push(line); } };
    applyFrame("subagent", { subagent: "t-child", title: "research X", status: "queued",
                             model: null, why: null }, sink);
    expect(lines).toEqual([{ label: "background", detail: "research X — queued" }]);
    expect(turn.output).toBe("partial answer");
    expect(turn.state).toBe("running");
  });
});

/* The `tool_started` frame (`frames.tool_started_frame`) and the `tool_settled` that takes it back: the chat draws a call from its `span` when it ends, so a start adds no line or step; it names the
 * tool under way for the working line and says nothing is being written, and it still ends a rate-limit wait like any frame after it. */
describe("the tool_started and tool_settled frames", () => {
  it("add no line or step, name the tool while it is under way, and clear a wait", () => {
    const turn: Record<string, unknown> = { waitingFor: "waiting 30 s", output: "so far", state: "running" };
    const steps: unknown[] = [];
    const lines: unknown[] = [];
    const sink = { ...sinkOver(turn), addStep: (s: unknown) => { steps.push(s); }, trace: (l: unknown) => { lines.push(l); } };
    applyFrame("tool_started", { trace_id: "t1", span_id: "c1", tool: "bash", plugin: null, ts: 1 }, sink);
    expect(turn).toMatchObject({ toolUnder: "bash", writing: false });
    applyFrame("tool_settled", { trace_id: "t1", span_id: "c1", ts: 2 }, sink);
    expect(steps).toEqual([]);
    expect(lines).toEqual([]);
    expect(turn).toEqual({ waitingFor: undefined, output: "so far", state: "running", toolUnder: undefined, writing: false });
  });

  it("carry what the call is doing with the tool under way, and take both away together", () => {
    const turn: Record<string, unknown> = { state: "running" };
    const sink = sinkOver(turn);
    applyFrame("tool_started", { trace_id: "t1", span_id: "c1", tool: "mcp__google-workspace__search_gmail_messages", plugin: "google-workspace", ts: 1, doing: "Searching your mail" }, sink);
    expect(turn).toMatchObject({ toolUnder: "mcp__google-workspace__search_gmail_messages", doingUnder: "Searching your mail" });
    applyFrame("span", { trace_id: "t1", span_id: "c1", kind: "tool_call", tool: "mcp__google-workspace__search_gmail_messages", status: "ok", ts: 2 }, sink);
    expect(turn).toMatchObject({ toolUnder: undefined, doingUnder: undefined });
  });
});

/* The `done` frame's PARK, not a failure. `needs_approval` and `needs_spec` close the
 * leg that reached them without ending the run, so the reducer gives them their own state
 * rather than the generic `!status.startsWith("ok")` catch-all every other non-`ok` status
 * still falls into. */
describe("a done frame that parks the run", () => {
  it("gives needs_approval its own state, not failed", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("done", { status: "needs_approval", approvals: [{ id: 1 }], trace_id: "t1" },
              sinkOver(turn));
    expect(turn.state).toBe("paused");
  });

  it("gives needs_spec the same state, for the same reason", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("done", { status: "needs_spec", spec: { tool: "x" }, trace_id: "t1" },
              sinkOver(turn));
    expect(turn.state).toBe("paused");
  });

  it("a budget_exceeded frame leaves a failed turn with no offer, whatever it carries", () => {
    const sentence = "This run reached its limit; start a new thread to continue.";
    const turn: Record<string, unknown> = {};
    applyFrame("done", { status: "budget_exceeded", output: sentence, report: "r1", trace_id: "t1",
                         offer: { key: "caps.max_tokens", current: 1, proposed: 2 } },
              sinkOver(turn));
    expect(turn.state).toBe("failed");
    expect(turn).not.toHaveProperty("offer");
    expect(turn.report).toBe("r1");          // the control: the rest of the frame still lands
    expect(turn.output).toBe(sentence);
  });

  it("still fails a status that is neither ok nor a park", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("done", { status: "error", trace_id: "t1" }, sinkOver(turn));
    expect(turn.state).toBe("failed");
  });

  it("still ends an ok status as done", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("done", { status: "ok", output: "done", trace_id: "t1" }, sinkOver(turn));
    expect(turn.state).toBe("done");
  });
});

/* A silent failure right after an explicit approval taught the owner that approvals are
 * meaningless. The rule is stated once in `chatframes.ts`'s `done` handler: an error state
 * never renders without the why, and never renders the exception as if it were the why. */
describe("a done frame with status error never becomes a bare (error)", () => {
  it("shows the room's own sentence when the frame carries one", () => {
    // `relay._a_leg_that_died`'s real shape: the exception in `error`, the sentence in
    // `output`, the word in `reason`.
    const turn: Record<string, unknown> = {};
    applyFrame("done", { trace_id: "t1", status: "error", error: "KeyError: 'choices'",
                        output: "This turn stopped on an unexpected error (KeyError: 'choices').",
                        reason: "crash", resumed: true }, sinkOver(turn));
    expect(turn.state).toBe("failed");
    expect(turn.output).toBe("This turn stopped on an unexpected error (KeyError: 'choices').");
    expect(turn.reason).toBe("crash");
  });

  it("composes the same sentence around the exception when an older server sent only error",
    () => {
    const turn: Record<string, unknown> = {};
    applyFrame("done", { status: "error", trace_id: "t1",
                        error: "RuntimeError: the room crashed mid-call", reason: "crash" },
              sinkOver(turn));
    expect(turn.output).toBe(
      "This turn stopped on an unexpected error (RuntimeError: the room crashed mid-call).");
    expect(turn.reason).toBe("crash");
  });

  it("says the server did not explain when neither output nor error says anything", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("done", { status: "error", trace_id: "t1" }, sinkOver(turn));
    expect(turn.output).toBe("This turn ended in an error the server did not explain.");
    expect(turn.output).not.toBe("(error)");
  });
});

/* A resume the room refused is a ROUTINE outcome (`relay.resume_in_the_room`): the pause
 * still stands, and the ending carries the exception for the log. It is a pause, not a
 * failure, and its exception is not the paused bubble's text. */
describe("a parked ending that carries an error", () => {
  const REFUSED = { trace_id: "t1", status: "needs_approval",
                    error: "CellRefused: the room answered 409 (the run is not paused)",
                    resumed: false };

  it("stays paused and keeps the pause's own text rather than the exception", () => {
    const turn: Record<string, unknown> = {
      state: "running", output: "Paused: web_search needs your approval before it can run." };
    applyFrame("done", REFUSED, sinkOver(turn));
    expect(turn.state).toBe("paused");
    expect(turn.output).toBe("Paused: web_search needs your approval before it can run.");
    expect(String(turn.output)).not.toContain("CellRefused");
    expect(turn).not.toHaveProperty("reason");
  });

  it("the control: a parked ending that brings its own text still writes it", () => {
    const turn: Record<string, unknown> = { state: "running", output: "" };
    applyFrame("done", { trace_id: "t1", status: "needs_approval",
                        output: "Paused: web_search needs your approval before it can run." },
              sinkOver(turn));
    expect(turn.output).toBe("Paused: web_search needs your approval before it can run.");
  });

  it("the control: a failed ending with the same error does show it, inside the sentence",
    () => {
    const turn: Record<string, unknown> = {};
    applyFrame("done", { ...REFUSED, status: "error" }, sinkOver(turn));
    expect(turn.state).toBe("failed");
    expect(turn.output).toBe("This turn stopped on an unexpected error "
                             + "(CellRefused: the room answered 409 (the run is not paused)).");
  });
});

describe("an error frame", () => {
  it("shows the sentence `runbus.launch`'s crash arm sends, and carries the reason", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("error", { trace_id: "t1", error: "KeyError: 'choices'", reason: "crash",
                          output: "This turn stopped on an unexpected error (KeyError: 'choices')." },
              sinkOver(turn));
    expect(turn.state).toBe("failed");
    expect(turn.output).toBe("This turn stopped on an unexpected error (KeyError: 'choices').");
    expect(turn.reason).toBe("crash");
  });

  it("shows a refusal's own sentence, never the crash copy, and carries the reason", () => {
    const turn: Record<string, unknown> = {};
    const said = "This turn was refused and did not run: t1 was refused a child capability.";
    applyFrame("error", { trace_id: "t1", error: "LaunchRefused: t1 was refused a child capability",
                          reason: "refused", output: said }, sinkOver(turn));
    expect(turn.state).toBe("failed");
    expect(turn.output).toBe(said);
    expect(String(turn.output)).not.toContain("unexpected error");
    expect(turn.reason).toBe("refused");
  });

  it("composes that sentence around the exception when the frame has no output", () => {
    // The crash frame an older server sent: the exception and the word, no sentence.
    const turn: Record<string, unknown> = {};
    applyFrame("error", { error: "KeyError: 'choices'", reason: "crash" }, sinkOver(turn));
    expect(turn.state).toBe("failed");
    expect(turn.output).toBe("This turn stopped on an unexpected error (KeyError: 'choices').");
    expect(turn.reason).toBe("crash");
  });

  it("says the server did not explain when the frame carries nothing at all", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("error", {}, sinkOver(turn));
    expect(turn.output).toBe("This turn ended in an error the server did not explain.");
  });
});

/* WHAT THE LINE SAYS WHILE AN ANSWER IS WRITTEN: a turn with no tool in it is not at "1 of 80 steps", and once the answer streams the machinery's
 * words ("looking through your notes") are gone. */
describe("the working line of a turn with no tool in it", () => {
  const recall = { label: "looking through your notes", overhead: true } as const;

  it("counts no step for the machinery's own model calls", () => {
    render(<WorkingLine turn={aTurn({ trace: [recall], caps: { toolCalls: 80 } })} />);
    const line = screen.getByTestId("working-line").textContent || "";
    expect(line).not.toMatch(/\d+ of \d+ steps/);
  });

  it("stops saying what the machinery was doing when the answer starts to stream", () => {
    const turn: Record<string, unknown> = { busyWith: "looking through your notes" };
    const sink = sinkOver(turn);
    applyFrame("delta", { label: "answer", channel: "answer", block: "b1", text: "The" }, sink);
    expect(turn.busyWith).toBeUndefined();
    const again: Record<string, unknown> = { busyWith: "reading your question" };
    applyFrame("delta", { label: "intent", channel: "answer", block: "b0", says: "reading your question", text: "{" }, sinkOver(again));
    expect(again.busyWith).toBe("reading your question");
  });

  it("counts no step for the answering model's own call either: a turn that has called no tool is waiting on its model", () => {
    const answered = { label: "poolside/laguna-xs-2.1", detail: "12→0 tok", source: "cloud" } as const;
    render(<WorkingLine turn={aTurn({ trace: [recall, answered], caps: { toolCalls: 80 }, model: "poolside/laguna-xs-2.1" })} />);
    const line = screen.getByTestId("working-line").textContent || "";
    expect(line).not.toMatch(/\d+ of \d+ steps/);
    expect(line).toContain("Reading your request…");
    expect(line).toContain("poolside/laguna-xs-2.1");
  });

  it("says the model is reading the request until the first word or thought streams, then that it is writing", () => {
    const line = () => screen.getByTestId("working-line").textContent || "";
    render(<WorkingLine turn={aTurn({ model: "qwen2.5:7b-instruct", local: true })} />);
    expect(line()).toContain("Reading your request…");
    expect(line()).toContain("qwen2.5:7b-instruct · on this machine");
    cleanup();
    render(<WorkingLine turn={aTurn({ model: "qwen2.5:7b-instruct", local: true, thinking: ["hm"] })} />);
    expect(line()).toContain("Writing your answer…");
    cleanup();
    render(<WorkingLine turn={aTurn({ model: "qwen2.5:7b-instruct", output: "The" })} />);
    expect(line()).toContain("Writing your answer…");
    cleanup();
    render(<WorkingLine turn={aTurn({ model: "qwen2.5:7b-instruct", busyWith: "looking through your notes" })} />);
    expect(line()).toContain("looking through your notes");
    expect(line()).not.toContain("Reading your request…");
  });

  it("names a tool step as the plan card names it, never by the wire name the model called it with", () => {
    render(<WorkingLine turn={aTurn({ stepCount: 1, caps: { toolCalls: 80 }, trace: [{ label: "mcp__filesystem__read_text_file", detail: "notes.md", source: "tool" }] })} />);
    const line = screen.getByTestId("working-line").textContent || "";
    expect(line).toContain("step 1");
    expect(line, "the ceiling is not a plan").not.toMatch(/of 80|limit/);
    expect(line).toContain("read text file");
    expect(line).not.toContain("mcp__filesystem__read_text_file");
  });

  it("a tool that ran is still a step", () => {
    render(<WorkingLine turn={aTurn({ stepCount: 1, caps: { toolCalls: 80 }, trace: [recall, { label: "web_search", detail: "hours" }] })} />);
    const line = screen.getByTestId("working-line").textContent || "";
    expect(line).toContain("step 1");
    expect(line, "the ceiling is not a plan").not.toMatch(/of 80|limit/);
  });
});

describe("where a routed turn says it is going", () => {
  it("says nothing about the lane from the provider's name: only a pin to this machine is known before a call", () => {
    for (const adapter of ["provider:ollama-local", "ollama-local", "ollama", "provider:anthropic", "provider:custom"]) {
      const turn: Record<string, unknown> = {};
      applyFrame("routed", { ns: "work", tier: "cheap", adapter, model: "m", allowed: true, local_only: false }, sinkOver(turn));
      expect(turn.local, adapter).toBeUndefined();
    }
    const pinned: Record<string, unknown> = {};
    applyFrame("routed", { ns: "work", tier: "cheap", adapter: "provider:anthropic", model: "m", allowed: true, local_only: true }, sinkOver(pinned));
    expect(pinned.local).toBe(true);
  });

  const call = (extra: Record<string, unknown>) => ({
    kind: "model_call", span_id: "m1", provider: "ollama-local", model: "qwen2.5:7b", status: "ok", cost: 0, ...extra,
  }) as unknown as NonNullable<Turn["steps"]>[number];
  const lane = () => screen.getByTestId("working-line").textContent || "";

  it("draws the lane its calls recorded, and a name that looks local is not a place", () => {
    const { unmount } = render(<WorkingLine turn={aTurn({ steps: [call({ local: true })] })} />);
    expect(lane()).toContain("on this machine");
    unmount();
    /* `ollama-local` re-pointed at another host: the provider reads local, the call recorded that it left. */
    render(<WorkingLine turn={aTurn({ steps: [call({ local: false })] })} />);
    expect(lane()).toContain("out to the cloud");
    expect(lane()).not.toContain("on this machine");
  });

  it("names no lane for a call that recorded nothing: never on this machine, and not asserted out to the cloud", () => {
    render(<WorkingLine turn={aTurn({ steps: [call({})] })} />);
    expect(lane()).not.toMatch(/on this machine|out to the cloud/);
  });

  it("names no lane before a call has said where it ran, whatever the model is called", () => {
    render(<WorkingLine turn={aTurn({ model: "qwen2.5:7b", steps: [] })} />);
    expect(lane()).not.toMatch(/on this machine|out to the cloud/);
  });

  it("keeps a route pinned to this machine on this machine until a call says otherwise", () => {
    render(<WorkingLine turn={aTurn({ local: true, steps: [] })} />);
    expect(lane()).toContain("on this machine");
  });
});

describe("who answers, as the turn says it", () => {
  const CHAIN_ROUTE = { ns: "work", tier: "cheap", adapter: "provider:claude", model: "claude/haiku", allowed: true, local_only: false,
                        rules_fired: ["chain(claude/haiku → ollama-local/qwen2.5:7b-instruct)"], cap_max_tool_calls: 80 };
  const PIN_ROUTE = { ...CHAIN_ROUTE, model: "qwen2.5:7b-instruct", rules_fired: ["provider-explicit(ollama-local/qwen2.5:7b-instruct)"] };
  const model = (extra: Record<string, unknown>) => ({ kind: "model_call", span_id: "m1", trace_id: "t1", provider: "ollama-local", status: "ok", cost: 0, ...extra });

  it("does not name the first member of the owner's chain: the chain skips it when it cannot answer, and a local model wrote the answer", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("routed", CHAIN_ROUTE, sinkOver(turn));
    expect(turn.model).toBeUndefined();
    expect(turn.caps).toBeDefined();                                   // routed is known; the working line still says what is being done
  });

  it("names the model a pick pinned the turn to, at once", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("routed", PIN_ROUTE, sinkOver(turn));
    expect(turn.model).toBe("qwen2.5:7b-instruct");
  });

  it("names the model that answered, from the call that recorded it, and the last answering call wins", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("routed", CHAIN_ROUTE, sinkOver(turn));
    applyFrame("span", model({ model: "qwen2.5:7b-instruct" }), sinkOver(turn));
    expect(turn.model).toBe("qwen2.5:7b-instruct");
    applyFrame("span", model({ span_id: "m2", model: "ollama-local/other" }), sinkOver(turn));
    expect(turn.model).toBe("ollama-local/other");
  });

  it("does not take the machinery's own call for the answerer: the intent read and the critic are pinned to a local model of their own", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("span", model({ model: "qwen-critic", overhead: true, purpose: "critic" }), sinkOver(turn));
    expect(turn.model).toBeUndefined();
  });

  it("says what it is doing without a name before the first call, and never the route's first member", () => {
    const turn: Record<string, unknown> = {};
    applyFrame("routed", CHAIN_ROUTE, sinkOver(turn));
    const { unmount } = render(<WorkingLine turn={aTurn({ ...turn, model: undefined })} />);
    const line = screen.getByTestId("working-line").textContent || "";
    expect(line).toContain("Reading your request…");
    expect(line).not.toContain("claude/haiku");
    unmount();
    render(<WorkingLine turn={aTurn({ model: undefined })} />);
    expect(screen.getByTestId("working-line").textContent).toContain("Getting ready…");
  });
});

describe("the door's own lost frame", () => {
  const SAID = "The agent stopped answering. This run waits for it to come back.";

  it("is said on the working line and in the trace, and the steps are marked as not whole", () => {
    const turn: Record<string, unknown> = {};
    const traced: unknown[] = [];
    applyFrame("lost", { trace_id: "t", reason: SAID }, { ...sinkOver(turn), trace: (row) => { traced.push(row); } });
    expect(turn.busyWith).toBe(SAID);
    expect(turn.stepsGap).toBe(true);
    expect(traced).toEqual([{ label: "gap", bad: true, detail: SAID }]);
  });

  it("is not the replay ring's: a frame that counts steps keeps its own sentence and leaves the working line alone", () => {
    const turn: Record<string, unknown> = {};
    const traced: { detail?: string }[] = [];
    applyFrame("lost", { frames: 12, reason: "the replay ring rolled" }, { ...sinkOver(turn), trace: (row) => { traced.push(row as { detail?: string }); } });
    expect(turn.busyWith).toBeUndefined();
    expect(traced[0].detail).toMatch(/^12 step\(s\) happened while disconnected/);
  });
});

describe("failed turn", () => {
  const NOW = 1_000_000_000_000;
  const BODY = "This model is busy. Try again in 58 s.\n\nI ran `ls -la` (14 lines) but could not compose the answer.\n\n```\nexit 0\n```";

  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(NOW); });
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  describe("the failed turn card", () => {
    it("says the first paragraph alone and keeps the rest behind Why, which is not the answer bar's Details", () => {
      render(<FailedTurn text={BODY} />);
      expect(screen.getByRole("alert").textContent).toBe("This model is busy. Try again in 58 s.");
      expect(screen.queryByText(/could not compose/)).toBeNull();
      const details = screen.getByRole("button", { name: "Why" });
      expect(details.getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(details);
      expect(details.getAttribute("aria-expanded")).toBe("true");
      expect(screen.getByText(/could not compose the answer/)).toBeTruthy();
    });

    it("tells the owner the vault's proxy refused the endpoint, with the fix, under the turn's own unchanged sentence", () => {
      const says = "The vault's proxy refused llm.example.com:443: it is not on its list of model hosts. Add the host to config/smokescreen/hostd.acl.yaml.";
      render(<FailedTurn text="chat-model did not answer: openai could not be reached" refusal={{ reason: "proxy_refused", host: "llm.example.com", port: 443, says }} />);
      expect(screen.getByRole("alert").textContent).toBe("chat-model did not answer: openai could not be reached");
      expect(screen.getByTestId("failed-proxy").textContent).toBe(says);
    });

    it("leads a turn whose model key or sign-in was refused to the providers, where the row says which", () => {
      render(<MemoryRouter><FailedTurn text="gpt did not answer: openai refused the key (401)" refusal={{ reason: "key_refused" }} /></MemoryRouter>);
      expect(screen.getByRole("link", { name: /Check the model.s sign-in/ }).getAttribute("href")).toBe("/models#providers");
    });

    it("leads a turn with no allowed model to Models, where one is allowed, and keeps the gate's own account behind Why", () => {
      const text = "No model can answer yet: none of the models you chose is allowed, so nothing was sent.\n\ncustom-model: 'custom' has no endpoint. The catalog row leaves `base_url` null";
      render(<MemoryRouter><FailedTurn text={text} refusal={{ reason: "no_model_allowed" }} /></MemoryRouter>);
      expect(screen.getByRole("alert").textContent).toBe("No model can answer yet: none of the models you chose is allowed, so nothing was sent.");
      expect(screen.getByRole("link", { name: /Allow a model in Models/ }).getAttribute("href")).toBe("/models#providers");
      expect(screen.queryByText(/base_url/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Why" }));
      expect(screen.getByText(/base_url/)).toBeTruthy();
    });

    it("draws no proxy line on a turn the proxy did not refuse", () => {
      render(<FailedTurn text="chat-model did not answer: openai could not be reached" />);
      expect(screen.queryByTestId("failed-proxy")).toBeNull();
    });

    it("has no Details when there is nothing behind the sentence, and no Retry unless a retry is wired", () => {
      render(<FailedTurn text="This model took too long to answer. Try again." />);
      expect(screen.queryByRole("button", { name: "Why" })).toBeNull();
      expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
    });

    it("says a card the owner denied was declined, with no Retry, since asking again would only raise the same card", () => {
      render(<FailedTurn text={`${DENIED} The action was never performed and this run is closed; nothing about it can be resumed.`} onRetry={() => {}} />);
      expect(screen.getByRole("alert").textContent).toBe("You declined this. The action was never performed and this run is closed; nothing about it can be resumed.");
      expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
    });

    it("keeps Retry on a denied cloud ask, whose own words say that asking again answers it on this machine", () => {
      const retry = vi.fn();
      render(<FailedTurn text={`${DENIED} This stays out of the cloud; ${ASK_AGAIN}.`} onRetry={retry} />);
      expect(screen.getByRole("alert").textContent).toMatch(/^You declined this\. This stays out of the cloud/);
      fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
      expect(retry).toHaveBeenCalledTimes(1);
    });

    it("counts a long wait in minutes beside Retry rather than thousands of seconds", () => {
      render(<FailedTurn text={BODY} backAt={NOW + 3_598_000} onRetry={() => {}} />);
      expect(screen.getByRole("button", { name: /Retry/ }).textContent).toBe("Retry in 60 min");
    });

    it("counts Retry down to the moment the model is back, then sends the same question once", () => {
      const retry = vi.fn();
      render(<FailedTurn text={BODY} backAt={NOW + 3_000} onRetry={retry} />);
      const button = screen.getByRole("button", { name: /Retry/ });
      expect((button as HTMLButtonElement).disabled).toBe(true);
      expect(button.textContent).toBe("Retry in 3 s");
      fireEvent.click(button);
      expect(retry).not.toHaveBeenCalled();
      act(() => { vi.advanceTimersByTime(1000); });
      expect(screen.getByRole("button", { name: /Retry/ }).textContent).toBe("Retry in 2 s");
      act(() => { vi.advanceTimersByTime(2000); });
      const ready = screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement;
      expect(ready.disabled).toBe(false);
      fireEvent.click(ready);
      expect(retry).toHaveBeenCalledTimes(1);
    });

    it("Retry is open at once when the model is not cooling", () => {
      const retry = vi.fn();
      render(<FailedTurn text={BODY} backAt={null} onRetry={retry} />);
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect(retry).toHaveBeenCalledTimes(1);
    });
  });

  describe("the countdown and the moment the model is back", () => {
    it("is the soonest cooling member, only when nobody answers now", () => {
      const chain = { chain: [{ unavailable_until_ms: NOW + 90_000, reason: "slow" }, { unavailable_until_ms: NOW + 30_000, reason: "rate-limited" }, {}] };
      expect(modelBackAt(chain)).toBe(NOW + 30_000);
      expect(modelBackAt({ ...chain, answers_now: "a/b" })).toBeNull();
      expect(modelBackAt({ chain: [{ unavailable_until_ms: NOW - 1, reason: "slow" }] })).toBeNull();
      expect(modelBackAt(null)).toBeNull();
    });

    it("counts only a cooldown that ends by itself: a dead model is waiting for the owner, not for the clock", () => {
      const dead = { chain: [{ unavailable_until_ms: NOW + 3_598_000, reason: "dead (404)" }] };
      expect(modelBackAt(dead), "an hour-long DEAD mark is not a Busy countdown").toBeNull();
      expect(["slow", "timed out", "rate-limited", "failing (502)", "cooling down"].map(busyReason)).toEqual([true, true, true, true, true]);
      expect(["dead (404)", "dead (503)", "not admitted — a refusal", "unreachable", "", null].map(busyReason)).toEqual([false, false, false, false, false, false]);
    });

    it("says a wait as the chain does: seconds under a minute and a half, then minutes, then hours, rounded up", () => {
      expect([1, 58, 89, 90, 3_598, 5_399, 5_400, 7_200].map(waitWords)).toEqual(["1 s", "58 s", "89 s", "2 min", "60 min", "90 min", "2 h", "2 h"]);
    });

    it("counts whole seconds up from now, and stops at zero", () => {
      function Probe({ at }: { at: number }) { return <p data-testid="s">{useSecondsUntil(at)}</p>; }
      render(<Probe at={NOW + 2_500} />);
      expect(screen.getByTestId("s").textContent).toBe("3");
      act(() => { vi.advanceTimersByTime(3000); });
      expect(screen.getByTestId("s").textContent).toBe("0");
      act(() => { vi.advanceTimersByTime(5000); });
      expect(screen.getByTestId("s").textContent).toBe("0");
    });
  });

  describe("the composer's pill while the only model is cooling", () => {
    const chain = { answers_now: null, chain: [
      { model: "ollama-local/qwen", available: false, answers_now: false, reason: "slow", unavailable_until_ms: NOW + 58_000 }] };
    const dead = { answers_now: null, chain: [
      { model: "ollama-local/qwen", available: false, answers_now: false, reason: "dead (404)", unavailable_until_ms: NOW + 3_598_000 }] };
    const pill = () => screen.getByRole("combobox", { name: "model" }).textContent;

    it("says Busy with the seconds left, then names the model again", () => {
      render(<MemoryRouter><ModelPick model={AUTO_MODEL} onModel={() => {}} chain={chain} models={[]} compact /></MemoryRouter>);
      expect(pill()).toBe("Busy, 58 s");
      act(() => { vi.advanceTimersByTime(59_000); });
      expect(pill()).toBe("Auto · qwen");
    });

    it("does not say Busy for a dead model, whose mark runs an hour: nobody answers now, and says so", () => {
      render(<MemoryRouter><ModelPick model={AUTO_MODEL} onModel={() => {}} chain={dead} models={[]} compact /></MemoryRouter>);
      expect(pill()).toBe("Auto · nobody answers now");
    });

    it("says a long cooldown in minutes", () => {
      render(<MemoryRouter><ModelPick model={AUTO_MODEL} onModel={() => {}}
        chain={{ ...chain, chain: [{ ...chain.chain[0]!, unavailable_until_ms: NOW + 4 * 60_000 - 500 }] }} models={[]} compact /></MemoryRouter>);
      expect(pill()).toBe("Busy, 4 min");
    });

    it("keeps 'nobody answers now' for a chain with no member that will be back", () => {
      render(<MemoryRouter><ModelPick model={AUTO_MODEL} onModel={() => {}} chain={{ answers_now: null, chain: [] }} models={[]} compact /></MemoryRouter>);
      expect(pill()).toBe("Auto · nobody answers now");
    });

    it("draws no add-a-provider line beside the pill: the menu's Manage models… is the one way to Models", () => {
      render(<MemoryRouter><ModelPick model={AUTO_MODEL} onModel={() => {}} chain={chain} models={[]} /></MemoryRouter>);
      expect(screen.queryByRole("link", { name: /add a provider in Models/ })).toBeNull();
    });
  });
});

describe("thinking", () => {
  describe("the thinking indicator", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it("counts from the run's own start, not from when it appeared on screen", () => {
      // The distinction the component exists to keep: a turn that began eight seconds before
      // this tab finished loading must say eight seconds, not zero. Counting mount time
      // would be wrong by exactly the interval a reader most wants explained.
      const started = Date.now() - 8_000;
      const { container } = render(<Elapsed startedAt={started} />);
      expect(container.textContent).toBe("8.0s");
    });

    it("keeps the ticking figure out of any live region, and out of the log it sits in: a screen reader does not read a figure rewritten ten times a second", () => {
      const { container } = render(<div role="log" aria-live="polite" aria-relevant="additions text"><Elapsed startedAt={Date.now()} /></div>);
      const figure = container.querySelector(".tnum")!;
      expect(figure.getAttribute("aria-hidden")).toBe("true");
      expect(figure.querySelector("[role=status], [aria-live]")).toBeNull();
      expect(container.querySelectorAll("[role=status]")).toHaveLength(0);
    });

    it("keeps ticking, because movement must never be the only signal a run is alive", () => {
      // This is the accessibility guarantee in one assertion. Under prefers-reduced-motion
      // the dots hold still; if the seconds did not advance, a reader who turned motion off
      // would be looking at a frozen line with no way to tell a live run from a hung one.
      const { container } = render(<Elapsed startedAt={Date.now()} />);
      expect(container.textContent).toBe("0.0s");
      act(() => { vi.advanceTimersByTime(1_500); });
      expect(container.textContent).toBe("1.5s");
    });

    it("says minutes once seconds stop being readable", () => {
      const { container } = render(<Elapsed startedAt={Date.now() - 95_000} />);
      expect(container.textContent).toBe("1m 35s");
    });

    it("stops its timer when it unmounts", () => {
      // A run that ends unmounts the line. An interval that outlives it is a wake-up every
      // 100ms for the life of the tab, on a screen that may hold a hundred finished turns.
      const clear = vi.spyOn(window, "clearInterval");
      const { unmount } = render(<Elapsed startedAt={Date.now()} />);
      unmount();
      expect(clear).toHaveBeenCalled();
    });

    it("is the product mark in its thinking state, hidden from the accessibility tree because the count already says it", () => {
      // A decorative glyph announced beside a live figure is noise, not access. The count is the accessible signal and it is a real one.
      const { container } = render(<ThinkingMark />);
      const mark = container.querySelector("svg.oa-mark");
      expect(mark).not.toBeNull();
      expect(mark!.getAttribute("data-state")).toBe("thinking");
      expect(mark!.getAttribute("aria-hidden")).toBe("true");
      expect(container.querySelector(".thinking-dots")).toBeNull();
    });

    it("says what it is reading with the mark before the words, as a status", () => {
      const { container } = render(<Reading>Reading the vault…</Reading>);
      const line = screen.getByRole("status");
      expect(line.textContent).toBe("Reading the vault…");
      expect(container.querySelector('svg[data-state="thinking"]')).not.toBeNull();
    });
  });
});

describe("turn speakers", () => {
  describe("who a turn is from, for a screen reader", () => {
    it("names the owner on a question and the assistant on an answer, in text that is not drawn", () => {
      render(<><Asked>Is it open?</Asked><Answered>Until six.</Answered></>);

      const said = screen.getAllByText(/said:/);
      expect(said.map((node) => node.textContent)).toEqual(["You said: ", "The assistant said: "]);
      for (const node of said) expect(node.className).toContain("sr-only");
      expect(screen.getByText("Is it open?")).toBeTruthy();
    });
  });
});

describe("undo after turn", () => {
  describe("an Undo tapped during a turn", () => {
    it("runs at once when no turn runs, and says it did not wait", () => {
      const undo = vi.fn();
      const { result } = renderHook(({ busy }) => useUndoAfterTurn(busy), { initialProps: { busy: false } });
      expect(result.current(undo)).toBe(false);
      expect(undo).toHaveBeenCalledTimes(1);
    });

    it("waits for the running turn, says it is waiting, and runs once, when the turn has ended", () => {
      const undo = vi.fn();
      const { result, rerender } = renderHook(({ busy }) => useUndoAfterTurn(busy), { initialProps: { busy: true } });
      expect(result.current(undo)).toBe(true);
      expect(undo).not.toHaveBeenCalled();
      rerender({ busy: true });
      expect(undo).not.toHaveBeenCalled();
      rerender({ busy: false });
      expect(undo).toHaveBeenCalledTimes(1);
      rerender({ busy: true });
      rerender({ busy: false });
      expect(undo).toHaveBeenCalledTimes(1);
    });

    it("is not lost when the page goes before the turn ends", () => {
      const undo = vi.fn();
      const { result, unmount } = renderHook(({ busy }) => useUndoAfterTurn(busy), { initialProps: { busy: true } });
      result.current(undo);
      unmount();
      expect(undo).toHaveBeenCalledTimes(1);
    });
  });
});

describe("live tail", () => {
  const frame = (n: number, total = 1230): ToolProgressFrame => ({
    trace_id: "t", span_id: "c1", tail: Array.from({ length: n }, (_, i) => `line ${total - n + i + 1}`), lines: total, bytes: total * 9, ts: 1,
  });

  /** A sink that only keeps what `patch` sets, as the turn would. */
  function sinkOver(fields: Record<string, unknown>): FrameSink {
    const noop = () => {};
    return { patch: (f) => Object.assign(fields, f), trace: noop, addThinking: noop, addCost: noop, rememberTrace: noop, addStream: noop, addUse: noop, addStep: noop };
  }

  describe("the live tail under a running tool", () => {
    it("draws the last five lines, dim and silent to a screen reader", () => {
      render(<LiveTail tail={frame(40)} />);
      const box = screen.getByTestId("live-tail");
      expect(box.getAttribute("aria-live")).toBe("off");
      expect(screen.getByTestId("live-tail-lines").textContent).toBe(["line 1226", "line 1227", "line 1228", "line 1229", "line 1230"].join(""));
    });

    it("opens the forty kept lines with show all, labelled against the total", () => {
      render(<LiveTail tail={frame(40)} />);
      fireEvent.click(screen.getByTestId("live-tail-toggle"));
      expect(screen.getByTestId("live-tail-lines").children).toHaveLength(40);
      expect(screen.getByTestId("live-tail").textContent).toContain("last 40 of 1,230");
      expect(screen.getByTestId("live-tail-toggle").getAttribute("aria-expanded")).toBe("true");
    });

    it("offers no toggle for a short tail and draws nothing for none", () => {
      render(<LiveTail tail={frame(3, 3)} />);
      expect(screen.queryByTestId("live-tail-toggle")).toBeNull();
      cleanup();
      const { container } = render(<LiveTail tail={undefined} />);
      expect(container.textContent).toBe("");
    });

    it("puts the line count beside the clock while the tool runs", () => {
      const turn = {
        key: 1, startedMs: Date.now(), session: "s", prompt: "build", output: "", state: "running", approvals: [], spent: 0, steps: [],
        stepCount: 1, trace: [{ label: "bash", source: "tool" }], toolUnder: "bash", toolTail: frame(5),
      } as unknown as Turn;
      render(<WorkingLine turn={turn} />);
      expect(screen.getByTestId("working-line").textContent).toContain("1,230 lines");
    });

    it("is set by tool_progress and stops when the call's span lands, or another call starts", () => {
      const turn: Record<string, unknown> = {};
      const sink = sinkOver(turn);
      applyFrame("tool_started", { trace_id: "t", span_id: "c1", tool: "bash", plugin: null, ts: 1 }, sink);
      applyFrame("tool_progress", frame(5), sink);
      expect((turn.toolTail as ToolProgressFrame).lines).toBe(1230);
      applyFrame("span", { kind: "tool_call", span_id: "c1", trace_id: "t" }, sink);
      expect(turn.toolTail).toBeUndefined();
      applyFrame("tool_progress", frame(5), sink);
      applyFrame("tool_started", { trace_id: "t", span_id: "c2", tool: "bash", plugin: null, ts: 2 }, sink);
      expect(turn.toolTail).toBeUndefined();
      applyFrame("tool_progress", frame(5), sink);
      applyFrame("tool_settled", { trace_id: "t", span_id: "c2", ts: 3 }, sink);
      expect(turn.toolTail).toBeUndefined();
    });

    it("follows each new frame in place", () => {
      const { rerender } = render(<LiveTail tail={frame(5, 10)} />);
      act(() => { rerender(<LiveTail tail={frame(5, 11)} />); });
      expect(screen.getByTestId("live-tail-lines").textContent?.endsWith("line 11")).toBe(true);
    });
  });
});
