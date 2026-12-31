/* What the mark reads that is not a frame, through the real tray: the rows, the pending cards, the link and memory moving. What leaves the mark alone is as much the rule as what moves it. */
import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  api: vi.fn(), revision: {} as Record<string, string>, shown: "live" as string,
}));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()), api: mocks.api, turnsInFlight: () => 0, onTurnsChanged: () => () => undefined,
}));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: (kind: string) => mocks.revision[kind] ?? "",
  useStream: () => ({ counts: {} }),
  useShownLink: () => ({ shown: mocks.shown }),
}));
vi.mock("../src/kernel/lib/TurnStore", () => ({ useTurnStore: () => ({ turns: [], busyIn: () => false, stoppingIn: () => false, stop: vi.fn() }) }));

import Tray from "../src/kernel/shell/Tray";
import { resetMark } from "../src/kernel/lib/markfeed";
import { NeedsYouProvider } from "../src/kernel/lib/needsyou";
import { notable, workingKeys } from "../src/kernel/lib/useMark";
import type { Row } from "../src/kernel/lib/trayitems";

type World = { history: Record<string, unknown>[]; approvals: unknown[]; plans: unknown[]; plugins: unknown[]; changes: unknown[] };
let world: World;

beforeEach(() => {
  resetMark();
  mocks.revision = {};
  mocks.shown = "live";
  world = { history: [], approvals: [], plans: [], plugins: [], changes: [] };
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path.startsWith("/runs?")) return Promise.resolve({ items: [] });
    if (path === "/schedule") return Promise.resolve({ history: world.history });
    if (path === "/approvals") return Promise.resolve(world.approvals);
    if (path === "/waiting/plans") return Promise.resolve(world.plans);
    if (path === "/plugins") return Promise.resolve(world.plugins);
    if (path.startsWith("/memory/changes")) return Promise.resolve(world.changes);
    return Promise.resolve([]);
  });
});

const tray = () => <MemoryRouter initialEntries={["/memory"]}><NeedsYouProvider><Tray /></NeedsYouProvider></MemoryRouter>;
const mark = () => document.querySelector('[data-spec="chat.tray"] [data-state]')?.getAttribute("data-state");
const settle = async () => { for (let i = 0; i < 6; i += 1) await act(async () => { await Promise.resolve(); }); };

describe("what moves the mark", () => {
  it("is a job that is not the product's own upkeep, running: thinking, named by the job", async () => {
    world.history = [{ id: 1, job: "mail sync", status: "running", trace_id: "j1", builtin: false }];
    render(tray());
    await waitFor(() => expect(mark()).toBe("thinking"));
    expect(screen.getAllByRole("button", { name: "OpenAssist: thinking, Working on: mail sync" }).length).toBeGreaterThan(0);
  });

  it("is a card waiting on the owner, with the card's own title", async () => {
    world.approvals = [{ id: 4, trace_id: "t1", sentence: "Send the report to Mara" }];
    render(tray());
    await waitFor(() => expect(mark()).toBe("waiting"));
    expect(screen.getAllByRole("button", { name: "OpenAssist: waiting for you, Waiting for you: Send the report to Mara" }).length).toBeGreaterThan(0);
  });

  it("is a change to memory that is not the owner's and newer than the last one seen, as a noted line with the claim", async () => {
    mocks.revision.memory = "r1";
    world.changes = [{ run: "t0", when: 1, by: "curator", added: ["Last night's claim"], removed: [] }];
    const view = render(tray());
    await settle();
    expect(mark(), "the row on the page at the start is last night's, not news").toBe("rest");
    world.changes = [{ run: "t1", when: 2, by: "curator", added: ["Theo starts at the library"], removed: [] }];
    mocks.revision.memory = "r2";
    view.rerender(tray());
    await waitFor(() => expect(mark()).toBe("noted"));
    expect(screen.getAllByRole("button", { name: "OpenAssist: noted, Noted: “Theo starts at the library”" }).length).toBeGreaterThan(0);
  });

  it("is the link down, and only down: a stream that fell back to polling is not offline", async () => {
    mocks.shown = "down";
    const view = render(tray());
    await waitFor(() => expect(mark()).toBe("offline"));
    mocks.shown = "degraded";
    view.rerender(tray());
    await waitFor(() => expect(mark()).not.toBe("offline"), { timeout: 4000 });
    mocks.shown = "live";
    view.rerender(tray());
    await settle();
    await waitFor(() => expect(mark()).toBe("rest"), { timeout: 4000 });
  });
});

describe("what leaves the mark alone", () => {
  it("is a built-in upkeep job, running: it keeps its row in the tray and the mark stays at rest", async () => {
    world.history = [{ id: 1, job: "curate", status: "running", trace_id: "j1", builtin: true }];
    render(tray());
    await settle();
    expect(mark()).toBe("rest");
    act(() => document.querySelector<HTMLButtonElement>('[data-spec="chat.tray"]')!.click());
    expect((await screen.findByTestId("tray-counts")).textContent, "the row is still counted and listed").toBe("1 running");
    expect(screen.getByText("curate")).toBeTruthy();
  });

  it("is the owner's own write to memory", async () => {
    mocks.revision.memory = "r1";
    const view = render(tray());
    await settle();
    world.changes = [{ run: "t1", when: 2, by: "you", added: ["I take the 8:10 train"], removed: [] }];
    mocks.revision.memory = "r2";
    view.rerender(tray());
    await settle();
    expect(mark()).toBe("rest");
  });

  it("is memory moving with no new row to list: an index, a source or a note kept by no run", async () => {
    mocks.revision.memory = "r1";
    world.changes = [{ run: "t0", when: 1, by: "curator", added: ["Last night's claim"], removed: [] }];
    const view = render(tray());
    await settle();
    for (const revision of ["r2", "r3"]) {
      mocks.revision.memory = revision;
      view.rerender(tray());
      await settle();
    }
    expect(mark()).toBe("rest");
  });

  it("is a plan held for the owner's yes and a connector waiting on a token: they count in Needs you and have no card", async () => {
    world.plans = [{ id: 1, title: "Move the receipts" }];
    world.plugins = [{ name: "github", state: "needs_secret" }];
    render(tray());
    await settle();
    expect(mark()).toBe("rest");
  });
});

describe("the rows and the changes the mark takes", () => {
  const row = (over: Partial<Row>): Row => ({ id: "r", kind: "turn", group: "working", title: "t", ...over });

  it("counts a working row by its run, and leaves out a built-in job and a row that is not working", () => {
    expect(workingKeys([row({ trace: "t1" }), row({ id: "job:1", kind: "job", builtin: true }), row({ id: "job:2", kind: "job" }),
                        row({ id: "x", group: "needs", trace: "t3" }), row({ id: "y", group: "done", trace: "t4" })])).toEqual(["t1", "job:2"]);
  });

  it("notes a change by anyone but the owner", () => {
    const change = (by: string) => ({ by, added: [], removed: [] }) as unknown as Parameters<typeof notable>[0];
    expect([notable(change("curator")), notable(change("assistant")), notable(change("system")), notable(change("you")), notable(undefined)])
      .toEqual([true, true, true, false, false]);
  });
});
