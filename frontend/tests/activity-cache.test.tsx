/* Activity's Chats and runs tab keeps two tiles (how many runs, what today cost) and no longer draws the "Tool results" and "Today's cache" tiles, whose figures said nothing a person
 * acts on. A run's own share of reused input is a line behind its Details (`cache_read / total_input` from the `/runs` item), and a run with no input says nothing rather than "NaN%" or "0%".
 */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), revision: "" }));

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: (kind: string) => (kind === "events" ? mocks.revision : ""),
}));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
}));

import Activity from "../src/surfaces/activity/Activity";
import { deferred, type Deferred } from "./fixtures/deferred";

/* Every route Activity reads is a deferred released under act, so the tiles are asserted on a
 * drawn page synchronously. `/ledger` gets one per call, so a refetch is its own answer; a
 * test that never releases it is looking at the loading state. */
const tree = () => (
  <MemoryRouter initialEntries={["/activity/runs"]}>
    <Routes>
      <Route path="/activity/*" element={<Activity />} />
    </Routes>
  </MemoryRouter>
);

function serve(runs: Record<string, unknown>[] = []) {
  mocks.api.mockReset();
  const d = {
    history: deferred(), approvals: deferred(), runs: deferred(), events: deferred(),
    audit: deferred(), ledger: [] as Deferred<unknown>[],
  };
  mocks.api.mockImplementation((path: string) => {
    if (path.startsWith("/approvals?state=history")) return d.history.promise;
    if (path.startsWith("/approvals")) return d.approvals.promise;
    if (path.startsWith("/runs")) return d.runs.promise;
    if (path.startsWith("/events")) return d.events.promise;
    if (path.startsWith("/ledger")) {
      const l = deferred();
      d.ledger.push(l);
      return l.promise;
    }
    if (path.startsWith("/audit")) return d.audit.promise;
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
  const view = render(tree());
  const rest = () => act(async () => {
    d.history.resolve({ items: [], total: 0, limit: 0, cursor: null });
    d.approvals.resolve([]);
    d.runs.resolve({ items: runs, total: runs.length });
    d.events.resolve({ events: [], total: 0 });
    d.audit.resolve({ lines: [], total: 0 });
  });
  /** Answer every ledger read made so far. */
  const answer = (value: unknown | Error) => act(async () => {
    for (const l of d.ledger) { if (value instanceof Error) l.reject(value); else l.resolve(value); }
  });
  return { view, d, rest, answer };
}

async function respond(ledger: Record<string, unknown>, runs: Record<string, unknown>[] = []) {
  const page = serve(runs);
  await page.rest();
  await page.answer(ledger);
  return page;
}

const RUN = {
  trace_id: "t1", raw_prompt: "hello", model: "m", adapter: "anthropic", started_ts: 1_000,
  status: "ok", cost: 0.01,
};

const detailsOf = (table: HTMLElement) => {
  fireEvent.click(within(table).getByRole("button", { name: "Details" }));
  return within(table).getByTestId("run-details").textContent ?? "";
};

describe("the tiles", () => {
  it("are two: runs and today's cost, with no Tool results tile and no cache tile", async () => {
    await respond({ cost: 0.5, runs: 0, cache_efficiency: 0.71 });
    const tiles = within(screen.getByTestId("honesty"));
    expect(tiles.getAllByRole("region").map((r) => r.getAttribute("aria-label"))).toEqual(["Runs", "Today's cost"]);
    expect(screen.queryByRole("region", { name: /cache/i })).toBeNull();
    expect(screen.queryByRole("region", { name: /tool results/i })).toBeNull();
    expect(document.body.textContent).not.toMatch(/71%|cached/i);
  });
});

describe("a run's reused input", () => {
  it("is a line behind Details, not on the row: 0% for a run that read input but no cache", async () => {
    await respond({ cost: 0, runs: 1 }, [{ ...RUN, total_input: 1000, cache_read: 0 }]);
    const table = screen.getByTestId("stream");
    expect(table.textContent).not.toMatch(/cached/);
    expect(detailsOf(table)).toContain("input reused0%");
  });

  it("shows the run's own share there", async () => {
    await respond({ cost: 0, runs: 1 }, [{ ...RUN, total_input: 1000, cache_read: 900 }]);
    expect(detailsOf(screen.getByTestId("stream"))).toContain("input reused90%");
  });

  it("shows no share for a run with total_input 0", async () => {
    await respond({ cost: 0, runs: 2 }, [
      { ...RUN, total_input: 0, cache_read: 0 },
      { ...RUN, trace_id: "t2", started_ts: 900 },
    ]);
    const table = screen.getByTestId("stream");
    expect(table.textContent).not.toContain("NaN");
    expect(table.textContent).not.toContain("cached");
    fireEvent.click(within(table).getAllByRole("button", { name: "Details" })[0]!);
    expect(within(table).getAllByTestId("run-details")[0]!.textContent).not.toContain("input reused");
  });
});

describe("Activity's cost tile on an unmeasured log", () => {
  const MEASURED = /every call today was on a free endpoint/i;
  const cost = () => screen.getByRole("region", { name: /cost/i });

  it("a rejected log read says it failed and facts no measurement", async () => {
    const page = serve();
    await page.rest();
    await page.answer(new Error("log down"));
    expect(within(cost()).getByText(/log read failed/i)).toBeTruthy();
    expect(cost().textContent).not.toMatch(MEASURED);
    expect(cost().querySelector("b")?.textContent).toBe("—");
    expect(cost().textContent).not.toContain("$");
  });

  it("a loading log read says nothing is measured yet", async () => {
    const page = serve();
    await page.rest();
    expect(within(cost()).getByText(/not measured yet/i)).toBeTruthy();
    expect(cost().textContent).not.toMatch(MEASURED);
    expect(cost().textContent).not.toContain("$");
  });

  it("a served zero still says the day was measured and empty", async () => {
    const page = serve();
    await page.rest();
    await page.answer({ cost: 0, runs: 0, cache_efficiency: null });
    expect(within(cost()).getByText(/every call today was on a free endpoint/i)).toBeTruthy();
  });

  it("a failed refetch after a good answer reads as failed, not as the stale figure", async () => {
    mocks.revision = "";
    const page = serve();
    await page.rest();
    await page.answer({ cost: 1.5, runs: 3, cache_efficiency: 0.4 });
    const tile = cost();
    expect(within(tile).getByText("$1.50")).toBeTruthy();
    const before = page.d.ledger.length;
    mocks.revision = "2";
    await act(async () => { page.view.rerender(tree()); });
    /* The page's status line reads the ledger too, so a refetch is one more read for each of the two. */
    expect(page.d.ledger).toHaveLength(before * 2);
    await act(async () => { for (const l of page.d.ledger.slice(before)) l.reject(new Error("log down")); });
    expect(within(tile).getByText(/log read failed/i)).toBeTruthy();
    expect(tile.textContent).not.toContain("$");
    expect(within(tile).getByRole("alert")).toBeTruthy();
    mocks.revision = "";
  });
});
