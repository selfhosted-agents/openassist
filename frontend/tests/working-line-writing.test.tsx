/* A provider that sends its whole answer in one piece at the end (an endpoint that buffers while tools are offered) leaves the thread with nothing to show for half a
 * minute, and "Reading your request…" for all of it is wrong after the first few seconds on a cloud model. Once a turn that has run no tool has waited long enough with no word, the line says it
 * is waiting for the model, which claims neither reading nor writing; a model known to be on this machine keeps "Reading your request…", since reading a long prompt is most of its wait, and
 * only such a model is said to be slow to start on a chat's first turn. The clock counts from the send, and routing does not restart it. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyFrame } from "../src/kernel/lib/chatframes";
import { turnSink } from "../src/kernel/lib/turnsink";
import { SLOW_FIRST, WAITING_ON_MODEL, WorkingLine } from "../src/surfaces/chat/TurnParts";
import type { Turn } from "../src/kernel/lib/turntypes";


/* `/providers` as the server sends it: the owner's own endpoint is a gateway to the cloud (not on this machine), Ollama at its shipped address is. */
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: async (path: string) => (path === "/providers"
    ? { providers: [{ slug: "custom", base_url: "http://host.docker.internal:8766/v1", on_machine: false }, { slug: "ollama-local", on_machine: true }] }
    : {}),
}));

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

const aTurn = (fields: Partial<Turn> = {}): Turn => ({
  key: 1, startedMs: Date.now(), session: "s", prompt: "write about 700 words", output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [],
  model: "custom/claude/sonnet", caps: { toolCalls: 80 } as never, ...fields,
});
const line = () => screen.getByTestId("working-line").textContent || "";
const wait = (seconds: number) => act(() => { vi.advanceTimersByTime(seconds * 1000); });
/** The provider list's read and the hook's state, which resolve a few promises apart. */
const settle = () => act(async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve(); });

describe("a turn that has been waiting on its model with no word", () => {
  it("reads the request at first, and says it is waiting for the model once the wait has gone past a few seconds", () => {
    render(<WorkingLine turn={aTurn()} />);
    wait(2);
    expect(line()).toContain("Reading your request…");
    wait(5);
    expect(line()).toContain(WAITING_ON_MODEL);
    expect(line()).not.toContain("Reading your request…");
    expect(line()).not.toContain("Writing your answer…");
  });

  it("keeps reading the request on a model known to be on this machine, however long it takes", () => {
    render(<WorkingLine turn={aTurn({ local: true })} />);
    wait(40);
    expect(line()).toContain("Reading your request…");
    expect(line()).not.toContain(WAITING_ON_MODEL);
  });

  it("does not say it is waiting once words are coming", () => {
    render(<WorkingLine turn={aTurn({ output: "The" })} />);
    wait(20);
    expect(line()).toContain("Writing your answer…");
    expect(line()).not.toContain(WAITING_ON_MODEL);
  });

  it("is left alone when the turn names what it is waiting for, or is not routed yet", () => {
    render(<WorkingLine turn={aTurn({ waitingFor: "waiting 30 s for claude/sonnet — rate-limited" })} />);
    wait(20);
    expect(line()).toContain("waiting 30 s for claude/sonnet");
    expect(line()).not.toContain(WAITING_ON_MODEL);
    cleanup();
    render(<WorkingLine turn={aTurn({ model: undefined, caps: undefined })} />);
    wait(20);
    expect(line()).toContain("Getting ready…");
  });
});

describe("the first turn of a chat", () => {
  it("says a model on this computer can be slow to start only when the provider the route asks is on this machine, and waits for any other", async () => {
    render(<WorkingLine turn={aTurn({ asks: "custom", model: "claude/haiku" })} first />);
    await settle();
    wait(15);
    expect(line()).toContain(WAITING_ON_MODEL);
    expect(line()).not.toContain(SLOW_FIRST);
    cleanup();
    render(<WorkingLine turn={aTurn({ asks: "ollama-local", model: "qwen2.5:7b-instruct" })} first />);
    await settle();
    wait(15);
    expect(line()).toContain("Reading your request…");
    expect(line()).toContain(SLOW_FIRST);
  });

  it("counts one clock from the send: routing that ends seconds later does not start it again", () => {
    let turns = [aTurn({ model: undefined, caps: undefined })];
    const sink = { ...turnSink((change) => { turns = change(turns); }, 1), addCost: () => {}, rememberTrace: () => {} };
    render(<WorkingLine turn={turns[0]!} />);
    wait(5);
    applyFrame("routed", { model: "claude/haiku", adapter: "provider:custom", rules_fired: ["provider-explicit(custom/claude/haiku)"], started_ts: Date.now(), cap_max_tool_calls: 80 }, sink);
    expect(turns[0]!.asks).toBe("custom");
    cleanup();
    render(<WorkingLine turn={turns[0]!} />);
    wait(1);
    expect(line()).toMatch(/^Working\s*6\.\ds/);
  });
});

describe("a turn that has run a tool", () => {
  it("names the tool while it runs, and says the answer is being written once words come after it, never the tool it finished", () => {
    let turns = [aTurn()];
    const sink = { ...turnSink((change) => { turns = change(turns); }, 1), addCost: () => {}, rememberTrace: () => {} };
    const said = () => { cleanup(); render(<WorkingLine turn={turns[0]!} />); return line(); };
    applyFrame("delta", { label: "answer", channel: "answer", block: "b1", text: "Let me look." }, sink);
    applyFrame("tool_started", { trace_id: "t", span_id: "c1", tool: "bash", plugin: null, ts: 1 }, sink);
    expect(said()).toContain("bash");
    expect(said()).not.toContain("Writing your answer…");
    applyFrame("span", { outcome: "ran", kind: "tool_call", trace_id: "t", span_id: "c1", tool: "bash", status: "ok", allowed: 1, step: 1, ts: 2 }, sink);
    applyFrame("delta", { label: "answer", channel: "answer", block: "b2", text: "Here is what I found" }, sink);
    expect(said()).toContain("Writing your answer…");
    expect(said()).not.toContain("bash");
    applyFrame("tool_started", { trace_id: "t", span_id: "c2", tool: "mcp__filesystem__read_text_file", plugin: "filesystem", ts: 3 }, sink);
    expect(said()).toContain("read text file");
    expect(said()).not.toContain("Writing your answer…");
    // A message read after the answer had begun, or a plan accepted, starts a model call that has written nothing yet: no answer is being written until its first word.
    applyFrame("span", { outcome: "ran", kind: "tool_call", trace_id: "t", span_id: "c2", tool: "mcp__filesystem__read_text_file", status: "ok", allowed: 1, step: 2, ts: 4 }, sink);
    applyFrame("delta", { label: "answer", channel: "answer", block: "b3", text: "The file says" }, sink);
    expect(said()).toContain("Writing your answer…");
    applyFrame("steer_taken", { trace_id: "t", message_ids: [7], skipped_calls: [], answered: true }, sink);
    expect(said()).not.toContain("Writing your answer…");
    applyFrame("delta", { label: "answer", channel: "answer", block: "b4", text: "Shorter, then:" }, sink);
    expect(said()).toContain("Writing your answer…");
    applyFrame("resumed", { trace_id: "t" }, sink);
    expect(said()).not.toContain("Writing your answer…");
  });
});

describe("tool running", () => {
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  const aTurn = (fields: Partial<Turn> = {}): Turn => ({
    key: 1, startedMs: Date.now(), session: "s", prompt: "run the checks", output: "", state: "running", approvals: [], spent: 0, steps: [],
    model: "claude/haiku", caps: { toolCalls: 80 } as never, stepCount: 1,
    trace: [{ label: "bash", source: "tool" }] as never, ...fields,
  });
  const line = () => screen.getByTestId("working-line").textContent || "";
  const wait = (seconds: number) => act(() => { vi.advanceTimersByTime(seconds * 1000); });

  describe("the working line while a tool runs", () => {
    it("says the tool is running and for how long, never that the run went quiet", () => {
      vi.useFakeTimers();
      render(<WorkingLine turn={aTurn({ toolUnder: "bash" })} />);
      wait(45);
      expect(line()).toMatch(/running 4\ds/);
      expect(line()).not.toContain("quiet");
      wait(150);
      expect(line()).toMatch(/running 3m \d+s/);
    });

    it("still says quiet when nothing is running and nothing has moved", () => {
      vi.useFakeTimers();
      render(<WorkingLine turn={aTurn()} />);
      wait(30);
      expect(line()).toMatch(/quiet \d+s/);
    });
  });
});

describe("the live line's verbs", () => {
  it("says what a helper tool does, never its name", () => {
    render(<WorkingLine turn={aTurn({ trace: [{ label: "spawn", source: "tool" }] as never, stepCount: 2 })} />);
    expect(line()).toContain("Starting helpers");
    expect(line()).not.toMatch(/\bspawn\b/);
    cleanup();
    render(<WorkingLine turn={aTurn({ toolUnder: "join", trace: [{ label: "spawn", source: "tool" }] as never })} />);
    expect(line()).toContain("Collecting results");
  });
});
