/* THE MARK WHEN THE SERVER IS OUT OF REACH. The panel's chunk is asked for when the browser is idle; one that cannot be fetched (a rejected dynamic import) says "Can't reach your OpenAssist;
 * this opens when it is back" in the panel's place, never the app-wide error screen, and the next open asks again (React keeps a rejected `lazy()` rejected for good). A panel that did open says
 * it cannot ask while the link is down, and not "Nothing is running". The error screen says "the browser, not the server" and "already reported" only when a report reached the server. */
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
    expect(within(panel).getByRole("status").textContent).toBe("Can't reach your OpenAssist; this opens when it is back");
    expect(document.body.textContent, "not the app-wide error").not.toMatch(/stopped rendering|the browser, not the server|Already reported/);
    expect(pill(), "the mark is still there").toBeTruthy();
    // closed, and the server is back: the next open asks for the chunk again and draws the panel
    fireEvent.click(within(panel).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Now" })).toBeNull());
    chunk.fail = false;
    fireEvent.click(pill());
    await waitFor(() => expect(screen.getByText("Nothing is running.")).toBeTruthy());
    expect(screen.queryByText(/this opens when it is back/)).toBeNull();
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

describe("the error screen's claims", () => {
  const Broken = ({ words }: { words: string }): never => { throw new Error(words); };
  const quiet = () => vi.spyOn(console, "error").mockImplementation(() => undefined);

  it("says the browser, not the server, and already reported, once the report reached the server", async () => {
    const spy = quiet();
    mocks.api.mockImplementation(() => Promise.resolve({}));
    render(<ErrorBoundary where="view:x"><Broken words="render broke A" /></ErrorBoundary>);
    expect(await screen.findByText(/this is the browser, not the server/)).toBeTruthy();
    expect(screen.getByText(/Already reported/)).toBeTruthy();
    spy.mockRestore();
  });

  it("says neither, and that it could not be reported, when the server cannot be reached", async () => {
    const spy = quiet();
    mocks.api.mockImplementation(() => Promise.reject(new Error("down")));
    render(<ErrorBoundary where="view:x"><Broken words="render broke B" /></ErrorBoundary>);
    expect(await screen.findByText("This could not be reported: your OpenAssist could not be reached.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/the browser, not the server|Already reported/);
    spy.mockRestore();
  });

  it("answers a chunk that could not load anywhere with the same plain line, and not with a claim of a browser fault", async () => {
    const spy = quiet();
    mocks.api.mockImplementation(() => Promise.reject(new Error("down")));
    render(<ErrorBoundary where="view:x"><Broken words="error loading dynamically imported module: /assets/Memory.js" /></ErrorBoundary>);
    expect((await screen.findByRole("alert")).textContent).toContain("Can't reach your OpenAssist; this opens when it is back");
    expect(document.body.textContent).not.toMatch(/stopped rendering|the browser, not the server|Already reported/);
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
