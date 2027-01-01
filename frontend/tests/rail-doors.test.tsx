/* TASKS AND SPACES WAIT UNTIL THEY ARE WANTED: a new owner's rail is five doors, and each of the two joins it once the owner has one or has opened its page.
 * What is not known yet draws nothing (so nothing is drawn and then taken away), a read that failed draws the door, and neither page is ever out of reach. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LATER_SLOTS, MORE_SLOTS, RAIL_SECTIONS, TAB_SLOTS } from "../src/contract";
import type { SpaceRow } from "../src/contract/wire";
import type { Spaces } from "../src/kernel/lib/spaces";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { App } from "../src/kernel/shell/App";
import { DOORS_KEY, rereadOpenedDoors } from "../src/kernel/shell/doors";
import { TabBar } from "../src/kernel/shell/PhoneBars";
import { Rail } from "../src/kernel/shell/Rail";
import { VIEWS } from "../src/surfaces";
import { quiet } from "./fixtures/settingsWorld";
import { mocks } from "./kit";

const live = vi.hoisted(() => ({ counts: {} as Record<string, number>, state: "live" }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useStream: () => ({ counts: live.counts, identity: null, revisions: {}, staleBuild: false, link: { state: live.state, reason: null, heardAt: null, changedAt: 0 } }),
}));

const SPACE = { name: "homelab", title: "Homelab", icon: "server", hue: "c2" } as SpaceRow;
const NO_SPACES: Spaces = { rows: [], error: null };
const FIVE = ["Today", "Chat", "Memory", "Connectors", "Settings", "Advanced"];
const SEVEN = ["Today", "Chat", "Memory", "Tasks", "Spaces", "Connectors", "Settings", "Advanced"];

const tree = (path: string, spaces: Spaces) => <MemoryRouter initialEntries={[path]}><Rail views={VIEWS} spaces={spaces} /></MemoryRouter>;
const at = (path: string, spaces: Spaces = NO_SPACES) => render(tree(path, spaces));
const rail = () => screen.getByRole("navigation", { name: "mission control views" });
/** The rail's doors by name, without the brand. */
const doors = () => within(rail()).getAllByRole("link").map((a) => a.textContent).filter((name) => name !== "OpenAssist");
const without = (gone: string) => SEVEN.filter((name) => name !== gone);

beforeEach(() => {
  localStorage.clear();
  rereadOpenedDoors();
  live.counts = { approvals: 0, tasks: 0 };
  live.state = "live";
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(
    path.startsWith("/approvals") || path === "/plugins" || path === "/spaces" || path.startsWith("/sessions") ? [] : path === "/schedule" ? { jobs: [], history: [] } : quiet(path)));
});

describe("the doors a new owner sees", () => {
  it("are five, with Advanced at the foot", () => {
    at("/today");
    expect(doors()).toEqual(FIVE);
  });

  it("gain Tasks with a task of their own, in its place", () => {
    live.counts = { approvals: 0, tasks: 1 };
    at("/today");
    expect(doors()).toEqual(without("Spaces"));
  });

  it("gain Spaces with a space, in its place", () => {
    at("/today", { rows: [SPACE], error: null });
    expect(doors()).toEqual(without("Tasks"));
  });

  it("keep a door once it was wanted: removing the last task or space does not take it away", () => {
    live.counts = { approvals: 0, tasks: 1 };
    at("/today", { rows: [SPACE], error: null }).unmount();
    live.counts = { approvals: 0, tasks: 0 };
    at("/today");
    expect(doors()).toEqual(SEVEN);
  });
});

describe("opening a page", () => {
  it.each([["/tasks", "Tasks", "Spaces"], ["/tasks/weekly_roundup", "Tasks", "Spaces"], ["/spaces/new", "Spaces", "Tasks"], ["/plugins/install/j1?space", "Spaces", "Tasks"]])(
    "at %s draws and lights its door, and the door stays afterwards", (path, door, other) => {
      const { unmount } = at(path);
      expect(doors()).toEqual(without(other));
      expect(within(rail()).getByRole("link", { name: door }).getAttribute("aria-current")).toBe("page");
      unmount();
      rereadOpenedDoors();          // a reload: what is left is what the browser kept
      at("/today");
      expect(doors()).toEqual(without(other));
    });

  it("from the palette is such an opening, and the palette offers both pages while neither is a door", async () => {
    render(<TurnProvider><MemoryRouter initialEntries={["/today"]}><App /></MemoryRouter></TurnProvider>);
    await waitFor(() => expect(doors()).toEqual(FIVE));
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    const box = await screen.findByRole("textbox", { name: "search and run" });
    fireEvent.change(box, { target: { value: "spaces" } });
    expect((await screen.findAllByRole("option", { name: /^Spaces/ })).length).toBeGreaterThan(0);
    fireEvent.change(box, { target: { value: "tasks" } });
    await screen.findAllByRole("option", { name: /^Tasks/ });
    fireEvent.keyDown(box, { key: "Enter" });
    await screen.findByRole("heading", { level: 1, name: "Tasks" });
    expect(doors()).toEqual(without("Spaces"));
    fireEvent.click(within(rail()).getByRole("link", { name: "Settings" }));
    await waitFor(() => expect(within(rail()).getByRole("link", { name: "Settings" }).getAttribute("aria-current")).toBe("page"));
    expect(doors()).toEqual(without("Spaces"));
  });

  it("from Settings is offered by a row for each", async () => {
    render(<TurnProvider><MemoryRouter initialEntries={["/settings"]}><App /></MemoryRouter></TurnProvider>);
    const main = screen.getByRole("main");
    expect((await within(main).findByRole("link", { name: /^Tasks/ })).getAttribute("href")).toBe("/tasks");
    expect(within(main).getByRole("link", { name: /^Spaces/ }).getAttribute("href")).toBe("/spaces");
    expect(doors()).toEqual(FIVE);
  });
});

describe("what is not known", () => {
  it("draws neither door while the reads are out, and never draws one to take it away", () => {
    live.counts = {};
    live.state = "connecting";
    const { rerender } = at("/today", { rows: null, error: null });
    expect(doors()).toEqual(FIVE);
    live.counts = { approvals: 0, tasks: 0 };
    live.state = "live";
    rerender(tree("/today", NO_SPACES));
    expect(doors()).toEqual(FIVE);
  });

  it("draws a door it drew before from the first frame, while the reads are out", () => {
    localStorage.setItem(DOORS_KEY, JSON.stringify(["tasks", "spaces"]));
    rereadOpenedDoors();
    live.counts = {};
    live.state = "connecting";
    at("/today", { rows: null, error: null });
    expect(doors()).toEqual(SEVEN);
  });

  it("draws Spaces when the list could not be read, whether or not an older answer is held, and does not keep it", () => {
    for (const rows of [null, []]) {
      const { unmount } = at("/today", { rows, error: "the spaces could not be read" });
      expect(doors()).toEqual(without("Tasks"));
      unmount();
    }
    at("/today");
    expect(doors(), "a failure is not an opening").toEqual(FIVE);
  });

  it("draws Tasks when the server could not count them, or the stream is down with no count heard", () => {
    live.counts = { approvals: 0 };
    at("/today").unmount();
    for (const [counts, state] of [[{ approvals: 0 }, "live"], [{}, "degraded"], [{}, "down"]] as const) {
      live.counts = counts;
      live.state = state;
      const { unmount } = at("/today");
      expect(doors(), `${JSON.stringify(counts)} ${state}`).toEqual(without("Spaces"));
      unmount();
    }
    live.counts = { approvals: 0, tasks: 0 };
    live.state = "down";
    at("/today");
    expect(doors(), "a count already heard still holds when the stream drops").toEqual(FIVE);
  });

  it("reads a browser that keeps something else, or nothing, as no door opened", () => {
    for (const kept of ["not json", "{}", '["today","vault"]']) {
      localStorage.setItem(DOORS_KEY, kept);
      rereadOpenedDoors();
      const { unmount } = at("/today");
      expect(doors(), kept).toEqual(FIVE);
      unmount();
    }
  });

  it("still keeps an opened door for this visit when the browser refuses storage", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    at("/tasks").unmount();
    at("/today");
    expect(doors()).toEqual(without("Spaces"));
  });
});

describe("the phone", () => {
  it("has neither in its bar, and always both in More, which is where a new owner opens them", async () => {
    expect(TAB_SLOTS.filter((slot) => LATER_SLOTS.includes(slot))).toEqual([]);
    expect(LATER_SLOTS.every((slot) => MORE_SLOTS.includes(slot) && RAIL_SECTIONS.some((s) => s.slots.includes(slot)))).toBe(true);
    render(<MemoryRouter initialEntries={["/today"]}><TabBar views={VIEWS} /><Rail views={VIEWS} spaces={NO_SPACES} /></MemoryRouter>);
    const bar = screen.getByRole("navigation", { name: "tabs" });
    expect(within(bar).getAllByRole("link").map((a) => a.textContent)).toEqual(["Today", "Chat", "Activity", "Memory"]);
    fireEvent.click(within(bar).getByRole("button", { name: "More" }));
    const sheet = await screen.findByTestId("sheet");
    expect(within(sheet).getByRole("link", { name: "Spaces" })).toBeTruthy();
    fireEvent.click(within(sheet).getByRole("link", { name: "Tasks" }));
    await waitFor(() => expect(localStorage.getItem(DOORS_KEY)).toBe('["tasks"]'));
  });
});
