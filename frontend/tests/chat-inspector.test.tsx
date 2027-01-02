/* The turn inspector: a slide-over / bottom sheet with Timeline, Tools, Subagents, Browser
 * and Raw JSON tabs plus the turn's own cost footer, one click from the trace the receipt
 * unfolds in the thread. Every number here is real: the tests below assert the trace's
 * footer opens the inspector, the tabs render the turn's own steps, and the empty states
 * are honest rather than invented.
 */
import { act, fireEvent, render, screen, within, waitFor, cleanup } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useParams } from "react-router-dom";
import { beforeAll, beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { forgetHistory } from "../src/kernel/shell/decisionRecords";
import { clock } from "../src/kernel/ui/clock";
import { Thread } from "../src/surfaces/chat/Thread";
import { Timeline } from "../src/surfaces/chat/Timeline";
import TurnInspector from "../src/surfaces/chat/TurnInspector";
import SubagentTree from "../src/surfaces/chat/SubagentTree";
import type { SubagentNode, SubagentTree as SubagentTreeWire, TraceStep } from "../src/contract/wire";
import type { Message, Turn, SpanFrame } from "../src/kernel/lib/turntypes";
import Chat from "../src/surfaces/chat/Chat";
import { rememberTitles } from "../src/kernel/lib/chatName";
import { ModelPick } from "../src/surfaces/chat/ModelPick";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { useOpensNewChat } from "../src/surfaces/chat/openNew";
import { App } from "../src/kernel/shell/App";
import { turnSink } from "../src/kernel/lib/turnsink";
import { formatDuration } from "../src/kernel/lib/format";
import { RunOpened } from "../src/surfaces/chat/RunOpened";
import { useSeededDraft } from "../src/surfaces/chat/useSeededDraft";
import { ApprovalSheet } from "../src/surfaces/chat/ApprovalSheet";
import { LiveMark } from "../src/surfaces/chat/SessionRow";
import { Answered, Asked } from "../src/surfaces/chat/Turn";
import { AskedText } from "../src/surfaces/chat/AskedText";
import type { Approval } from "../src/kernel/lib/approvaltypes";
import { deferred, type Deferred } from "./fixtures/deferred";
import served from "./fixtures/wire/chat-offer-card.json";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

const STEPS: TraceStep[] = [
  { seq: 0, kind: "prompt", ts: 1_000, text: "look into bikes" },
  { seq: 1, kind: "thinking", ts: 1_100, parent_id: "m1", text: "let me think", index: 0 },
  { seq: 2, kind: "tool_call", ts: 1_200, span_id: "c1", parent_id: null,
    tool: "memory_search", input: null, says: "3 claims", outcome: "ran", allowed: 1, status: "ok",
    latency_ms: 412, step: 1, input_summary: 'query: "bikes"' },
  { seq: 3, kind: "tool_call", ts: 1_300, span_id: "c2", parent_id: null,
    tool: "web_search", input: null, says: "", outcome: "held", allowed: null, status: "needs_approval",
    latency_ms: 0, step: 2, input_summary: 'query: "bike prices"' },
  { seq: 4, kind: "model_call", ts: 2_000, span_id: "m1", parent_id: null,
    provider: "custom", model: "stub-large", tier: "fast",
    tokens_in: 100, tokens_out: 50, cache_read: 25, cost: 0.0041,
    allowed: 1, latency_ms: 1_200, status: "ok" },
];

const TURN: Turn = {
  key: 1, startedMs: 1_000, session: "s1", prompt: "look into bikes",
  output: "The bike is Nimbus.", trace: [], state: "done", approvals: [],
  spent: 0.0041, tokensIn: 100, tokensOut: 50, cacheRead: 25,
  model: "stub-large", local: true, traceId: "t1", steps: STEPS,
};

/* Every api call returns a deferred the test releases under act (`flush`), and a call a
 * release itself provokes is released in the same flush. The lazy chunks are loaded once up
 * front, so they resolve in the microtasks an `act` drains, not on the loader's clock. A
 * flush the test does not make leaves the screen as it was, and the `getBy*` fails at once. */
type Answer = (path: string, init?: { method?: string }) => unknown;
let pending: { path: string; init?: { method?: string }; d: Deferred<unknown> }[] = [];
let answer: Answer = () => { throw new Error("no answers installed"); };

function serve(next: Answer) {
  answer = next;
}

async function flush() {
  for (let released = 1; released > 0;) {
    await act(async () => {
      const batch = pending.splice(0);
      released = batch.length;
      for (const { path, init, d } of batch) {
        try { d.resolve(answer(path, init)); } catch (e) { d.reject(e); }
      }
    });
  }
}

/** Run `fn` under act and let every promise and lazy chunk it started settle. */
const settle = (fn: () => void = () => {}) => act(async () => { fn(); });
const pick = (name: string) => settle(() => { fireEvent.click(screen.getByRole("tab", { name })); });

const DEFAULTS: Answer = (path) => {
  if (path === "/approvals") return [];
  if (path.startsWith("/approvals?")) return { items: [], total: 0 };
  if (path === "/providers") return { providers: [] };
  throw new Error(`unexpected call: ${path}`);
};

beforeAll(async () => {
  await Promise.all([
    import("../src/surfaces/chat/TimelineBody"), import("../src/surfaces/chat/Endpoint"),
    import("../src/surfaces/chat/SubagentTree"),
    import("../src/surfaces/chat/TurnInspector"),
  ]);
});

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  pending = [];
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    const d = deferred<unknown>();
    pending.push({ path, init, d });
    return d.promise;
  });
  serve(DEFAULTS);
});

describe("the receipt, with an inspector behind the trace it unfolds", () => {
  it("unfolds the trace under the turn and offers the inspector from its footer", async () => {
    const onInspect = vi.fn();
    render(<MemoryRouter><Timeline steps={STEPS} traceId="t1" onInspect={onInspect} /></MemoryRouter>);
    const toggle = screen.getByTestId("timeline-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByTestId("trace-inline")).toBeNull();
    await settle(() => { fireEvent.click(toggle); });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const trace = screen.getByTestId("trace-inline");
    expect(onInspect).not.toHaveBeenCalled();
    const link = within(trace).getByTestId("trace-inspect");
    expect(link.tagName).toBe("A");
    expect(link.textContent).toBe("Open the whole conversation ");
    expect(link.getAttribute("href")).toBe("/chat/run/t1");
    fireEvent.click(link);
    expect(onInspect).toHaveBeenCalledTimes(1);
    expect(within(trace).queryByText("Open the turn inspector")).toBeNull();
  });

  it("a gapped turn's note points at the trace, not at an expansion", () => {
    render(<Timeline steps={STEPS} traceId="t1" stepsGap onInspect={() => {}} />);
    expect(screen.getByTestId("timeline-gap-note").textContent)
      .toContain("open the trace to refresh");
  });
});

describe("the turn inspector", () => {
  async function open(turn: Turn = TURN, question = "look into bikes") {
    const onClose = vi.fn();
    await settle(() => { render(<TurnInspector turn={turn} question={question} onClose={onClose} />); });
    return onClose;
  }

  it("says where the turn ran from what its calls recorded, and nothing before one has", async () => {
    const model = (extra: Partial<TraceStep>) => ({ ...STEPS[STEPS.length - 1], ...extra }) as TraceStep;
    const { local: _pin, ...unpinned } = TURN;
    await open({ ...unpinned, steps: [model({ provider: "ollama-local", local: true })] });
    expect(within(screen.getByTestId("turn-inspector")).getByText("stub-large · stayed on this machine")).toBeTruthy();
  });

  it("does not read a local-looking provider as Stayed: a call that recorded it left is Left", async () => {
    const { local: _pin, ...unpinned } = TURN;
    await open({ ...unpinned, steps: [{ ...STEPS[STEPS.length - 1], provider: "ollama-local", local: false } as TraceStep] });
    const panel = screen.getByTestId("turn-inspector");
    expect(within(panel).getByText("stub-large · left this machine")).toBeTruthy();
    expect(within(panel).queryByText(/stayed on this machine/)).toBeNull();
  });

  it("says nothing of where a call ran when it recorded nothing: never Stayed, and not asserted Left", async () => {
    const { local: _pin, ...unpinned } = TURN;
    await open({ ...unpinned, steps: [{ ...STEPS[STEPS.length - 1], provider: "ollama-local" } as TraceStep] });
    expect(within(screen.getByTestId("turn-inspector")).queryByText(/stayed on this machine|left this machine/)).toBeNull();
  });

  it("names no place for a turn that has recorded no model call", async () => {
    const { local: _pin, ...unpinned } = TURN;
    await open({ ...unpinned, steps: [] });
    expect(within(screen.getByTestId("turn-inspector")).queryByText(/stayed on this machine|left this machine/)).toBeNull();
  });

  it("names the turn, offers the six tabs, and shows its own ledger", async () => {
    await open();
    const panel = screen.getByTestId("turn-inspector");
    expect(panel.getAttribute("role")).toBe("dialog");
    expect(within(panel).getByText("turn trace")).toBeTruthy();
    // The Timeline tab has settled too, and its prompt step says the same words.
    expect(within(panel).getByRole("heading", { name: "look into bikes" })).toBeTruthy();
    expect(within(panel).getByText("stub-large · stayed on this machine")).toBeTruthy();
    for (const tab of ["Timeline", "Tools", "Memory", "Subagents", "Web", "Raw JSON"]) {
      expect(within(panel).getByRole("tab", { name: tab })).toBeTruthy();
    }
    // The prototype's footer: this turn's own cost, tokens and cache share.
    expect(screen.getByTestId("inspector-cost").textContent).toBe("$0.0041");
    expect(screen.getByTestId("inspector-tokens").textContent).toBe("150");
    expect(screen.getByTestId("inspector-cache").textContent).toBe("20%");
  });

  it("the tools tab lists real calls with their honest status", async () => {
    await open();
    await pick("Tools");
    const panel = screen.getByRole("tabpanel");
    const text = panel.textContent || "";
    expect(text).toContain("memory_search");
    expect(text).toContain('query: "bikes"');
    expect(text).toContain("done · 0.4s");
    // The held call reads held — the step's own status, not an inference.
    expect(text).toContain("web_search");
    expect(text).toContain("held · waiting approval");
  });

  it("the tools tab says why a failed call failed", async () => {
    const failed: Turn = { ...TURN, steps: [
      ...STEPS,
      { seq: 5, kind: "tool_call", ts: 3_000, span_id: "c3", parent_id: null,
        tool: "web_search", input: null,
        says: "Search: the search engine refused (HTTP 403); nothing was found, so say so "
            + "rather than guess.",
        outcome: "failed", allowed: 1, status: "error", latency_ms: 210, step: 3, reason: "search_refused" },
    ] };
    await open(failed);
    await pick("Tools");
    const panel = screen.getByRole("tabpanel");
    const text = panel.textContent || "";
    expect(text).toContain("failed · search refused");
    expect(text).toContain("the search engine refused");
  });

  it("a decided held call reads held · allowed once, not waiting", async () => {
    const decided: Turn = { ...TURN, steps: STEPS.map((s) =>
      s.kind === "tool_call" && s.status === "needs_approval"
        ? { ...s, approval_id: 1, decision: "approved" as const, decided_at: Date.now(),
            decided_by: "you", decided_via: "single" as const, scope: "once" as const }
        : s) };
    await open(decided);
    await pick("Tools");
    const panel = screen.getByRole("tabpanel");
    const text = panel.textContent || "";
    expect(text).toContain("held · allowed once");
    expect(text).not.toContain("waiting approval");
  });

  it("the raw JSON tab keeps the credential the timeline translates", async () => {
    const decided: Turn = { ...TURN, steps: STEPS.map((s) =>
      s.kind === "tool_call" && s.status === "needs_approval"
        ? { ...s, approval_id: 1, decision: "approved" as const, decided_at: 1_760_000_001_200,
            decided_by: "session:3f9a1c2e@127.0.0.1", decided_via: "single" as const,
            scope: "once" as const }
        : s) };
    await open(decided);
    await pick("Raw JSON");
    const raw = screen.getByTestId("inspector-raw");
    expect(raw.textContent).toContain("session:3f9a1c2e@127.0.0.1");
  });

  it("the memory tab lists each line handed to the turn with path:line and bm25", async () => {
    const remembered: Turn = { ...TURN, steps: [STEPS[0], {
      seq: 1, kind: "memory", ts: 1_050, bytes: 120, count: 2, items: [
        { path: "MEMORY.md", line_no: 0, claim: "", bytes: 80, reason: "head" },
        { path: "memory/2026-09-24.md", line_no: 3, claim: "The bike is called Nimbus",
          bytes: 40, score: -2.5, reason: "hit", terms: ["bike", "Nimbus"] },
      ] }, ...STEPS.slice(1)] };
    await open(remembered);
    await pick("Memory");
    const list = screen.getByTestId("inspector-memory");
    expect(within(list).getByText("The bike is called Nimbus")).toBeTruthy();
    expect(within(list).getByText("memory/2026-09-24.md:3")).toBeTruthy();
    expect(within(list).getByText("bm25 -2.50")).toBeTruthy();
    // The head was not ranked against anything, so it carries no score.
    expect(within(list).getByText("the head of MEMORY.md")).toBeTruthy();
    expect(within(list).getAllByText(/^bm25 /)).toHaveLength(1);
    // A hit names the query terms it matched; the head matched nothing.
    expect(within(list).getAllByTestId("inspector-memory-terms")).toHaveLength(1);
    expect(within(list).getByText("matched bike, Nimbus")).toBeTruthy();
  });

  it("the memory tab is honest when the turn was handed none", async () => {
    await open();
    await pick("Memory");
    expect(screen.getByText("this turn was handed no memory")).toBeTruthy();
  });

  it("the web tab is honest when the turn called no web tool", async () => {
    const noWeb: Turn = { ...TURN, steps: STEPS.filter((s) => s.kind !== "tool_call"
      || (s.kind === "tool_call" && !/web/i.test(s.tool))) };
    await open(noWeb);
    await pick("Web");
    expect(screen.getByText("this turn searched no web, read no page and used no browser")).toBeTruthy();
  });

  it("the web tab shows the web calls a turn did make", async () => {
    await open();
    await pick("Web");
    expect(screen.getByText("web_search")).toBeTruthy();
    expect(screen.queryByText("memory_search")).toBeNull();
  });

  it("raw JSON shows the actual trace payload, not a fixture shape", async () => {
    await open();
    await pick("Raw JSON");
    const raw = screen.getByTestId("inspector-raw");
    const payload = JSON.parse(raw.textContent || "{}");
    expect(payload.trace_id).toBe("t1");
    expect(payload.steps).toHaveLength(5);
    expect(payload.steps[2].tool).toBe("memory_search");
  });

  it("Esc and ✕ Close dismiss", async () => {
    const onClose = await open();
    screen.getByTestId("turn-inspector");
    await settle(() => { fireEvent.keyDown(document, { key: "Escape" }); });
    expect(onClose).toHaveBeenCalledTimes(1);
    await settle(() => { fireEvent.click(screen.getByRole("button", { name: "close turn trace" })); });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("a turn with no trace says so instead of inventing one", async () => {
    const message: Message = { id: 9, seq: 9, role: "assistant", content: "hi",
                               created_ms: 1_000 };
    await settle(() => { render(<TurnInspector message={message} question="hi" onClose={() => {}} />); });
    expect(screen.getByText("no trace yet — this turn hasn't been routed"))
      .toBeTruthy();
  });
});

/* ONE DECISION, ONCE. The Timeline tab draws the decision on the paused step's own decided
 * row; the card's record for the same tap ("allowed once · 01:53 AM") under the timeline said
 * it a second time, with a different clock beside it. The tab now adds only a tap that did not
 * land — the one thing a step cannot carry. The records are the card's own, made by tapping
 * a card for the same trace, so the store holds exactly what a live tab would. */
describe("the inspector's Timeline tab and the card's records", () => {
  const DECIDED_AT = 1_760_000_001_200;

  async function tapCard(traceId: string, id: number, decided: Record<string, unknown>) {
    serve((path, init) => {
      if (path.endsWith("/decide") && init?.method === "POST") return decided;
      return DEFAULTS(path, init);
    });
    const card = render(<ApprovalCard row={{
      id, trace_id: traceId, span_id: "c2", ns: "work", tool: "web_search",
      rule: "web-search-asks", requested_at: 1_000, input_digest: "bike prices",
      preview: { kind: "tool_call", tool: "web_search",
                 action: 'search html.duckduckgo.com for "bike prices"' },
      risk: "leaves-box", actionable: true, decided_at: null, decision: null,
      content_sha256: "e".repeat(64),
    } as never} />);
    await settle(() => { fireEvent.click(screen.getByRole("button", { name: /^Allow once/ })); });
    await flush();
    return card;
  }

  function decidedTurn(traceId: string): Turn {
    return { ...TURN, traceId, steps: STEPS.map((s) =>
      s.kind === "tool_call" && s.status === "needs_approval"
        ? { ...s, approval_id: 1, decision: "approved" as const, decided_at: DECIDED_AT,
            decided_by: "session:3f9a1c2e@127.0.0.1", decided_via: "single" as const,
            scope: "once" as const }
        : s) };
  }

  it("draws one decision once, on the paused step's row, at the card's own clock",
    async () => {
    const card = await tapCard("t-once", 61, { id: 61, decision: "approved", resumed: true,
                                         status: "ok", trace_id: "t-once" });
    expect(screen.getByTestId("approval-record")).toBeTruthy();
    card.unmount();

    await settle(() => { render(<TurnInspector turn={decidedTurn("t-once")}
      question="look into bikes" onClose={() => {}} />); });
    screen.getByTestId("timeline-steps");
    const panel = screen.getByRole("tabpanel");
    const said = panel.textContent || "";
    expect(said.split("allowed once").length - 1).toBe(1);
    expect(screen.queryByTestId("approval-record")).toBeNull();
    expect(screen.getByTestId("tool-decided").textContent).toContain(` · ${clock(DECIDED_AT)}`);
  });

  it("the control: a tap that did not land still says why, under the timeline", async () => {
    const said = "Your decision is recorded and the run is still paused: the process that "
      + "runs turns could not be reached, so there was nothing to continue it with.";
    const card = await tapCard("t-dead", 62, {
      id: 62, decision: "approved", ok: false, status: "failed", resumed: false,
      trace_id: "t-dead", error: "CellUnavailable: the room is not answering",
      output: said, span_id: "c2", decided_at: DECIDED_AT, decided_via: "single",
      scope: "once" });
    expect(screen.getByTestId("approval-dead")).toBeTruthy();
    card.unmount();

    await settle(() => { render(<TurnInspector turn={decidedTurn("t-dead")}
      question="look into bikes" onClose={() => {}} />); });
    screen.getByTestId("timeline-steps");
    expect(screen.getByTestId("approval-dead").textContent).toContain(said);
  });
});

describe("the subagent tree", () => {
  const NODE = (over: Partial<SubagentNode>): SubagentNode => ({
    trace_id: "x", parent_trace_id: null, parent_span_id: null, title: null,
    effort: null, status: "done", model: null, why: null, started: null, ended: null,
    tokens_in: 0, tokens_out: 0, cost: 0, depth: 1, pending_card: null,
    escalated_from: null, ...over,
  });

  const TREE: SubagentTreeWire = {
    root: NODE({ trace_id: "t1", title: "main agent" }),
    subagents: [
      NODE({ trace_id: "t2", parent_trace_id: "t1", title: "brief-writer",
             model: "stub-small", effort: "light",
             started: 1_000, ended: 1_800, tokens_in: 40, tokens_out: 20,
             cost: 0.0002 }),
      // The orphan's parent never appears in the payload: the tree roots it at the
      // turn rather than dropping it.
      NODE({ trace_id: "t3", parent_trace_id: "missing", title: "orphan",
             status: "failed", started: 1_000, ended: 1_100 }),
    ],
    depth_max: 6,
  };

  async function tree(traceId: string, payload: unknown) {
    serve((path) => {
      if (path === `/runs/${traceId}/subagents`) return payload;
      if (path === "/runs/t2/trace") return {
        contract: "trace/2", trace_id: "t2", status: "done",
        started_ts: 1_000, ended_ts: 1_800, model: "stub-small", steps: [
          { seq: 0, kind: "prompt", ts: 1_000, text: "write it brief" },
        ],
      };
      throw new Error(`unexpected call: ${path}`);
    });
    await settle(() => { render(
      <MemoryRouter>
        <SubagentTree traceId={traceId} />
      </MemoryRouter>); });
    await flush();
  }

  /** How many connector rails a node sits under: the n8n-style indent, counted off the
   *  DOM rather than a style the component never sets. */
  function indentOf(button: HTMLElement): number {
    let depth = 0;
    let el: HTMLElement | null = button.parentElement;
    while (el && !el.hasAttribute("data-testid")) {
      if (el.classList.contains("border-l")) depth++;
      el = el.parentElement;
    }
    return depth;
  }

  it("nests children under their parents and roots the orphans at the turn", async () => {
    await tree("t1", TREE);
    const [root, child, orphan] = screen.getAllByTestId("subagent-node");
    expect(root.getAttribute("aria-label")).toMatch(/^agent · main, done/);
    expect(child.getAttribute("aria-label")).toMatch(/^brief-writer, done, 0\.8s/);
    expect(indentOf(root)).toBe(0);
    expect(indentOf(child)).toBe(1);
    // The orphan is present as the root's child, not vanished and not top-level.
    expect(orphan.getAttribute("aria-label")).toMatch(/^orphan, failed, 0\.1s/);
    expect(indentOf(orphan)).toBe(1);
  });

  it("picking a node opens its real I/O, the same detail the watch view shows", async () => {
    await tree("t1", TREE);
    const [, child] = screen.getAllByTestId("subagent-node");
    await settle(() => { fireEvent.click(child); });
    await flush();
    const detail = screen.getByTestId("watch-detail");
    expect(detail.getAttribute("aria-label")).toBe("what brief-writer is doing");
    expect(detail.textContent).toContain("stub-small");
    expect(detail.textContent).toContain("light");
    expect(detail.textContent).toContain("write it brief");
  });

  it("a chain deeper than the cap stops drawing, it does not run away", async () => {
    const chain: SubagentNode[] = [];
    for (let i = 0; i < 8; i++) {
      chain.push(NODE({ trace_id: `c${i}`,
        parent_trace_id: i === 0 ? "t1" : `c${i - 1}`, title: `level ${i}` }));
    }
    await tree("t1", { root: TREE.root, subagents: chain, depth_max: 6 });
    const nodes = screen.getAllByTestId("subagent-node");
    // Root plus six drawn levels; the seventh and eighth stay out of the tree.
    expect(nodes).toHaveLength(7);
    expect(nodes[6].getAttribute("aria-label")).toMatch(/^level 5,/);
    // The cut is drawn: one marker, counting exactly what was left out.
    expect(screen.getByText("+2 deeper")).toBeTruthy();
  });

  it("the cut is the payload's depth_max, and the marker counts what that cut left out", async () => {
    const chain: SubagentNode[] = [];
    for (let i = 0; i < 5; i++) {
      chain.push(NODE({ trace_id: `c${i}`,
        parent_trace_id: i === 0 ? "t1" : `c${i - 1}`, title: `level ${i}` }));
    }
    await tree("t1", { root: TREE.root, subagents: chain, depth_max: 2 });
    const nodes = screen.getAllByTestId("subagent-node");
    expect(nodes).toHaveLength(3);
    expect(screen.getByText("+3 deeper")).toBeTruthy();
  });

  it("a Heavy group is one node over its helpers, with its spend against the cap and each helper's angle", async () => {
    const helper = (id: string) => NODE({ trace_id: id, parent_trace_id: "t1", parent_span_id: "call-h", title: `Heavy · ${id}`,
      model: "qwen", started: 1_000, ended: 2_000 });
    await tree("t1", { root: TREE.root, subagents: [helper("h1"), helper("h2"), helper("h3"), NODE({ trace_id: "t5", parent_trace_id: "t1",
      title: "a plain task" })], groups: [{ id: "call-h", helpers: { h1: "direct", h2: "sceptic", h3: "checker" }, units: 41_000, cap: 240_000 }],
      depth_max: 6 });
    const group = screen.getByTestId("heavy-group");
    expect(group.textContent).toContain("Heavy · 3 helpers · 41k of 240k units · 3 passes on qwen");
    const inside = within(group).getAllByTestId("subagent-node").map((n) => n.getAttribute("aria-label"));
    expect(inside).toEqual([expect.stringMatching(/^direct · qwen, done/), expect.stringMatching(/^sceptic · qwen, done/),
                            expect.stringMatching(/^checker · qwen, done/)]);
    // A plain task of the same turn is no member of the group.
    expect(within(group).queryByText(/a plain task/)).toBeNull();
    expect(screen.getAllByTestId("subagent-node")).toHaveLength(5);
  });

  it("a turn that started no task says so honestly", async () => {
    await tree("t9", { root: NODE({ trace_id: "t9" }), subagents: [], depth_max: 6 });
    expect(screen.getByText("No background tasks")).toBeTruthy();
    expect(screen.getByText(/This turn worked alone/)).toBeTruthy();
  });

  it("a failed fetch reads as a failure, not an empty run", async () => {
    serve(() => { throw new Error("the store is down"); });
    await settle(() => { render(<SubagentTree traceId="t8" />); });
    await flush();
    const failed = screen.getByTestId("failed-to-load");
    expect(failed.textContent).toContain("that did not load");
    expect(failed.textContent).toContain("the store is down");
  });
});

describe("the thread's inspector wiring", () => {
  it("a turn's trace opens the inspector with the turn's question", async () => {
    await settle(() => { render(
      <MemoryRouter>
        <Thread messages={[]} turns={[TURN]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>); });
    await settle(() => { fireEvent.click(screen.getByTestId("timeline-toggle")); });
    await settle(() => { fireEvent.click(screen.getByTestId("trace-inspect")); });
    const panel = screen.getByTestId("turn-inspector");
    // The inspector names the turn; the thread's own user bubble says the same words,
    // so the assertion scopes to the panel's heading.
    expect(within(panel).getByRole("heading", { name: "look into bikes" })).toBeTruthy();
    // The thread itself stays put: its one receipt button.
    expect(screen.getAllByTestId("timeline-toggle")).toHaveLength(1);
    await settle(() => { fireEvent.keyDown(document, { key: "Escape" }); });
    expect(screen.queryByTestId("turn-inspector")).toBeNull();
  });
});

describe("header", () => {
  class Watcher { observe() {} disconnect() {} unobserve() {} }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    localStorage.clear();
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => {
      if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
      if (path.startsWith("/sessions?")) return Promise.resolve([]);
      if (path.startsWith("/sessions/")) {
        return Promise.resolve({ id: "s1", title: "Morning triage", messages: [], tree: [], head_id: null,
          cost: { tokens_in: 3200, tokens_out: 580 }, updated_ms: Date.now() });
      }
      return Promise.resolve({});
    });
  });

  function drawn(path = "/chat/s1") {
    return render(
      <TurnProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
        </MemoryRouter>
      </TurnProvider>);
  }

  describe("a part of the product that does not answer", () => {
    it("is said at the top of the conversation, where the message would be sent from", async () => {
      const reads = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string) => (path === "/health"
        ? Promise.resolve({ status: "degraded", ready: true, reachable: { sentinel: true, vault: true, agent: false, runner: false } }) : reads(path)));
      drawn();
      // Said once a second read agrees (`services.CONFIRM_MS`): one missed probe is not an outage.
      const banner = await screen.findByTestId("service-banner", undefined, { timeout: 5000 });
      expect(banner.textContent).toContain("The assistant is not answering");
      expect(banner.textContent).toContain("Messages and tasks wait until it is back.");
    });
  });

  describe("the conversation head", () => {
    it("keeps an existing conversation's name while its own read is on its way, and never calls it New chat", async () => {
      const reads = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string) => (path.startsWith("/sessions/s2") ? new Promise(() => {}) : reads(path)));
      const first = drawn("/chat/s2");
      expect(screen.getByRole("heading", { level: 1 }).textContent).not.toContain("New chat");
      first.unmount();
      rememberTitles([{ id: "s2", title: "Weekly accounts" }]);
      drawn("/chat/s2");
      expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Weekly accounts");
    });

    it("names the conversation and says when it was last spoken in, with no answerer or token count", async () => {
      drawn();
      const title = await screen.findByRole("heading", { level: 1, name: "Morning triage" });
      const head = title.closest("header")!;
      expect(head.querySelector("p")?.textContent).toMatch(/^(Add to a space · )?Today, /);
      expect(head.textContent).not.toContain("answered by");
      expect(head.textContent).not.toContain("tok");
    });

    it("draws neither a Trace nor a Watch link, however much is said in the conversation: the trace is Advanced's card and ⌘K's row", async () => {
      mocks.api.mockImplementation((path: string) => {
        if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
        if (path.startsWith("/sessions?")) return Promise.resolve([]);
        if (path.startsWith("/sessions/")) {
          return Promise.resolve({ id: "s1", title: "Morning triage", tree: [], head_id: 2, cost: {}, updated_ms: Date.now(),
            messages: [{ id: 1, seq: 1, role: "user", content: "Morning", created_ms: 1 },
                       { id: 2, seq: 2, role: "assistant", content: "Hello", created_ms: 2, status: "ok" }] });
        }
        return Promise.resolve({});
      });
      drawn();
      const head = (await screen.findByRole("heading", { level: 1 })).closest("header")!;
      await screen.findByText("Hello");
      expect(within(head).queryByRole("link", { name: "Trace" })).toBeNull();
      expect(within(head).queryByRole("link", { name: /watch/i })).toBeNull();
      expect(screen.queryByText("OpenAssist")).toBeNull();
    });

    it("carries no controls of the conversation's own but the way back: no mode, no model pick, no Chat|Files tabs, no Incognito and no browser button", async () => {
      drawn();
      const head = (await screen.findByRole("heading", { level: 1 })).closest("header")!;
      expect(within(head).queryAllByRole("combobox")).toHaveLength(0);
      expect(within(head).queryByRole("group", { name: "Mode" })).toBeNull();
      expect(within(head).queryByRole("tab")).toBeNull();
      expect(screen.queryByRole("button", { name: /incognito|browser/i })).toBeNull();
    });

    it("carries no Recent or New chat: the Chats pane holds them, and the head only goes back to it", async () => {
      drawn();
      const head = (await screen.findByRole("heading", { level: 1 })).closest("header")!;
      expect(within(head).queryByRole("button", { name: /recent|new chat/i })).toBeNull();
      expect(within(head).getByRole("link", { name: "All chats" }).getAttribute("href")).toBe("/chat");
    });

    it("draws the list as the page where nothing is open (the phone's `/chat`), with New chat and a search", async () => {
      drawn("/chat");
      const list = await screen.findByRole("heading", { level: 2, name: "Chats" });
      expect(list).toBeTruthy();
      expect(screen.getByRole("button", { name: "New chat" })).toBeTruthy();
      expect((screen.getByRole("searchbox", { name: "Search chats" }) as HTMLInputElement).placeholder).toBe("Search all chats");
    });

    it("draws no list in the page once a conversation is open: the pane beside it is the shell's", async () => {
      drawn();
      await screen.findByRole("heading", { level: 1, name: "Morning triage" });
      expect(screen.queryByRole("heading", { level: 2, name: "Chats" })).toBeNull();
    });

    it("changes the conversation's mode from the composer", async () => {
      drawn();
      const seg = await screen.findByRole("group", { name: "Mode" });
      expect(within(seg).getByRole("button", { name: "Accept edits" }).getAttribute("aria-pressed")).toBe("true");
      fireEvent.click(within(seg).getByRole("button", { name: "Plan" }));
      expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", expect.objectContaining({ method: "PATCH", body: { mode: "plan" } }));
      expect(within(seg).getByRole("button", { name: "Plan" }).getAttribute("aria-pressed")).toBe("true");
    });

    it("holds the mode under the text, level with the model pick and Send, and words a reply as the prototype does", async () => {
      drawn();
      const seg = await screen.findByRole("group", { name: "Mode" });
      const box = screen.getByRole("textbox", { name: "message" });
      expect(box.parentElement!.contains(seg)).toBe(true);
      expect(box.getAttribute("placeholder")).toBe("Ask Assistant, or tell it to do something");
    });

    it("words the box as a reply once something has been said in the conversation", async () => {
      mocks.api.mockImplementation((path: string) => {
        if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
        if (path.startsWith("/sessions?")) return Promise.resolve([]);
        if (path.startsWith("/sessions/")) {
          return Promise.resolve({ id: "s1", title: "Morning triage", tree: [], head_id: 2, cost: {},
            messages: [{ id: 1, seq: 1, role: "user", content: "Morning", created_ms: 1 },
                       { id: 2, seq: 2, role: "assistant", content: "Hello", created_ms: 2, status: "ok" }] });
        }
        return Promise.resolve({});
      });
      drawn();
      await screen.findByText("Hello");
      expect(screen.getByRole("textbox", { name: "message" }).getAttribute("placeholder"))
        .toBe("Reply, or ask a follow-up");
    });

    it("puts the model pick in the composer, beside Send", async () => {
      drawn();
      const pick = await screen.findByRole("combobox", { name: "model" });
      const box = screen.getByRole("textbox", { name: "message" }).parentElement!;
      expect(box.contains(pick)).toBe(true);
      expect(box.contains(screen.getByRole("button", { name: "send" }))).toBe(true);
    });
  });

  describe("focus between the list and a conversation", () => {
    beforeEach(() => {
      mocks.api.mockImplementation((path: string) => {
        if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
        if (path.startsWith("/sessions?")) {
          return Promise.resolve([{ id: "s1", title: "Morning triage", messages: 1, updated_ms: Date.now() }]);
        }
        if (path.startsWith("/sessions/")) {
          return Promise.resolve({ id: "s1", title: "Morning triage", messages: [], tree: [], head_id: null, cost: {},
            updated_ms: Date.now() });
        }
        return Promise.resolve({});
      });
    });

    it("opening a conversation from the list moves focus to its title, once its thread has loaded", async () => {
      drawn("/chat");
      fireEvent.click(await screen.findByRole("link", { name: /Morning triage/ }));
      const title = await screen.findByRole("heading", { level: 1, name: "Morning triage" });
      await waitFor(() => expect(document.activeElement).toBe(title));
      expect(title.getAttribute("tabindex")).toBe("-1");
    });

    it("going back to the list moves focus to the list's title", async () => {
      drawn("/chat/s1");
      const back = await screen.findByRole("link", { name: "All chats" });
      expect(document.activeElement).toBe(document.body);
      fireEvent.click(back);
      const list = await screen.findByRole("heading", { level: 2, name: "Chats" });
      await waitFor(() => expect(document.activeElement).toBe(list));
    });

    it("a page that opens on a conversation takes no focus from the page", async () => {
      drawn("/chat/s1");
      await screen.findByRole("heading", { level: 1, name: "Morning triage" });
      expect(document.activeElement).toBe(document.body);
    });
  });

  describe("the model pill", () => {
    it("keeps its width bounded on a phone, so it cannot crowd the send control", () => {
      const { container } = render(
        <MemoryRouter><ModelPick model="openassist-auto" onModel={() => {}} chain={{ chain: [] }} compact /></MemoryRouter>);
      const tokens = (container.querySelector("[role='combobox']")!.getAttribute("class") ?? "").split(/\s+/);
      expect(tokens).toContain("max-nav:max-w-[9rem]");
      expect(tokens).toContain("rounded-pill");
    });
  });
});

describe("opens new", () => {
  function Probe() {
    const { sessionId } = useParams<{ sessionId: string }>();
    const opening = useOpensNewChat(sessionId === "new" ? "new" : sessionId);
    const at = useLocation();
    return <output data-testid="at" data-opening={String(opening)}>{at.pathname}{at.search}</output>;
  }
  const drawn = (entry: string | { pathname: string; state?: unknown; search?: string } = "/chat") => render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes><Route path="/chat/:sessionId?" element={<Probe />} /></Routes>
    </MemoryRouter>);
  const at = () => screen.getByTestId("at").textContent;
  const wide = (yes: boolean) => vi.stubGlobal("matchMedia", (query: string) => ({
    matches: yes && query.includes("min-width: 64rem"), media: query, addEventListener: () => {}, removeEventListener: () => {} }));

  beforeEach(() => { mocks.api.mockReset(); mocks.api.mockResolvedValue([]); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  describe("opening Chat", () => {
    it("is a fresh chat at a desk, keeping the address's query, and opens no old conversation", async () => {
      wide(true);
      drawn("/chat?space=railway");
      await waitFor(() => expect(at()).toBe("/chat/new?space=railway"));
      expect(mocks.api, "no list is read to pick an old chat").not.toHaveBeenCalled();
    });

    it("leaves a phone's list, an open conversation and words carried to /chat where they are", async () => {
      for (const [width, entry] of [[false, "/chat"], [true, "/chat/z"], [true, { pathname: "/chat", state: { send: "what is on today" } }],
                                    [true, { pathname: "/chat", state: { draft: "try it" } }], [true, "/chat?ask=hello"]] as const) {
        wide(width);
        const view = drawn(entry);
        await act(async () => { await Promise.resolve(); });
        expect(at()).toBe(typeof entry === "string" ? entry : "/chat");
        expect(screen.getByTestId("at").getAttribute("data-opening")).toBe("false");
        view.unmount();
      }
    });
  });
});

describe("pane routes", () => {
  const ROW = { id: "s1", title: "Morning triage", messages: 2, updated_ms: Date.UTC(2026, 10, 7, 9, 0), snippet: "Three mails need a reply." };
  const DETAIL = { id: "s1", title: "Morning triage", messages: [
    { id: 1, seq: 1, role: "user", content: "hello", created_ms: 1_000 }, { id: 2, seq: 2, role: "assistant", content: "hi", status: "ok", created_ms: 2_000 }] };

  function Where() {
    return <output data-testid="where">{useLocation().pathname}</output>;
  }
  async function visit(path: string) {
    render(<MemoryRouter initialEntries={[path]}><App /><Where /></MemoryRouter>);
    await waitFor(() => expect(document.querySelector("main")).not.toBeNull());
  }
  const panes = () => screen.queryAllByRole("complementary", { name: "Chats" });

  beforeEach(() => {
    localStorage.clear();
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/sessions?")) return Promise.resolve([ROW]);
      if (path === "/sessions/s1") return Promise.resolve(DETAIL);
      if (path === "/chat-folders" || path === "/spaces" || path.startsWith("/approvals")) return Promise.resolve([]);
      if (path === "/models") return Promise.resolve({ data: [] });
      if (path === "/settings") return Promise.resolve({ settings: [] });
      return Promise.resolve({});
    });
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  describe("the Chats pane by address", () => {
    it("is drawn beside a conversation", async () => {
      await visit("/chat/s1");
      expect(panes()).toHaveLength(1);
      expect(within(panes()[0]!).getByRole("link", { name: /Morning triage/ })).toBeTruthy();
      expect(screen.getByRole("main")).toBeTruthy();
    });

    for (const path of ["/chat/run/t1", "/chat/s1/trace", "/chat/s1/watch", "/chat/s1/watch/k1"]) {
      it(`is not drawn at ${path}`, async () => {
        await visit(path);
        expect(panes()).toHaveLength(0);
        expect(screen.queryByRole("button", { name: "New chat" })).toBeNull();
        expect(screen.queryByRole("searchbox", { name: "Search chats" })).toBeNull();
        expect(screen.getByRole("main")).toBeTruthy();
      });
    }

    it("has no hide button on a conversation, and a resize edge on the Chats pane", async () => {
      await visit("/chat/s1");
      expect(screen.queryByRole("button", { name: /^(hide|show) Chats$/ })).toBeNull();
      expect(screen.getByRole("separator", { name: "Resize Chats" })).toBeTruthy();
    });

    it("opens a fresh chat from /chat at a desk, and the phone's /chat is the list in a landmark named Chats", async () => {
      vi.stubGlobal("matchMedia", (query: string) => ({
        matches: query.includes("min-width: 64rem"), media: query, addEventListener: () => {}, removeEventListener: () => {} }));
      await visit("/chat");
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/new"));
      cleanup();
      vi.stubGlobal("matchMedia", (query: string) => ({ matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {} }));
      await visit("/chat");
      await waitFor(() => expect(screen.getAllByRole("complementary", { name: "Chats" }).length).toBeGreaterThan(0));
      expect(screen.getByTestId("where").textContent).toBe("/chat");
      const page = screen.getAllByRole("complementary", { name: "Chats" }).find((aside) => aside.closest("main"))!;
      expect(within(page).getByRole("heading", { level: 2, name: "Chats" })).toBeTruthy();
    });
  });
});

describe("reading stays", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.startsWith("/approvals?") ? { items: [], total: 0 } : []));
  });

  const ASKED: Message = { id: 1, seq: 1, role: "user", content: "a long answer, please", created_ms: 1_000 };
  const running = (output: string): Turn => ({ key: 1, session: "s1", prompt: "go on", output, trace: [], state: "running", approvals: [],
    spent: 0, startedMs: 2_000, thinking: [], steps: [] } as Turn);

  describe("scrolling while a run streams", () => {
    it("lets go on the wheel at once, stays put as tokens land, and follows again after Jump to latest", () => {
      let height = 1000;
      const changes: boolean[] = [];
      const ui = (output: string, pinned: boolean) => (
        <MemoryRouter><Thread messages={[ASKED]} turns={[running(output)]} busy onRetry={() => {}} onSend={() => {}}
          pinned={pinned} onPinnedChange={(next) => changes.push(next)} /></MemoryRouter>);
      const view = render(ui("one", true));
      const box = screen.getByRole("log");
      Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
      Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
      view.rerender(ui("one two", true));
      expect(box.scrollTop).toBe(1000);

      // A small wheel up: the host is told before any scroll event, and a token landing before the host re-renders does not pull the reader back.
      fireEvent.wheel(box, { deltaY: -15 });
      expect(changes).toEqual([false]);
      box.scrollTop = 485;      // 15 px above the end (jsdom does not clamp the follow's write to scrollHeight - clientHeight)
      fireEvent.scroll(box);
      height = 1400;
      view.rerender(ui("one two three", true));
      expect(box.scrollTop).toBe(485);
      view.rerender(ui("one two three four", false));
      expect(box.scrollTop).toBe(485);
      expect(changes, "the first 48 px of a scroll up no longer re-pin").toEqual([false]);

      // Jump to latest pins again, and the stream is followed.
      view.rerender(ui("one two three four", true));
      expect(box.scrollTop).toBe(1400);
      height = 1800;
      view.rerender(ui("one two three four five", true));
      expect(box.scrollTop).toBe(1800);

      // The column shrinking under the pinned reader clamps them to the new end: that is not the reader leaving.
      height = 1600;
      box.scrollTop = 1100;
      fireEvent.scroll(box);
      expect(changes).toEqual([false]);
    });
  });

  describe("a new answer block", () => {
    it("keeps the words already on screen, and the run reading a message between tool calls keeps them too", () => {
      let turns = [running("")];
      const sink = turnSink((update) => { turns = update(turns); }, 1);
      const word = (block: string, text: string) => sink.addStream("answer", block, text);
      word("b1", "Let me look at the folder first.");
      word("b2", "Found three files.");
      expect(turns[0]).toMatchObject({ earlier: ["Let me look at the folder first."], output: "Found three files." });
      sink.steerTaken!({ trace_id: "t1", message_ids: [5], skipped_calls: [], answered: false, ts: 1 });
      expect(turns[0]!.said).toEqual([{ text: "", messageIds: [5], earlier: ["Let me look at the folder first.", "Found three files."], steps: 0 }]);
      expect(turns[0]).toMatchObject({ output: "", earlier: [] });
    });
  });
});

describe("still paused", () => {
  class Watcher { observe() {} disconnect() {} unobserve() {} }

  const AT = new Date(2026, 10, 7, 11, 6).getTime();
  const TRACE = "run-write-1";
  /** The sentence a run says when it pauses on a plugin tool: the wire name the model called it by is in it. */
  const SAID = "Paused: mcp__filesystem__write_file needs your approval before it can run. It is waiting in Approvals with the exact action — one tap runs it and this answer continues; deny and it will not run.";
  /** The card as the history and the Still paused list serve it: decided, denied, on the run that is still paused. */
  const DENIED = {
    id: 131, trace_id: TRACE, span_id: "call-131", ns: "work", tool: "mcp__filesystem__write_file", rule: "plugin-ask", reason: "an Ask tool holds for you",
    requested_at: AT - 20_000, input_digest: "call mcp__filesystem__write_file", risk: "irreversible", actionable: false, decided_at: AT, decision: "denied", decided_by: "token:owner",
    scope: null, decided_via: "single", kind: "plugin_tool", plugin: "filesystem", session_id: "s1", scopes: ["once", "run"], run_title: null, parent_trace_id: null,
    content_sha256: "a".repeat(64), preview_verified: true,
  };

  function session(over: Record<string, unknown> = {}) {
    return {
      id: "s1", title: "Write the file", tree: [], head_id: 2, cost: {}, updated_ms: AT,
      messages: [{ id: 1, seq: 1, role: "user", content: "Use the filesystem write_file tool to write the line chat a", created_ms: AT - 30_000 },
                 { id: 2, seq: 2, role: "assistant", content: SAID, created_ms: AT - 20_000, status: "needs_approval", trace_id: TRACE }],
      live: { state: "paused", why: "needs_approval", trace_id: TRACE },
      ...over,
    };
  }

  function serve(opts: { stuck?: boolean; pending?: boolean; answer?: () => unknown } = {}) {
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
      if (init?.method === "POST" && /\/approvals\/\d+\/decide$/.test(path)) return Promise.resolve(opts.answer ? opts.answer() : { id: 131, decision: "denied", resumed: false, status: "refused", trace_id: TRACE });
      if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
      if (path.startsWith("/sessions?")) return Promise.resolve([]);
      if (path.startsWith("/sessions/")) return Promise.resolve(session());
      if (path === "/approvals?state=paused") return Promise.resolve(opts.stuck ? [DENIED] : []);
      if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [DENIED], total: 1, limit: 100, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve(opts.pending ? [{ ...DENIED, id: 132, decided_at: null, decision: null, actionable: true }] : []);
      return Promise.resolve({});
    });
  }

  const open = () => render(
    <TurnProvider>
      <MemoryRouter initialEntries={["/chat/s1"]}>
        <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
      </MemoryRouter>
    </TurnProvider>);

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    localStorage.clear();
    mocks.api.mockReset();
    forgetHistory();
  });

  describe("a chat whose paused run was denied while the sentinel was down", () => {
    it("does not say it waits on the owner or tell them to approve: the thread and the foot say the Deny stands and the run is still paused", async () => {
      serve({ stuck: true });
      open();
      const foot = await screen.findByTestId("card-waits");
      await waitFor(() => expect(foot.textContent).toContain("You denied the card"));
      expect(document.body.textContent).not.toMatch(/approve an action/i);
      expect(foot.textContent).toBe("You denied the card, so it will not run. The run is still paused: deny again to close it, or send a message to close it.");
      await waitFor(() => expect(screen.queryByText(/one tap runs it/)).toBeNull());
      expect(document.body.textContent).not.toContain("mcp__");
      expect(document.body.textContent).not.toContain("A card is waiting for you");
    });

    it("draws the record under the answer with a real Deny again, which sends the same deny the Approvals page sends", async () => {
      serve({ stuck: true });
      open();
      const line = await screen.findByTestId("approval-dead");
      expect(line.textContent).toContain("You denied this, so it will not run. The run is still paused: the process that runs turns could not be reached.");
      expect(line.textContent).not.toMatch(/^denied/);
      fireEvent.click(within(line).getByRole("button", { name: "Deny again" }));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/approvals/131/decide", { method: "POST", body: { decision: "deny" } }));
    });

    it("goes back to what it said once the run has closed: nothing is still paused, so the foot is the ordinary one", async () => {
      serve({ stuck: false, pending: true });
      open();
      expect((await screen.findByTestId("card-waits")).textContent).toBe("A card is waiting for you. Sending a message closes it, and what it held will not run.");
    });
  });

  describe("the sentence a run says when it pauses", () => {
    it("says the tool as what it does, never the name the model calls it by", async () => {
      serve({ stuck: false });
      open();
      expect(await screen.findByText(/Paused: write file needs your approval before it can run/)).toBeTruthy();
      expect(document.body.textContent).not.toContain("mcp__");
    });
  });
});

describe("stored run truths", () => {
  describe("formatDuration", () => {
    it("never renders 1m 60s or 60.0s", () => {
      expect(formatDuration(119500)).toBe("2m 0s");
      expect(formatDuration(59994)).toBe("1m 0s");
      expect(formatDuration(59900)).toBe("59.9s");
    });
  });

  describe("useSeededDraft", () => {
    it("removes only ask from the query", () => {
      const seen: string[] = [];
      function Probe() {
        useSeededDraft(() => {});
        seen.push(useLocation().search);
        return null;
      }
      render(<MemoryRouter initialEntries={["/chat?trace=1&ask=foo"]}><Probe /></MemoryRouter>);
      expect(seen.at(-1)).toBe("?trace=1");
    });
  });

  describe("RunOpened", () => {
    it.each(["needs_approval", "needs_spec", "needs_key", "needs_you"])("%s is paused, not bad", async (status) => {
      mocks.api.mockImplementation((path: string) => path.startsWith("/runs/")
        ? Promise.resolve({ trace_id: "t1", status, tree: [] }) : Promise.resolve([]));
      const { container } = render(<MemoryRouter><RunOpened traceId="t1" /></MemoryRouter>);
      /* Amber, never red: the trace page says a held turn waits on the owner in the signal colour (the "What came back" plate it used to be drawn in is gone). */
      const line = await screen.findByText("This turn is waiting on you.");
      expect(line.className).toContain("text-signal");
      expect(container.innerHTML).not.toContain("text-stop");
      expect(container.innerHTML).not.toContain("border-l-stop");
    });
  });

  describe("jump to latest", () => {
    it("scrolls on re-pin with no growth", () => {
      vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
      mocks.api.mockImplementation(() => Promise.resolve([]));
      const m = [{ id: 1, seq: 1, role: "user", content: "a", created_ms: 1 }] as never;
      const ui = (pinned: boolean) => (
        <MemoryRouter><Thread messages={m} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned={pinned} onSend={() => {}} /></MemoryRouter>);
      // Height is fixed before the first render so lastHeight already equals it when the pin flips.
      const desc = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollHeight");
      Object.defineProperty(HTMLElement.prototype, "scrollHeight", { get: () => 1000, configurable: true });
      const { rerender } = render(ui(false));
      const box = screen.getByRole("log");
      box.scrollTop = 0;
      rerender(ui(true));
      try { expect(box.scrollTop).toBe(1000); }
      finally {
        if (desc) Object.defineProperty(HTMLElement.prototype, "scrollHeight", desc);
        else delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
      }
    });
  });
});

describe("task card inline", () => {
  const CARD = (id: number, session: string | null) => ({
    id, trace_id: null, task: `octopus_${id}`, tool: "task", rule: "TASK:create", kind: "task_create", session_id: session,
    input_digest: `Turn on the standing task 'octopus_${id}'? Its instructions, verbatim: Tell me one fun fact about octopuses.`,
    preview: { kind: "grant", action: `Turn on the standing task 'octopus_${id}'? Its instructions, verbatim: Tell me one fun fact about octopuses.` },
    requested_at: 1, actionable: true, decided_at: null, content_sha256: "c".repeat(64), scopes: ["once"],
  });

  beforeEach(() => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) =>
      Promise.resolve(path === "/approvals" ? [CARD(1, "chat-1"), CARD(2, "chat-2"), CARD(3, null)] : {}));
  });

  describe("a task card raised in this chat", () => {
    it("is drawn in the chat that made the task, and only there", async () => {
      render(<MemoryRouter><ApprovalSheet messages={[]} turns={[]} session="chat-1" /></MemoryRouter>);
      await waitFor(() => expect(screen.getByTestId("approval-sheet")).toBeTruthy());
      const cards = screen.getAllByTestId("approval-card");
      expect(cards).toHaveLength(1);
      expect(cards[0]!.textContent).toContain("octopus_1");
      expect(screen.getByRole("button", { name: /^Turn on/ })).toBeTruthy();
    });

    it("draws nothing for a chat that made no task", async () => {
      render(<MemoryRouter><ApprovalSheet messages={[]} turns={[]} session="chat-9" /></MemoryRouter>);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/approvals"));
      expect(screen.queryByTestId("approval-sheet")).toBeNull();
    });
  });
});

describe("sending does not scroll the window", () => {
  const classes = (el: Element | null) => (el?.getAttribute("class") ?? "").split(/\s+/);

  beforeEach(() => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/sessions?") || path === "/chat-folders" || path === "/spaces" || path.startsWith("/approvals")) return Promise.resolve([]);
      if (path === "/models") return Promise.resolve({ data: [] });
      if (path === "/settings") return Promise.resolve({ settings: [] });
      return Promise.resolve({});
    });
  });

  describe("the page cannot grow past the window", () => {
    it("is as high as the window, clips what runs past it, and is the box a hidden label is placed against", async () => {
      render(<MemoryRouter initialEntries={["/chat"]}><App /></MemoryRouter>);
      await waitFor(() => expect(document.querySelector("main")).not.toBeNull());
      const shell = document.querySelector("main")!.closest(".overflow-hidden");
      expect(shell, "the shell clips").not.toBeNull();
      expect(classes(shell)).toEqual(expect.arrayContaining(["relative", "h-full", "overflow-hidden"]));
    });

    it("holds a conversation row's hidden sentence in the row's own mark, not in the page", () => {
      const { container } = render(<LiveMark state="running" />);
      const hidden = container.querySelector(".sr-only")!;
      expect(hidden.textContent).toBe("working");
      expect(classes(hidden.parentElement), "the mark is its containing block").toContain("relative");
    });

    it("holds what a bubble says to a screen reader in the bubble, so a long thread does not push the page down", () => {
      const { container } = render(<><Asked>a question</Asked><Answered>an answer</Answered></>);
      const hidden = [...container.querySelectorAll(".sr-only")];
      expect(hidden.map((el) => el.textContent)).toEqual(["You said: ", "The assistant said: "]);
      for (const el of hidden) expect(classes(el.parentElement)).toContain("relative");
    });
  });
});

describe("long question", () => {
  describe("a question in the thread", () => {
    it("is drawn whole when it is short", () => {
      render(<AskedText text="What is the weather?" />);
      expect(screen.getByTestId("asked").textContent).toBe("What is the weather?");
      expect(screen.queryByTestId("asked-more")).toBeNull();
    });

    it("is folded when it is very long, and Show more draws all of it", () => {
      const long = "a line of a pasted log\n".repeat(5_000);
      render(<AskedText text={long} />);
      expect(screen.getByTestId("asked").textContent!.length).toBeLessThan(1_000);
      fireEvent.click(screen.getByTestId("asked-more"));
      expect(screen.getByTestId("asked").textContent).toBe(long);
      expect(screen.getByTestId("asked-more").textContent).toBe("Show less");
    });
  });
});

describe("offer live card", () => {
  const row = { ...served, id: 7, trace_id: "t-7", span_id: "s-7", session_id: "chat-7", requested_at: 0, expires_at: null,
    content_sha256: "a".repeat(64) } as unknown as Approval;

  describe("the card the console served for a Manual chat's held mkdir", () => {
    it("offers Allow workspace edits in this chat, and Don't ask again for mkdir under More", () => {
      render(<MemoryRouter><ApprovalCard row={row} /></MemoryRouter>);
      const verbs = within(screen.getByTestId("approval-verbs"));
      expect(verbs.getByRole("button", { name: /^Allow workspace edits in this chat/ })).toBeTruthy();
      fireEvent.click(screen.getByTestId("approval-more"));
      expect(verbs.getByRole("button", { name: /^Don't ask again for “mkdir”/ })).toBeTruthy();
      expect(verbs.queryByRole("button", { name: /^Allow for this task/ })).toBeNull();
    });

    it("names Manual as why it asks, and offers no Start a clean chat after a listing", () => {
      render(<MemoryRouter><ApprovalCard row={row} /></MemoryRouter>);
      expect(row.rule).toBe("manual-asks");
      expect(screen.queryByText(/read something from outside/)).toBeNull();
      expect(screen.queryByTestId("wall-start-clean")).toBeNull();
    });

    it("says what the call does in its title, and why it asks, the risk and the advice in the server's four lines", () => {
      render(<MemoryRouter><ApprovalCard row={row} /></MemoryRouter>);
      expect(screen.getByTestId("approval-title").textContent).toBe("Create folder notes in itsdangerous-HEAD? bash");
      expect(screen.getByTestId("approval-why").textContent).toBe("This chat is in Manual: edits and commands ask first.");
      expect(screen.getByTestId("approval-recommendation").textContent).toBe("Fine to allow.");
      expect(screen.getByTestId("approval-action").textContent).toContain("mkdir -p itsdangerous-HEAD/notes");
    });
  });
});
