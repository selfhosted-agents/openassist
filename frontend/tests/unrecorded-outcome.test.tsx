/* A CALL WITH NO OUTCOME, OR ONE THIS BUILD DOES NOT KNOW, IS NOT RECORDED ON EVERY SURFACE THAT DRAWS ONE: the Timeline's verdict reads the outcome before the row's status (an "error" must not
 * draw red for a call nobody can say failed), the watch detail words a call by the shared table (a parked step reads as the morning card it becomes), and a call that never started (`not_run`) or
 * was stepped over (`skipped`) reached nothing, so the receipt names no host of it and records no search or fetch.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { receiptOf } from "../src/surfaces/chat/receiptFacts";
import TimelineBody from "../src/surfaces/chat/TimelineBody";
import { WatchDetail } from "../src/surfaces/chat/WatchDetail";
import type { SubagentNode, TraceStep } from "../src/contract/wire";

const mocks = vi.hoisted(() => ({ api: vi.fn(), follow: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api, follow: mocks.follow }));

afterEach(cleanup);

const T0 = 1_000_000;
const ASKED: TraceStep = { seq: 0, kind: "prompt", ts: T0, text: "look it up" };
const tool = (span: string, name: string, over: Record<string, unknown> = {}): TraceStep => ({
  seq: 2, kind: "tool_call", ts: T0 + 200, span_id: span, parent_id: null, tool: name, input: {}, says: "said", outcome: "ran", allowed: 1, status: "ok", latency_ms: 20, step: 1,
  input_summary: "the summary", ...over } as TraceStep);
const MISSING = [undefined, null, "", "sideways"] as const;

describe("the Timeline's verdict reads the outcome before the status", () => {
  const verdict = (step: TraceStep) => {
    render(<TimelineBody steps={[ASKED, step]} traceId="t1" live />);
    const row = screen.getAllByText(/^(not recorded|error|allowed|failed|no gate decision)$/).at(-1)!;
    return row;
  };

  for (const outcome of MISSING) {
    it(`a tool step with outcome ${JSON.stringify(outcome)} and status error reads not recorded, neutral, never red`, () => {
      const row = verdict(tool("c1", "bash", { outcome, status: "error" }));
      expect(row.textContent).toBe("not recorded");
      expect(row.className).not.toContain("text-stop");
    });
  }

  it("the control: a recorded failure still reads by its status, in the stop hue", () => {
    const row = verdict(tool("c1", "bash", { outcome: "failed", status: "error" }));
    expect(row.textContent).toBe("error");
    expect(row.className).toContain("text-stop");
  });
});

describe("the watch detail words a call by the shared table", () => {
  const NODE = { trace_id: "w1", parent_trace_id: null, parent_span_id: null, title: "night", effort: null, status: "done", model: null, why: null, started: 1, ended: 2,
    tokens_in: 0, tokens_out: 0, cost: 0, depth: 1, pending_card: null, escalated_from: null } as SubagentNode;

  const calls = async (steps: TraceStep[]) => {
    mocks.api.mockImplementation(() => Promise.resolve({ contract: "trace/2", trace_id: "w1", status: "done", started_ts: 1, ended_ts: 2, model: "m", steps: [ASKED, ...steps] }));
    mocks.follow.mockImplementation(() => new Promise(() => undefined));
    render(<MemoryRouter><WatchDetail node={NODE} isRoot={false} name="night" /></MemoryRouter>);
    const list = await screen.findByTestId("watch-calls");
    return Array.from(list.querySelectorAll("li")).map((li) => li.lastElementChild?.textContent);
  };

  it("a call with no outcome is not recorded, not done, and a parked one is the morning card it becomes", async () => {
    const words = await calls([
      tool("a", "one", { outcome: undefined, status: "ok" }), tool("b", "two", { outcome: "sideways", status: "ok" }), tool("c", "three", { outcome: "parked", status: "parked", allowed: 0 }),
      tool("d", "four", { outcome: "ran" }), tool("e", "five", { outcome: "failed", status: "error" }), tool("f", "six", { outcome: "held", status: "needs_approval", allowed: 0 }),
      tool("g", "seven", { outcome: "refused", status: "denied", allowed: 0 }),
    ]);
    expect(words).toEqual(["not recorded", "not recorded", "parked · becomes a morning card", "allowed", "failed", "WAITING", "DENIED"]);
  });
});

describe("a call that never started reaches nothing", () => {
  const WEB = ["web_fetch", "web_search"];

  for (const outcome of ["not_run", "skipped"]) {
    it(`a ${outcome} web call and a ${outcome} connector call leave no host, no search, no fetch and no unrecorded reach`, () => {
      const rows = [tool("c1", "web_search", { outcome }), tool("c2", "web_fetch", { outcome, input_summary: "example.com/a" }), tool("c3", "mcp__gmail__search", { outcome, hosts: ["gmail.googleapis.com"] }),
        tool("c4", "mcp__notes__list", { outcome })];
      const facts = receiptOf(rows, null, null, false);
      expect(facts).toMatchObject({ left: [], pages: [], stayed: [], searched: false, fetched: false, unrecorded: 0 });
      expect(facts.calls).toBe(4);
    });

    it(`a background task's ${outcome} call is no more a reach than the turn's own`, () => {
      const spawn = tool("s1", "spawn", { reach: [tool("r1", "web_search", { outcome }), tool("r2", "mcp__notes__list", { outcome })] });
      expect(receiptOf([spawn], null, null, false)).toMatchObject({ left: [], searched: false, fetched: false, unrecorded: 0 });
    });
  }

  it("the control: a call that ran or failed still counts, in the turn and in a task's reach", () => {
    for (const outcome of ["ran", "failed"]) {
      const own = receiptOf([tool("c1", WEB[0]!, { outcome, input_summary: "example.com/a" }), tool("c2", "mcp__notes__list", { outcome })], null, null, false);
      expect(own).toMatchObject({ left: ["web"], fetched: true, pages: ["example.com"], unrecorded: 1 });
      const task = receiptOf([tool("s1", "spawn", { reach: [tool("r1", "web_search", { outcome })] })], null, null, false);
      expect(task).toMatchObject({ left: ["web"], searched: true });
    }
  });
});
