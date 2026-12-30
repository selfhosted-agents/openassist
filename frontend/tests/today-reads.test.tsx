import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), rev: { approvals: "1", events: "1" } as Record<string, string> }));

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: (kind: string) => mocks.rev[kind] ?? "",
}));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()), api: mocks.api,
}));

import { ApiError } from "../src/kernel/lib/api";
import { useTodayReads } from "../src/surfaces/today/reads";
import { READ } from "../src/surfaces/today/words";

const reads = (starts: string) => mocks.api.mock.calls.filter(([p]) => String(p).startsWith(starts)).length;
/** The queue itself: `/approvals` and not the paused read (`/approvals?state=paused`) that shares its prefix. */
const queue = () => mocks.api.mock.calls.filter(([p]) => p === READ.approvals).length;
const paused = () => mocks.api.mock.calls.filter(([p]) => p === READ.paused).length;

describe("useTodayReads", () => {
  beforeEach(() => { mocks.api.mockReset(); mocks.api.mockResolvedValue([]); mocks.rev = { approvals: "1", events: "1" }; });

  it("reads the cards and the connectors again when the approvals revision moves, and not the tool calls", async () => {
    const { rerender } = renderHook(() => useTodayReads());
    await waitFor(() => expect(queue()).toBe(1));
    expect(paused()).toBe(1);
    expect(reads(READ.plugins)).toBe(1);
    mocks.rev = { approvals: "2", events: "1" };
    rerender();
    await waitFor(() => expect(queue()).toBe(2));
    expect(paused()).toBe(2);                                  // a run left paused moves with the same revision as the cards
    expect(reads(READ.plugins)).toBe(2);
    expect(reads("/audit")).toBe(1);
  });

  it("counts the day's tool calls again when an event lands, without reading the connector list, which counts calls itself", async () => {
    const { rerender } = renderHook(() => useTodayReads());
    await waitFor(() => expect(reads("/audit")).toBe(1));
    mocks.rev = { approvals: "1", events: "2" };
    rerender();
    await waitFor(() => expect(reads("/audit")).toBe(2));
    expect(reads(READ.plugins)).toBe(1);
    expect(queue()).toBe(1);
    expect(paused()).toBe(1);
  });

  it("keeps the night's cards a read could not reach apart from the ones it read, so one failing task does not darken the section", async () => {
    const job = (name: string) => ({ name, authored: true, enabled: true, deliver: ["today"] });
    mocks.api.mockImplementation(async (path: string) => {
      if (path === READ.schedule) return { jobs: [job("brief"), job("digest")] };
      if (path.startsWith("/today/slept")) return { from_ms: 1, to_ms: 2, runs: [{ job: "brief", trace_id: "t-brief" }, { job: "digest", trace_id: "t-digest" }] };
      if (path === READ.runsOf("brief")) return { items: [{ trace_id: "t-brief", status: "ok" }] };
      if (path === READ.runsOf("digest")) return { items: [] };                         // the digest has run so often since that the night is past this page
      if (path === READ.runOf("t-digest")) throw new ApiError(500, "the run could not be read");
      return [];
    });
    const { result } = renderHook(() => useTodayReads());
    await waitFor(() => expect(result.current.briefs.data).toBeTruthy());
    expect(result.current.briefs.error).toBeFalsy();
    expect(result.current.briefs.data!.briefs.map((b) => b.name)).toEqual(["brief"]);
    expect(result.current.briefs.data!.unread).toEqual([{ name: "digest", error: "the run could not be read" }]);
  });
});
