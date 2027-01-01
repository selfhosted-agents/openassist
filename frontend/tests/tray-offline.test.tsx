/* THE MARK WHEN THE SERVER IS OUT OF REACH. The panel's chunk is asked for when the browser is idle; one that cannot be fetched (a rejected dynamic import) says "Can't reach your OpenAssist;
 * this opens when it is back" in the panel's place, never the app-wide error screen, and the next open asks again (React keeps a rejected `lazy()` rejected for good). A panel that did open says
 * it cannot ask while the link is down, and not "Nothing is running". The error screen says only whether its report was saved. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), shown: "live" as string }));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()), api: mocks.api, turnsInFlight: () => 0, onTurnsChanged: () => () => undefined,
}));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => "",
  useStream: () => ({ counts: {} }),
  useShownLink: () => ({ shown: mocks.shown }),
}));
vi.mock("../src/kernel/lib/TurnStore", () => ({ useTurnStore: () => ({ turns: [], busyIn: () => false, stoppingIn: () => false, stop: vi.fn() }) }));
import Tray, { panelChunk } from "../src/kernel/shell/Tray";
import { resetMark } from "../src/kernel/lib/markfeed";
import { NeedsYouProvider } from "../src/kernel/lib/needsyou";
import { ErrorBoundary } from "../src/kernel/ui/ErrorBoundary";
import { report } from "../src/kernel/lib/clientError";

/** The panel's chunk, as a browser serves it while the server is down: the import rejects with the engine's own sentence. `loads` counts the asks. */
const chunk = { fail: true, loads: 0 };
const fetched = panelChunk.load;
beforeEach(() => {
  resetMark();
  mocks.shown = "live";
  chunk.fail = true;
  chunk.loads = 0;
  panelChunk.load = () => {
    chunk.loads += 1;
    return chunk.fail ? Promise.reject(new TypeError("Failed to fetch dynamically imported module: http://localhost/assets/TrayDialog-3f9a.js")) : fetched();
  };
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => (path.startsWith("/runs?") ? Promise.resolve({ items: [] }) : path === "/schedule" ? Promise.resolve({ history: [] }) : Promise.resolve([])));
});
afterEach(() => { cleanup(); vi.useRealTimers(); panelChunk.load = fetched; });

const app = () => (
  <ErrorBoundary where="app">
    <MemoryRouter initialEntries={["/memory"]}><NeedsYouProvider><Tray /></NeedsYouProvider></MemoryRouter>
  </ErrorBoundary>
);
const pill = () => document.querySelector<HTMLButtonElement>('[data-spec="chat.tray"]')!;
const settle = async () => { for (let i = 0; i < 6; i += 1) await act(async () => { await Promise.resolve(); }); };

describe("a panel whose chunk cannot load", () => {
  it("says it cannot be reached in the panel's place, keeps the app and the pill, and asks again at the next open", async () => {
    render(app());
    await settle();
    fireEvent.click(pill());
    const panel = await screen.findByRole("dialog", { name: "Now" });
    expect(within(panel).getByRole("status").textContent).toContain("Can't reach your OpenAssist; this opens when it is back");
    expect(document.body.textContent, "not the app-wide error").not.toMatch(/stopped rendering|the browser, not the server|Already reported|report of this/);
    expect(pill(), "the mark is still there").toBeTruthy();
    // closed, and the server is back: the next open asks for the chunk again and draws the panel
    fireEvent.click(within(panel).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Now" })).toBeNull());
    chunk.fail = false;
    fireEvent.click(pill());
    await waitFor(() => expect(screen.getByText("Nothing is running.")).toBeTruthy());
    expect(screen.queryByText(/this opens when it is back/)).toBeNull();
  });

  it("offers a fresh page, since the browser may keep the address that failed and the next open can fail once the server is back", async () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    try {
      render(app());
      await settle();
      fireEvent.click(pill());
      const panel = await screen.findByRole("dialog", { name: "Now" });
      fireEvent.click(within(panel).getByRole("button", { name: "Reload this page" }));
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("is asked for when the browser is idle, before any tap", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    chunk.fail = false;
    render(app());
    expect(chunk.loads).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(2_100); });
    expect(chunk.loads, "the panel's chunk was fetched on idle").toBe(1);
  });
});

describe("a panel opened while the link is down", () => {
  it("says it cannot ask what is running, not that nothing is", async () => {
    chunk.fail = false;
    mocks.shown = "down";
    render(app());
    await settle();
    fireEvent.click(pill());
    const panel = await screen.findByRole("dialog", { name: "Now" });
    expect(await within(panel).findByText("Can't ask what is running right now.")).toBeTruthy();
    expect(within(panel).queryByText("Nothing is running.")).toBeNull();
  });
});

describe("a panel with rows from before the link went down", () => {
  it("says it cannot ask what is running while the link is down, draws no live count, and the count returns with the link", async () => {
    chunk.fail = false;
    mocks.api.mockImplementation((path: string) => (path === "/runs?state=running" ? Promise.resolve({ items: [{ trace_id: "t-1", raw_prompt: "tidy my notes", started_ts: Date.now() }] })
      : path.startsWith("/runs?") ? Promise.resolve({ items: [] }) : path === "/schedule" ? Promise.resolve({ history: [] })
      : path === "/runs/t-1/subagents" ? Promise.resolve({ root: { trace_id: "t-1", parent_trace_id: null, title: null, status: "running", started: null, pending_card: null }, subagents: [] })
      : Promise.resolve([])));
    const view = render(app());
    await settle();
    fireEvent.click(pill());
    const panel = await screen.findByRole("dialog", { name: "Now" });
    await waitFor(() => expect(within(panel).getByTestId("tray-counts").textContent, "live: counted").toBe("1 running"));
    expect(within(panel).queryByText("Can't ask what is running right now.")).toBeNull();
    mocks.shown = "down";
    view.rerender(app());
    await settle();
    expect(within(panel).getByText("Can't ask what is running right now."), "the notice shows over the rows it still has").toBeTruthy();
    expect(within(panel).queryByTestId("tray-counts"), "no stale live count").toBeNull();
    expect(within(panel).queryByText("Nothing is running.")).toBeNull();
    mocks.shown = "live";
    view.rerender(app());
    await settle();
    await waitFor(() => expect(screen.getByTestId("tray-counts").textContent).toBe("1 running"));
    expect(screen.queryByText("Can't ask what is running right now.")).toBeNull();
  });
});

describe("the error screen's claims", () => {
  const Broken = ({ words }: { words: string }): never => { throw new Error(words); };
  const quiet = () => vi.spyOn(console, "error").mockImplementation(() => undefined);

  it("says the report was saved, once it was, and claims nothing of the cause or of what else stopped", async () => {
    const spy = quiet();
    mocks.api.mockImplementation(() => Promise.resolve({}));
    render(<ErrorBoundary where="view:x"><Broken words="render broke A" /></ErrorBoundary>);
    expect(await screen.findByText("A report of this was saved.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/browser|server|interrupted|Already reported|could not be saved/);
    spy.mockRestore();
  });

  it("says only that it could not be saved when the report could not be sent, and claims no outage", async () => {
    const spy = quiet();
    mocks.api.mockImplementation(() => Promise.reject(new Error("down")));
    render(<ErrorBoundary where="view:x"><Broken words="render broke B" /></ErrorBoundary>);
    expect(await screen.findByText("A report of this could not be saved.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/browser|server|reached|Already reported|was saved/);
    spy.mockRestore();
  });

  it("answers a chunk that could not load anywhere with the same plain line, and not with a claim of a browser fault", async () => {
    const spy = quiet();
    mocks.api.mockImplementation(() => Promise.reject(new Error("down")));
    render(<ErrorBoundary where="view:x"><Broken words="error loading dynamically imported module: /assets/Memory.js" /></ErrorBoundary>);
    expect((await screen.findByRole("alert")).textContent).toContain("Can't reach your OpenAssist; this opens when it is back");
    expect(document.body.textContent).not.toMatch(/stopped rendering|the browser, not the server|Already reported|report of this/);
    spy.mockRestore();
  });

  it("hands any other error from a panel's boundary up to the one above, which says it", async () => {
    const spy = quiet();
    mocks.api.mockImplementation(() => Promise.resolve({}));
    render(
      <ErrorBoundary where="app">
        <ErrorBoundary where="tray-panel" offline={<p>down</p>}><Broken words="render broke C" /></ErrorBoundary>
      </ErrorBoundary>);
    expect(await screen.findByText("This screen stopped rendering")).toBeTruthy();
    expect(screen.queryByText("down")).toBeNull();
    spy.mockRestore();
  });

  it("reports once, and a repeat answers as the first did", async () => {
    mocks.api.mockImplementation(() => Promise.reject(new Error("down")));
    const first = report({ kind: "render", message: "same twice", where: "x" });
    const again = report({ kind: "render", message: "same twice", where: "x" });
    await expect(first).resolves.toBe(false);
    await expect(again).resolves.toBe(false);
    expect(mocks.api).toHaveBeenCalledTimes(1);
  });
});
