/* Where a tool call ran: the wire's per-tool `box` and `isolated` fields, worn as a chip on
 * every tool row. A box id shows its short form (the full id is in the title); the compose
 * lane (`isolated: false`) says "no box"; a call that makes no claim wears nothing — the
 * negative control, because a chip invented for it would be a claim the wire never made.
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import WhereChip from "../src/kernel/ui/WhereChip";
import TurnInspector from "../src/surfaces/chat/TurnInspector";
import Activity from "../src/surfaces/activity/Activity";

import type { TraceStep } from "../src/contract/wire";
import type { Turn } from "../src/kernel/lib/turntypes";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

const BOX = "a1b2c3d4e5f60718";

describe("the where-it-ran chip", () => {
  it("shows the short id and keeps the full id reachable", () => {
    render(<WhereChip box={BOX} />);
    const chip = screen.getByTestId("where-chip");
    expect(chip.textContent).toBe("box a1b2c3d4");
    expect(chip.getAttribute("title")).toContain(BOX);
    expect(chip.getAttribute("aria-label")).toContain(BOX);
  });

  it("names the compose lane when isolated is false", () => {
    render(<WhereChip isolated={false} />);
    expect(screen.getByTestId("where-chip").textContent).toBe("no box");
  });

  it("a box id wins over a stray isolated flag", () => {
    render(<WhereChip box={BOX} isolated={false} />);
    expect(screen.getByTestId("where-chip").textContent).toBe("box a1b2c3d4");
  });

  it("wears nothing when the wire makes no claim", () => {
    const { container } = render(<WhereChip />);
    expect(container.innerHTML).toBe("");
    render(<WhereChip isolated={true} />);
    expect(screen.queryByTestId("where-chip")).toBeNull();
    render(<WhereChip box="" />);
    expect(screen.queryByTestId("where-chip")).toBeNull();
  });
});

const call = (seq: number, extra: Partial<TraceStep>): TraceStep => ({
  seq, kind: "tool_call", ts: 1_000 + seq, span_id: `c${seq}`, parent_id: null, tool: `tool${seq}`,
  input: null, says: "", outcome: "ran", allowed: 1, status: "ok", latency_ms: 5, step: seq,
  input_summary: "", ...extra,
} as TraceStep);

describe("the inspector's tool rows", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockImplementation(() => Promise.resolve([]));
  });

  it("each row wears its own chip, or none", async () => {
    const turn: Turn = {
      key: 1, startedMs: 1_000, session: "s1", prompt: "run it", output: "done", trace: [],
      state: "done", approvals: [], spent: 0, tokensIn: 0, tokensOut: 0, cacheRead: 0,
      model: "m", local: true, traceId: "t1",
      steps: [call(1, { box: BOX, isolated: true } as Partial<TraceStep>),
              call(2, { isolated: false } as Partial<TraceStep>),
              call(3, {})],
    };
    render(<TurnInspector turn={turn} question="run it" onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Tools" }));
    const chips = await screen.findAllByTestId("where-chip");
    expect(chips.map((c) => c.textContent)).toEqual(["box a1b2c3d4", "no box"]);
    expect(chips[0].getAttribute("title")).toContain(BOX);
  });
});

describe("Activity's tool rows", () => {
  it("wear the chip when the event carries the fields, and nothing otherwise", async () => {
    const events = [
      { id: 3, trace_id: "t", ts: 3, kind: "tool_call", tool: "bash", box: BOX },
      { id: 2, trace_id: "t", ts: 2, kind: "tool_call", tool: "bash", isolated: false },
      { id: 1, trace_id: "t", ts: 1, kind: "tool_call", tool: "memory_search" },
    ];
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/approvals?state=history"))
        return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve([]);
      if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
      if (path.startsWith("/events")) return Promise.resolve({ events, total: 3 });
      if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
      if (path.startsWith("/audit")) return Promise.resolve({ lines: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
    render(
      <MemoryRouter initialEntries={["/activity/runs"]}>
        <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
      </MemoryRouter>,
    );
    const table = await screen.findByTestId("stream");
    const chips = await within(table).findAllByTestId("where-chip");
    expect(chips.map((c) => c.textContent)).toEqual(["box a1b2c3d4", "no box"]);
  });
});
