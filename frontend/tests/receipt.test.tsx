/* THE RECEIPT: model, calls, what stopped on a card, and the hosts a turn left and stayed. The wall: a turn that used Gmail and a
 * local plugin names both, a call that made no claim (a built-in tool, a held call that never ran, a row from before the field) names
 * no host, and a turn reloaded from the session's `work` spans reads the same as the one watched.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Timeline } from "../src/surfaces/chat/Timeline";
import { pluginOf } from "../src/kernel/lib/pluginName";
import { receiptOf, speedWord, priceWord, openTasks, stayed, withStoredReach, type Facts } from "../src/surfaces/chat/receiptFacts";
import type { SpanFrame, TraceStep } from "../src/contract/wire";
import { leftWords, vendorOf } from "../src/surfaces/chat/Endpoint";
import { claimsChange, NO_TOOL_RAN, NoToolRan, showsNoToolRan } from "../src/surfaces/chat/NoToolRan";
import { Receipt } from "../src/surfaces/chat/Receipt";
import { callsOf } from "../src/kernel/lib/calls";
import { Steps } from "../src/surfaces/chat/Steps";
import { TraceBlocks } from "../src/surfaces/chat/TraceBlocks";
import { traceRows } from "../src/surfaces/chat/traceRows";
import { CitedAnswer } from "../src/surfaces/chat/Cited";
import { reduce } from "../src/kernel/lib/tracesteps";
import { Thread } from "../src/surfaces/chat/Thread";
import { mergeThread } from "../src/surfaces/chat/merge";
import type { Message, Turn } from "../src/kernel/lib/turntypes";
import fixture from "./fixtures/wire/child-reach.json";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const GMAIL = "mcp__google-workspace__search_gmail_messages";
const FILES = "mcp__filesystem__read_text_file";
const T0 = 1_000_000;

const model = (over: Partial<Extract<TraceStep, { kind: "model_call" }>> = {}): TraceStep => ({
  seq: 1, kind: "model_call", ts: T0 + 100, span_id: "m1", parent_id: null, provider: "custom", model: "stub-large",
  tier: "fast", tokens_in: 10, tokens_out: 5, cache_read: 0, cost: 0.004, allowed: 1, latency_ms: 100, status: "ok", ...over,
});
const tool = (span: string, name: string, over: Partial<Extract<TraceStep, { kind: "tool_call" }>> = {}): TraceStep => ({
  seq: 2, kind: "tool_call", ts: T0 + 200, span_id: span, parent_id: null, tool: name, input: {}, says: "ok", outcome: "ran", allowed: 1,
  status: "ok", latency_ms: 20, step: 1, ...over,
});
const THE_TURN: TraceStep[] = [
  model({ local: false }),
  tool("c1", GMAIL, { hosts: ["gmail.googleapis.com", "www.googleapis.com"] }),
  tool("c2", FILES, { hosts: [] }),
  tool("c3", "memory_search"),
];

beforeEach(() => {
  mocks.api.mockImplementation((path: string) => (path === "/providers"
    ? Promise.resolve({ providers: [{ slug: "custom", base_url: "https://api.freellm.example/v1" }] })
    : Promise.reject(new Error(`unexpected call: ${path}`))));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("the facts", () => {
  it("a turn that used Gmail and a local connector names both hosts, and a built-in tool names none", () => {
    const facts = receiptOf(THE_TURN, "stub-large", null, false);
    expect(facts.calls).toBe(3);
    expect(facts.left).toEqual(["gmail.googleapis.com", "www.googleapis.com"]);
    expect(facts.stayed).toEqual(["filesystem"]);
    expect(facts.endpoints).toEqual([{ slug: "custom", left: true }]);
  });

  it("a local model with a web fetch names web under Left, so Stayed is never the only place cell", () => {
    const local = model({ provider: "ollama", local: true, cost: 0 });
    const facts = receiptOf([local, tool("c1", "web_fetch"), tool("c2", "web_search")], "llama", null, false);
    expect(facts.left).toEqual(["web"]);
    expect(facts.endpoints).toEqual([{ slug: "ollama", left: false }]);
    // A fetch that was held or refused reached nothing.
    expect(receiptOf([local, tool("c3", "web_fetch", { outcome: "held", status: "needs_approval", allowed: 0 }),
      tool("c4", "web_search", { outcome: "refused", allowed: 0, status: "denied" })], "llama", null, false).left).toEqual([]);
  });

  it("a connector call that ran with no recorded hosts is counted unrecorded and never stayed", () => {
    const local = model({ provider: "ollama", local: true, cost: 0 });
    const facts = receiptOf([local, tool("c1", GMAIL), tool("c2", "memory_search")], "llama", null, false);
    expect(facts).toMatchObject({ unrecorded: 1, left: [], stayed: [] });
    // A held plugin call ran nothing, so there is nothing unrecorded about it.
    expect(receiptOf([tool("c3", GMAIL, { outcome: "held", status: "needs_approval", allowed: 0 })], null, null, true).unrecorded).toBe(0);
  });

  it("a call that did not run reached nothing, and a row with no hosts makes no claim", () => {
    const facts = receiptOf([
      tool("c1", GMAIL, { outcome: "held", status: "needs_approval", allowed: 0, hosts: ["gmail.googleapis.com"] }),
      tool("c2", GMAIL, { outcome: "refused", allowed: 0, status: "denied", hosts: ["gmail.googleapis.com"] }),
      tool("c3", GMAIL),
    ], null, null, false);
    expect(facts.left).toEqual([]);
    expect(facts.stayed).toEqual([]);
  });

  it("counts a card as asked whatever was decided, waiting only while pending, and a refusal as refused", () => {
    // The held call and its resumed run share a span: one call, one card.
    const decided = [tool("c1", GMAIL, { outcome: "held", status: "needs_approval", allowed: 0 }), tool("c1", GMAIL, { hosts: ["gmail.googleapis.com"] })];
    expect(receiptOf(decided, null, null, false)).toMatchObject({ calls: 1, asked: 1, waiting: 0, left: ["gmail.googleapis.com"] });

    const pending = [tool("c2", GMAIL, { outcome: "held", status: "needs_approval", allowed: 0 })];
    expect(receiptOf(pending, null, 1, true)).toMatchObject({ calls: 1, asked: 0, waiting: 1 });
    expect(receiptOf(pending, null, null, true)).toMatchObject({ waiting: 1 });
    expect(receiptOf(pending, null, null, false)).toMatchObject({ waiting: 0, asked: 1 });

    const off = [tool("c3", "mcp__discord__send_message", { outcome: "refused", allowed: 0, status: "denied" })];
    expect(receiptOf(off, null, null, false)).toMatchObject({ calls: 1, refused: 1, asked: 0 });
  });

  it("does not say Stayed for the control plane's own local thinking beside a model that was asked and failed", () => {
    const recall = model({ provider: "ollama-local", local: true, cost: 0, overhead: true, purpose: "recall" });
    const failed = model({ provider: "freellmapi", model: "agnes-2.5-flash", status: "error", cost: 0, local: false });
    expect(receiptOf([recall, failed], "agnes-2.5-flash", null, false).endpoints).toEqual([{ slug: "freellmapi", left: true }]);
    // The answer's own endpoint still says Stayed when it is local, side call or not; and a side call that left still says Left.
    const answered = model({ provider: "ollama-local", local: true, cost: 0 });
    expect(receiptOf([recall, answered], "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: false }]);
    const critic = model({ provider: "freellmapi", overhead: true, purpose: "critic", cost: 0.001, local: false });
    expect(receiptOf([answered, critic], "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: false }, { slug: "freellmapi", left: true, side: true }]);
  });

  it("names no endpoint for a call that was refused before anything was sent", () => {
    const refused = model({ provider: "freellmapi", status: "refused", cost: 0 });
    expect(receiptOf([refused], "auto", null, false).endpoints).toEqual([]);
    expect(receiptOf([model({ provider: "freellmapi", status: "error", cost: 0, local: false })], "auto", null, false).endpoints).toEqual([{ slug: "freellmapi", left: true }]);
  });

  it("counts a call that was sent and then refused from its own row, once, and the refusal that follows adds nothing", () => {
    // The daemon check refuses an answer the local daemon already gave (`AgentLoop._cut_by_the_daemon`): the call's row, then the turn's refused ending.
    const sent = model({ provider: "ollama-local", local: true, cost: 0 });
    const ending = model({ provider: "ollama-local", local: true, cost: 0, status: "refused", span_id: "m2" });
    expect(receiptOf([sent, ending], "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: false }]);
    // Re-pointed at another host, the sent call's row records that it left and the receipt reads Left through it, not through the refusal.
    const away = model({ provider: "ollama-local", cost: 0, local: false });
    expect(receiptOf([away, { ...away, status: "refused", span_id: "m2" }], "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: true }]);
  });

  describe("a prompt that was sent has left, whatever came of the call", () => {
    /* The rows the server writes for a chain `[ollama-local, anthropic]` with `ollama-local` cooling and `anthropic` failing a 500 (`tests/reads/test_receipt_locality.py`): the member
       passed over unasked, the member sent the prompt that failed, and the turn's own ending, which names the first member and records that the prompt went to the cloud (`local: false`). */
    const skip = (provider: string, status: "skipped" | "failed", over: Record<string, unknown> = {}) => ({
      ...model({ provider, model: provider, status, cost: 0, tokens_in: 0, tokens_out: 0 }), kind: "model_skip" as const, ...over,
    }) as unknown as TraceStep;
    const passedOver = skip("ollama-local", "skipped", { local: true });
    const sentAndFailed = skip("anthropic", "failed", { local: false });
    const ending = model({ provider: "ollama-local", model: "qwen", status: "error", cost: 0, span_id: "m-end", local: false });

    it("a cloud member that was sent the prompt and failed is Left, and the member passed over unasked is not counted", () => {
      const facts = receiptOf([passedOver, sentAndFailed, ending], "qwen", null, false);
      expect(facts.endpoints.find((e) => e.slug === "anthropic")).toEqual({ slug: "anthropic", left: true });
      expect(facts.endpoints.some((e) => !e.left)).toBe(false);
      expect(receiptOf([passedOver, ending], "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: true }]);
      expect(receiptOf([passedOver], "qwen", null, false).endpoints).toEqual([]);
    });

    it("a cloud member that failed before a local one answered is Left beside the local answer", () => {
      const answered = model({ provider: "ollama-local", model: "qwen", local: true, cost: 0, span_id: "m2" });
      expect(receiptOf([sentAndFailed, answered], "qwen", null, false).endpoints).toEqual([
        { slug: "anthropic", left: true }, { slug: "ollama-local", left: false }]);
    });

    it("a local member that was sent the prompt and failed stays", () => {
      expect(receiptOf([skip("ollama-local", "failed", { local: true })], "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: false }]);
    });

    it("counts a member a background task sent the prompt to and that failed, and not one it passed over", () => {
      const answered = model({ provider: "ollama-local", model: "qwen", local: true, cost: 0, span_id: "m2" });
      const spawn = { ...tool("c1", "spawn", { says: JSON.stringify({ subagent: "t-child" }) }), reach: [sentAndFailed, passedOver, answered], unfinished: 0 };
      expect(receiptOf([spawn as unknown as TraceStep], "qwen", null, false).endpoints).toEqual([
        { slug: "anthropic", left: true }, { slug: "ollama-local", left: false }]);
    });
  });

  it("reads the session's work spans the same as the steps they were stored from", () => {
    const work = THE_TURN.map((row) => ({ ...row })) as unknown as SpanFrame[];
    expect(receiptOf(work, "stub-large", null, false)).toEqual(receiptOf(THE_TURN, "stub-large", null, false));
  });

  it("finds the connector of a wire name and only of a wire name", () => {
    expect(pluginOf(GMAIL)).toBe("google-workspace");
    expect(pluginOf("mcp__a__b__c")).toBe("a");
    expect(pluginOf("memory_search")).toBeNull();
    expect(pluginOf("mcp__nothing")).toBeNull();
  });
});

describe("the speed line", () => {
  const warm = model({ tokens_in: 400, cache_read: 1600, timings: { ttft_ms: 1800 } });

  it("says the first call's first word and how much of what the turn's own calls read came from the cache", () => {
    const facts = receiptOf([warm, tool("c1", "memory_search"), model({ span_id: "m2", tokens_in: 100, cache_read: 900, timings: { ttft_ms: 300 } })], "stub-large", null, false);
    expect(facts).toMatchObject({ firstWordMs: 1800, read: 3000, cached: 2500 });
    expect(speedWord(facts)).toBe("First word 1.8 s · 83% reused");
  });

  it("counts only the turn's own calls, reads a first word kept as JSON text, and says nothing for a turn that recorded neither", () => {
    const recall = model({ span_id: "r", overhead: true, tokens_in: 900, cache_read: 0, timings: { ttft_ms: 50 } });
    expect(receiptOf([recall, warm], null, null, false)).toMatchObject({ firstWordMs: 1800, read: 2000, cached: 1600 });
    expect(receiptOf([model({ timings: '{"ttft_ms": 2500}', tokens_in: 0, cache_read: 0 })], null, null, false).firstWordMs).toBe(2500);
    expect(speedWord(receiptOf([tool("c1", "memory_search")], null, null, false))).toBeNull();
    expect(speedWord(receiptOf([model({ tokens_in: 1000, cache_read: 0 })], null, null, false))).toBe("0% reused");
  });

  it("draws the line in the receipt, for a watched turn and a reloaded one alike", () => {
    render(<MemoryRouter><Timeline steps={[warm]} traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-speed").textContent).toBe("First word 1.8 s · 80% reused");
    cleanup();
    const reloaded = [{ kind: "model_call", provider: "ollama", local: true, tokens_in: 400, cache_read: 1600, timings: { ttft_ms: 1800 } }] as unknown as SpanFrame[];
    render(<MemoryRouter><Timeline work={reloaded} model="stub-large" traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-speed").textContent).toBe("First word 1.8 s · 80% reused");
  });
});

describe("the receipt line", () => {
  it("says Left with the connector's hosts and the model's endpoint host, Stayed with the local connector, and the cost", async () => {
    render(<MemoryRouter><Timeline steps={THE_TURN} traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    const left = screen.getByTestId("receipt-left");
    const stayed = screen.getByTestId("receipt-stayed");
    await waitFor(() => expect(left.textContent).toContain("api.freellm.example"));
    expect(left.textContent).toContain("Left this machine: gmail.googleapis.com, www.googleapis.com, api.freellm.example");
    expect(stayed.textContent).toBe("Stayed on this machine: filesystem");
    expect(screen.getByTestId("receipt-calls").textContent).toBe("3 calls");
    expect(screen.getByTestId("receipt").textContent).toContain("$0.004");
    expect(screen.getByTestId("receipt").textContent).not.toContain("$0.0040");
    expect(left.getAttribute("title")).toMatch(/places this answer's tools could reach.*not a log of what it sent/);
  });

  it("says what Left means on a tap or a key, not on a hover alone, and again closes it", async () => {
    render(<MemoryRouter><Timeline steps={THE_TURN} traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    const label = screen.getByRole("button", { name: "What Left this machine means" });
    expect(label.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByTestId("receipt-could-reach")).toBeNull();
    fireEvent.click(label);
    expect(label.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByTestId("receipt-could-reach").textContent).toMatch(/places this answer's tools could reach.*not a log of what it sent/);
    fireEvent.click(label);
    expect(screen.queryByTestId("receipt-could-reach")).toBeNull();
    await waitFor(() => expect(screen.getByTestId("receipt-left").textContent).toContain("api.freellm.example"));
    expect(screen.getByTestId("receipt-left").textContent).toContain("Left this machine: gmail.googleapis.com");
  });

  it("says hosts not recorded beside a local model for a connector call stored before the field, and names a fetch as a web page", () => {
    const stored = [model({ provider: "ollama", local: true, cost: 0 }), tool("c1", GMAIL), tool("c2", "web_fetch")];
    render(<MemoryRouter><Timeline steps={stored} traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-left").textContent).toBe("Left this machine: a web page");
    expect(screen.getByTestId("receipt-unrecorded").textContent).toBe("not recorded where a connector call could reach");
    expect(screen.getByTestId("receipt-stayed").textContent).toBe("Stayed on this machine: ollama");
  });

  it("names the page a fetch read by its host, and says in plain words that the answer used it", () => {
    const local = model({ provider: "ollama", local: true, cost: 0 });
    const fetched = [local, tool("c1", "web_fetch", { input: { url: "https://example.com/a?b=1" } })];
    expect(receiptOf(fetched, "llama", null, false)).toMatchObject({ left: ["web"], pages: ["example.com"], fetched: true, searched: false });
    render(<MemoryRouter><Timeline steps={fetched} traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-left").textContent).toBe("Left this machine: example.com");
    fireEvent.click(screen.getByRole("button", { name: "What Left this machine means" }));
    expect(screen.getByTestId("receipt-could-reach").textContent).toBe("This answer used a web page: example.com.");
  });

  it("says a search that read no page as a web search", () => {
    const searched = [model({ provider: "ollama", local: true, cost: 0 }), tool("c1", "web_search")];
    render(<MemoryRouter><Timeline steps={searched} traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-left").textContent).toBe("Left this machine: a web search");
    fireEvent.click(screen.getByRole("button", { name: "What Left this machine means" }));
    expect(screen.getByTestId("receipt-could-reach").textContent).toBe("This answer used a web search.");
  });

  it("says a reloaded turn's waiting card as waiting and shows no host it never claimed", () => {
    const held = [tool("c1", GMAIL, { outcome: "held", status: "needs_approval", allowed: 0 })] as unknown as SpanFrame[];
    render(<MemoryRouter><Timeline work={held} model="stub-large" traceId="t1" waiting onInspect={() => {}} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-calls").textContent).toBe("1 call · 1 waiting");
    expect(screen.queryByTestId("receipt-left")).toBeNull();
  });
});

describe("two facts", () => {
  const FACTS = (over: Partial<Facts> = {}): Facts => ({
    model: "claude/haiku", calls: 2, asked: 0, waiting: 0, refused: 0, left: [], pages: [], fetched: false, searched: false, stayed: [],
    unrecorded: 0, passedOver: [], endpoints: [{ slug: "claude", left: true }], models: {}, unsaid: 0, thinking: [], cost: 0.0004, unpriced: 0,
    firstWordMs: 2100, read: 1000, cached: 880, modelCalls: 1, unreported: 0, open: 0, context: null, ...over,
  });

  const shown = (id: string) => screen.getByTestId(id).closest("[hidden]") === null;
  const draw = (facts: Facts, detailed = false) => render(<MemoryRouter><Receipt facts={facts} partial={false} detailed={detailed} /></MemoryRouter>);

  describe("the receipt", () => {
    it("shows the model and where it went, and keeps the figures under Details", () => {
      draw(FACTS());
      expect(shown("receipt-model")).toBe(true);
      expect(screen.getByTestId("receipt-left").textContent).toMatch(/^Left this machine: /);
      for (const id of ["receipt-calls", "receipt-speed", "receipt-price"]) expect(shown(id)).toBe(false);
      expect(screen.getByTestId("receipt-speed").textContent).toBe("First word 2.1 s · 88% reused");
    });

    it("says Stayed on this machine when nothing left", () => {
      draw(FACTS({ endpoints: [{ slug: "ollama", left: false }], cost: 0 }));
      expect(screen.getByTestId("receipt-stayed").textContent).toBe("Stayed on this machine: ollama");
      expect(shown("receipt-stayed")).toBe(true);
      expect(screen.queryByTestId("receipt-left")).toBeNull();
    });

    it("draws the figures once Details is open", () => {
      draw(FACTS(), true);
      for (const id of ["receipt-calls", "receipt-speed", "receipt-price"]) expect(shown(id)).toBe(true);
    });

    it("says what was sent, by part, under Details (Hermes parity G4)", () => {
      const sent = { persona: 812, memory: 0, system: 300, history: 40, results: 0, schemas: 1_904 };
      draw(FACTS({ context: { percent: 10, rebuilds: 0, misses: 0, sent } }), true);
      expect(screen.getByTestId("receipt-sent").textContent)
        .toBe("What was sent: persona about 812 tokens · instructions about 300 tokens · the chat so far about 40 tokens · tool list about 1,904 tokens");
    });
  });
});
