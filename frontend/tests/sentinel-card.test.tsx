/* The safety check's card at the foot of the rail is drawn ONLY when the check is in trouble: while it answers, there is nothing to say (no status card in the normal state). */
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), busy: 0 }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useStream: () => ({ counts: { busy: mocks.busy }, identity: null, revisions: {} }),
}));

import { SentinelCard } from "../src/kernel/shell/SentinelCard";

afterEach(() => { cleanup(); mocks.api.mockReset(); mocks.busy = 0; });

/** A whole plugin's row, as `GET /plugins` serves it: it has its one server. A row the console could not read whole has none. */
const plugin = (state: string, extra: Record<string, unknown> = {}) => ({ state, servers: [{ name: "x" }], ...extra });

/** `rooms` is what `GET /rooms` answers: the sandboxes running now, an Error for a broker nobody could ask. */
const card = async (rows: unknown, busy = 0, rooms: unknown = []) => {
  mocks.busy = busy;
  mocks.api.mockImplementation((path: string) => {
    const answer = path === "/rooms" ? rooms : rows;
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
  });
  const view = render(<MemoryRouter><SentinelCard /></MemoryRouter>);
  await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/plugins"));
  /* Let the reads land before looking: the card draws only once one says trouble. */
  await new Promise((r) => setTimeout(r, 30));
  return view.container;
};

describe("the safety check's card", () => {
  it("draws nothing while the check answers, with sandboxes running or not, working or idle", async () => {
    expect((await card([plugin("installed"), plugin("off")], 0, [{ plugin: "a", room: "r1" }])).textContent).toBe("");
    cleanup();
    expect((await card([plugin("installed")], 3, [])).textContent).toBe("");
  });

  it("draws nothing when no connector was asked about, when the only rows are ones the console could not read whole, and while it is still reading", async () => {
    expect((await card([])).textContent).toBe("");
    cleanup();
    expect((await card([{ state: "off", code: "spec_refused", servers: [] }, { state: "installing" }])).textContent).toBe("");
    cleanup(); mocks.api.mockReset();
    mocks.api.mockReturnValue(new Promise(() => {}));
    render(<MemoryRouter><SentinelCard /></MemoryRouter>);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("says the check is not answering, in plain words, and leads to How it works", async () => {
    const view = await card([plugin("installed", { sentinel: "unreachable" })]);
    const link = view.querySelector("a")!;
    expect(link.textContent).toBe("Safety check not answeringconnectors show what their files say");
    expect(link.getAttribute("href")).toBe("/security");
  });

  it("says its state could not be read when the read failed or answered with something else, and never says on", async () => {
    expect((await card(new Error("503"))).textContent).toBe("Safety checkits state could not be read");
    cleanup(); mocks.api.mockReset();
    expect((await card({}, 0, [])).textContent).toBe("Safety checkits state could not be read");
  });
});
