/* The tray, through the real pill and panel: the mark and its line drawn at rest and at work, rows from the three reads, the one count the panel carries,
 * this turn's steps with the gate's words, Stop that reaches only its own row's run, a held row whose card stays answerable, and the keys. `api` is the only seam faked. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  revision: { runs: "", schedule: "" } as Record<string, string>,
  counts: {} as Record<string, number>,
  busy: new Set<string>(),
  stop: vi.fn(),
  /** The turns this tab holds, as the store gives them (`TurnStore.turns`). */
  turns: [] as unknown[],
  /** The turns this tab has open, and who asked to hear when that changes (`api.onTurnsChanged`). */
  open: 0, watchers: new Set<() => void>(),
}));

vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()), api: mocks.api,
  turnsInFlight: () => mocks.open,
  onTurnsChanged: (fn: () => void) => { mocks.watchers.add(fn); return () => { mocks.watchers.delete(fn); }; },
}));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: (kind: string) => mocks.revision[kind] ?? "",
  useStream: () => ({ counts: mocks.counts }),
}));
vi.mock("../src/kernel/lib/TurnStore", () => ({
  useTurnStore: () => ({
    turns: mocks.turns, busyIn: (session: string) => mocks.busy.has(session), stoppingIn: () => false, stop: mocks.stop,
  }),
}));

import Tray from "../src/kernel/shell/Tray";
import { feed, resetMark } from "../src/kernel/lib/markfeed";
import { NeedsYouProvider } from "../src/kernel/lib/needsyou";
import { markRunSettled } from "../src/kernel/lib/runsended";

type Run = { trace_id: string; raw_prompt?: string; job?: string; conversation_id?: string;
             started_ts?: number; status?: string };
type Node = { trace_id: string; parent_trace_id: string | null; title: string | null;
              status: string; started: number | null; pending_card: unknown; outside?: boolean };
type Approval = { id: number; trace_id: string | null; sentence?: string };
type World = {
  waiting: Run[]; running: Run[]; ok: Run[]; history: Record<string, unknown>[];
  children: Record<string, Node[]>; approvals: Approval[];
};
let world: World;

const node = (trace_id: string, status: string, title: string | null = null): Node =>
  ({ trace_id, parent_trace_id: null, title, status, started: null, pending_card: null });

beforeEach(() => {
  resetMark();
  mocks.turns = [];
  mocks.open = 0;
  world = { waiting: [], running: [], ok: [], history: [], children: {}, approvals: [] };
  mocks.revision.runs = "";
  mocks.counts = {};
  mocks.busy.clear();
  mocks.stop.mockReset();
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === "/runs?state=waiting") return Promise.resolve({ items: world.waiting });
    if (path === "/runs?state=running") return Promise.resolve({ items: world.running });
    if (path === "/runs?state=ok") return Promise.resolve({ items: world.ok });
    if (path === "/schedule") return Promise.resolve({ history: world.history });
    if (path === "/approvals") return Promise.resolve(world.approvals);
    const tree = /^\/runs\/([^/]+)\/subagents$/.exec(path);
    if (tree) {
      return Promise.resolve({ root: node(tree[1], "running"),
                               subagents: world.children[tree[1]] ?? [] });
    }
    return Promise.resolve({});
  });
});

const cancels = () => mocks.api.mock.calls.filter(([p]) => String(p).endsWith("/cancel"));
const page = (at: string) => <MemoryRouter initialEntries={[at]}><Tray /></MemoryRouter>;

async function mount(at = "/memory") {
  const view = render(page(at));
  await act(async () => { await Promise.resolve(); });
  return view;
}
const pill = (view: { container: HTMLElement }) =>
  view.container.querySelector('[data-spec="chat.tray"]') as HTMLElement;
/** The state the pill's mark is drawn in. */
const stateOf = (view: { container: HTMLElement }) => pill(view)?.querySelector("[data-state]")?.getAttribute("data-state");
/** The pill, at rest: the mark alone, no words and no count. */
const atRest = (view: { container: HTMLElement }) => waitFor(() => expect(stateOf(view)).toBe("rest"), { timeout: 4000 });

/** Open the panel, once: a second call finds it open and leaves it. */
async function open(view: { container: HTMLElement }) {
  if (!screen.queryByRole("dialog", { name: "Now" })) fireEvent.click(pill(view));
  return screen.findByRole("dialog", { name: "Now" });
}
/** What the panel counts, as the pill used to say it ("2 running · 1 needs you"). */
const says = async (view: { container: HTMLElement }, text: string) => {
  const panel = await open(view);
  await waitFor(() => expect(within(panel).getByTestId("tray-counts").textContent).toContain(text));
};

describe("the pill and the panel", () => {
  it("draw the pill at rest, the mark alone with no count and no words, and its tap opens the panel, which says nothing is running", async () => {
    const view = await mount();
    expect(stateOf(view)).toBe("rest");
    expect(pill(view).textContent, "no count at rest").not.toMatch(/\d/);
    expect(pill(view).getAttribute("aria-label")).toBe("OpenAssist: nothing running");
    expect(screen.getAllByRole("button", { name: "OpenAssist: nothing running" }), "the pill and the phone's button").toHaveLength(2);
    const panel = await open(view);
    expect(within(panel).getByText("Nothing is running.")).toBeTruthy();
    expect(within(panel).getByText("0 items")).toBeTruthy();
    expect(within(panel).getByTestId("tray-counts").textContent).toBe("0 running");
    expect(within(panel).queryByTestId("tray-now"), "no line at rest").toBeNull();
    expect(within(panel).queryByTestId("tray-step")).toBeNull();
  });

  it("count the rows the panel lists, and the pill says what is going on in a line and not in numbers", async () => {
    world.waiting = [{ trace_id: "t1", raw_prompt: "railway folder", conversation_id: "c1" }];
    world.running = [{ trace_id: "t2", raw_prompt: "draft the reply" }];
    world.children = { t2: [node("k1", "running", "reader: weather.gov")] };
    world.history = [{ id: 7, job: "mail sync", status: "running", trace_id: null }];
    const view = await mount();
    await says(view, "3 running · 1 needs you");
    expect(pill(view).textContent, "the counts moved to the panel").not.toMatch(/running|needs you|items/);
    const panel = await open(view);
    expect(within(panel).getByText("4 items")).toBeTruthy();
    const titles = within(panel).getAllByRole("listitem").map((li) => li.querySelector("b")?.textContent);
    expect(titles.filter(Boolean)).toEqual(["railway folder", "draft the reply", "reader: weather.gov", "mail sync"]);
    expect(within(panel).getByText("child task")).toBeTruthy();
    expect(within(panel).getByText("job")).toBeTruthy();
  });

  it("say the rail's own count of what needs you, so an install card the turn rows do not carry is counted like the badge counts it", async () => {
    world.waiting = [{ trace_id: "t1", raw_prompt: "railway folder", conversation_id: "c1", status: "needs_approval" }];
    world.approvals = [{ id: 1, trace_id: "t1" }];
    mocks.counts = { approvals: 2 };    // the chat's card and an install card: the badge, Today and Approvals all say 2
    const view = await mount("/memory");
    await says(view, "0 running · 2 needs you");
  });

  it("open onto the cards the pill counts: five task and install cards and no turn row read '5 needs you' and the panel lists them, never 'Nothing is running'", async () => {
    world.approvals = [1, 2, 3, 4, 5].map((id) => ({ id, trace_id: `task-leg:${id}` }));
    mocks.counts = { approvals: 5 };
    const view = await mount("/memory");
    await says(view, "0 running · 5 needs you");
    const panel = await open(view);
    expect(within(panel).queryByText("Nothing is running.")).toBeNull();
    expect(within(panel).getByText("5 items")).toBeTruthy();
    expect(within(panel).getByText("Needs you").textContent).toBe("Needs you 5");
    expect(within(panel).getByText("5 more cards")).toBeTruthy();
    expect(within(panel).getByRole("link", { name: /open Approvals/ }).getAttribute("href")).toBe("/approvals");
  });

  it("list a turn's own row and the cards no turn carries once each, so the group's count is the pill's count", async () => {
    world.waiting = [{ trace_id: "t1", raw_prompt: "railway folder", conversation_id: "c1", status: "needs_approval" }];
    world.approvals = [{ id: 1, trace_id: "t1" }, { id: 2, trace_id: "task-leg:2" }];
    mocks.counts = { approvals: 2 };
    const view = await mount("/memory");
    await says(view, "0 running · 2 needs you");
    const panel = await open(view);
    expect(within(panel).getByText("Needs you").textContent).toBe("Needs you 2");
    expect(within(panel).getByText("railway folder")).toBeTruthy();
    expect(within(panel).getByText("1 more card")).toBeTruthy();
    expect(within(panel).getByText("2 items")).toBeTruthy();
  });

  it("say nothing is running only when no card waits either, and draw no more-cards line for one", async () => {
    world.running = [{ trace_id: "t2", raw_prompt: "draft the reply" }];
    const view = await mount("/memory");
    await says(view, "1 running");
    const panel = await open(view);
    expect(within(panel).queryByText(/more card/)).toBeNull();
    expect(within(panel).queryByText("Needs you")).toBeNull();
    expect(within(panel).getByText("1 item")).toBeTruthy();
  });

  it("draw the amber dot off Chat and Today only", async () => {
    world.waiting = [{ trace_id: "t1", raw_prompt: "railway folder" }];
    for (const [at, dot] of [["/chat", false], ["/today", false], ["/chat/c1", false],
                             ["/memory", true], ["/activity", true]] as const) {
      const view = await mount(at);
      await says(view, "1 needs you");
      expect(!!screen.queryByTestId("tray-dot"), at).toBe(dot);
      cleanup();
    }
  });

  it("mark the pill and the open panel with the page's id, in document order, and nothing else", async () => {
    world.waiting = [{ trace_id: "t1", raw_prompt: "railway folder", conversation_id: "c1" }];
    const view = await mount();
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/approvals"));
    const marked = () => [...view.container.querySelectorAll('[data-spec="chat.tray"]')];
    expect(marked().map((el) => el.tagName)).toEqual(["BUTTON"]);
    expect(marked()[0]!.getAttribute("aria-expanded")).toBe("false");
    const panel = await open(view);
    await waitFor(() => expect(marked()).toHaveLength(2));
    expect(marked()[1]).toBe(panel);
    expect(marked()[0]!.getAttribute("aria-expanded")).toBe("true");
    expect(panel.getAttribute("role")).toBe("dialog");
    expect(view.container.querySelectorAll("[data-spec]")).toHaveLength(2);
  });

  it("stops counting a held turn once its approval leaves the queue", async () => {
    world.waiting = [{ trace_id: "t1", status: "needs_approval", raw_prompt: "Delete everything",
                       conversation_id: "c1" }];
    const stale = await mount();
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/approvals"));
    for (let i = 0; i < 5; i++) await act(async () => { await Promise.resolve(); });
    expect(stateOf(stale), "a turn whose card left the queue holds nothing").toBe("rest");
    expect(within(await open(stale)).getByTestId("tray-counts").textContent).toBe("0 running");
    cleanup();
    world.approvals = [{ id: 7, trace_id: "t1" }];
    const live = await mount();
    await says(live, "1 needs you");
  });

  it("link a held row to the card", async () => {    world.waiting = [{ trace_id: "t1", raw_prompt: "railway folder", conversation_id: "c 1" }];
    const view = await mount();
    await says(view, "1 needs you");
    await open(view);
    const link = screen.getByRole("link", { name: "held for your tap — open the card" });
    expect(link.getAttribute("href")).toBe("/chat/c%201");
  });

  it("link a held job to Activity and a held child to the chat its card is drawn in", async () => {
    world.running = [{ trace_id: "t2", raw_prompt: "draft", conversation_id: "c2" }];
    world.children = { t2: [node("k1", "needs_approval", "reader")] };
    world.history = [{ id: 7, job: "mail sync", status: "needs_approval", trace_id: null }];
    const view = await mount();
    await says(view, "2 needs you");
    await open(view);
    const links = screen.getAllByRole("link", { name: /open the card/ });
    expect(links.map((l) => l.getAttribute("href")).sort()).toEqual(["/activity", "/chat/c2"]);
  });

  it("links a held child with no session to Activity", async () => {
    world.running = [{ trace_id: "t3", raw_prompt: "draft" }];
    world.children = { t3: [node("k2", "needs_approval", "reader")] };
    const view = await mount();
    await says(view, "1 needs you");
    await open(view);
    expect(screen.getByRole("link", { name: /open the card/ }).getAttribute("href")).toBe("/activity");
  });

  it("draws the phone button at rest with no rows, thinking when one runs, waiting when a card waits", async () => {
    const phone = (v: { container: HTMLElement }) =>
      v.container.querySelector('button[aria-label^="OpenAssist"] [data-state]')!.getAttribute("data-state");
    const view = await mount();
    expect(phone(view), "rest draws the button too").toBe("rest");
    cleanup();
    world.running = [{ trace_id: "t1", raw_prompt: "a" }];
    const busy = await mount();
    await waitFor(() => expect(phone(busy)).toBe("thinking"));
    cleanup();
    world.running = [];
    world.waiting = [{ trace_id: "t2", raw_prompt: "b", status: "needs_approval" }];
    world.approvals = [{ id: 4, trace_id: "t2" }];
    render(<MemoryRouter><NeedsYouProvider><Tray /></NeedsYouProvider></MemoryRouter>);
    await waitFor(() => expect(document.querySelector('button[aria-label^="OpenAssist"] [data-state]')!.getAttribute("data-state")).toBe("waiting"));
  });
});

describe("Stop", () => {
  it("cancels the run of the row it is on and no other (the wall)", async () => {
    world.running = [{ trace_id: "t1", raw_prompt: "first" }, { trace_id: "t2", raw_prompt: "second" }];
    const view = await mount();
    await says(view, "2 running");
    await open(view);
    fireEvent.click(screen.getByRole("button", { name: "Stop second" }));
    expect(cancels()).toEqual([["/runs/t2/cancel", { method: "POST" }]]);
    expect((screen.getByRole("button", { name: "Stop second" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Stop first" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("reaches a job's own run, and a job with no run offers none", async () => {
    world.history = [
      { id: 1, job: "mail sync", status: "running", trace_id: "j1" },
      { id: 2, job: "curation", status: "running", trace_id: null },
    ];
    const view = await mount();
    await says(view, "2 running");
    await open(view);
    expect(screen.queryByRole("button", { name: "Stop curation" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Stop mail sync" }));
    expect(cancels()).toEqual([["/runs/j1/cancel", { method: "POST" }]]);
  });

  it("goes through the turn store for a turn this tab is running, for that session only", async () => {
    world.running = [{ trace_id: "t1", raw_prompt: "first", conversation_id: "c1" },
                     { trace_id: "t2", raw_prompt: "second", conversation_id: "c2" }];
    mocks.busy.add("c1");
    mocks.busy.add("c2");
    const view = await mount();
    await says(view, "2 running");
    await open(view);
    fireEvent.click(screen.getByRole("button", { name: "Stop second" }));
    expect(mocks.stop.mock.calls).toEqual([["c2"]]);
    expect(cancels()).toEqual([]);
  });

  it("says so on the row when the cancel is refused, and offers Stop again", async () => {
    world.running = [{ trace_id: "t1", raw_prompt: "first" }];
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) =>
      path.endsWith("/cancel") ? Promise.reject(new Error("no")) : base(path, init));
    const view = await mount();
    await says(view, "1 running");
    await open(view);
    fireEvent.click(screen.getByRole("button", { name: "Stop first" }));
    expect(await screen.findByText("the stop did not land")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Stop first" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("leaves a held row's card reachable while the cancel is still on its way", async () => {
    world.waiting = [{ trace_id: "t1", raw_prompt: "railway", conversation_id: "c1" }];
    let land: () => void = () => {};
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) =>
      path.endsWith("/cancel") ? new Promise<void>((done) => { land = done; }) : base(path, init));
    const view = await mount();
    await says(view, "1 needs you");
    await open(view);
    fireEvent.click(screen.getByRole("button", { name: "Stop railway" }));
    expect(screen.getByRole("link", { name: /open the card/ }).getAttribute("href")).toBe("/chat/c1");
    land();
  });
});

describe("a child task's row (chat.child)", () => {
  const child = (view: { container: HTMLElement }) =>
    Array.from(document.querySelectorAll('[data-spec="chat.child"]')) as HTMLElement[];

  it("is marked as the page's child region, says it read web or connector text only when it read some", async () => {
    world.running = [{ trace_id: "t2", raw_prompt: "draft the reply" }];
    world.children = { t2: [{ ...node("k1", "running", "reader: weather.gov"), outside: true },
                            node("k2", "running", "writer")] };
    const view = await mount();
    await says(view, "3 running");
    await open(view);
    const rows = child(view);
    expect(rows.map((r) => r.querySelector("b")?.textContent)).toEqual(["reader: weather.gov", "writer"]);
    expect(rows[0]!.textContent).toContain("read web or connector text");
    expect(rows[1]!.textContent).not.toContain("read web or connector text");
    expect(rows.every((r) => r.textContent!.includes("child task"))).toBe(true);
    expect(rows.every((r) => !r.hasAttribute("data-ended"))).toBe(true);
  });

  it("is dimmed once it has ended, and keeps its read-text mark", async () => {
    world.running = [{ trace_id: "t2", raw_prompt: "draft the reply" }];
    world.children = { t2: [{ ...node("k1", "running", "reader"), outside: true }] };
    const view = await mount();
    await says(view, "2 running");
    world.children = {};
    world.running = [];
    world.ok = [{ trace_id: "k1" }, { trace_id: "t2" }];
    mocks.revision.runs = "2";
    view.rerender(page("/memory"));
    await atRest(view);
    await open(view);
    await waitFor(() => expect(child(view).length).toBe(1));
    expect(child(view)[0]!.hasAttribute("data-ended")).toBe(true);
    expect(child(view)[0]!.textContent).toContain("read web or connector text");
  });
});

describe("Done", () => {
  it("keeps a run the stream reported finished, with a check and no Stop", async () => {
    world.running = [{ trace_id: "t1", raw_prompt: "draft the reply" }];
    const view = await mount();
    await says(view, "1 running");
    world.running = [];
    world.ok = [{ trace_id: "t1" }];
    mocks.revision.runs = "2";
    view.rerender(page("/memory"));
    await atRest(view);
    const panel = await open(view);
    await waitFor(() => expect(panel.querySelector("li.tray-g")?.textContent).toBe("Done 1"));
    expect(within(panel).getByText("1 item")).toBeTruthy();
    expect(within(panel).queryByRole("button", { name: /^Stop/ })).toBeNull();
    expect(panel.querySelector("li svg path[d='M4.5 12.8 9.6 18 19.5 6.5']")).toBeTruthy();
  });

  it("drops a run that ended any other way", async () => {
    world.running = [{ trace_id: "t1", raw_prompt: "draft the reply" }];
    const view = await mount();
    await says(view, "1 running");
    world.running = [];
    mocks.revision.runs = "2";
    view.rerender(page("/memory"));
    await atRest(view);
    const panel = await open(view);
    expect(within(panel).getByText("Nothing is running.")).toBeTruthy();
  });
});

describe("the keys", () => {
  it("⌘J toggles the panel and Escape closes it", async () => {
    const view = await mount();
    expect(screen.queryByRole("dialog", { name: "Now" })).toBeNull();
    fireEvent.keyDown(window, { key: "j", metaKey: true });
    await screen.findByRole("dialog", { name: "Now" });
    expect(pill(view).getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Now" })).toBeNull());
    fireEvent.keyDown(window, { key: "j", ctrlKey: true });
    await screen.findByRole("dialog", { name: "Now" });
    fireEvent.keyDown(window, { key: "j", metaKey: true });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Now" })).toBeNull());
  });

  it("opens from the phone's button too", async () => {
    world.running = [{ trace_id: "t1", raw_prompt: "a" }];
    await mount();
    fireEvent.click((await screen.findByTestId("tray-phone-line")).closest("button")!);
    await screen.findByRole("dialog", { name: "Now" });
  });
});

describe("the phone's tray button", () => {
  it("is portalled into the top bar's mount, so it costs the page no row of its own", async () => {
    const mount = document.body.appendChild(document.createElement("div"));
    mount.id = "tray-bar-mount";
    world.running = [{ trace_id: "t1", raw_prompt: "a" }];
    render(<MemoryRouter><Tray /></MemoryRouter>);
    await waitFor(() => expect(within(mount).getByRole("button", { name: /^OpenAssist: thinking, Working on: a/ })).toBeTruthy());
    mount.remove();
  });

  it("is the mark and the line, in a box of 44 px that the bar may give half its width to", async () => {
    const mount = document.body.appendChild(document.createElement("div"));
    mount.id = "tray-bar-mount";
    world.running = [{ trace_id: "t1", raw_prompt: "a" }];
    const view = render(<MemoryRouter><Tray /></MemoryRouter>);
    await waitFor(() => expect(within(mount).getByTestId("tray-phone-line").textContent).toBe("Working on: a"));
    const button = within(mount).getByRole("button", { name: "OpenAssist: thinking, Working on: a" });
    expect(button.className).toContain("h-11");
    expect(button.className).toContain("min-w-11");
    expect(button.querySelector("svg")!.getAttribute("width")).toBe("16");
    expect(within(mount).getByTestId("tray-phone-line").className, "one line, cut with an ellipsis").toContain("truncate");
    view.unmount();
    mount.remove();
  });
});

describe("the pill when a message is sent here", () => {
  it("says 1 running as soon as this tab opens the turn, before the run list has been read again", async () => {
    const view = await mount("/memory");
    expect(stateOf(view), "nothing runs yet").toBe("rest");
    mocks.open = 1;
    act(() => { for (const fn of [...mocks.watchers]) fn(); });
    await says(view, "1 running");
    mocks.open = 0;
    act(() => { for (const fn of [...mocks.watchers]) fn(); });
    await waitFor(() => expect(within(screen.getByRole("dialog", { name: "Now" })).getByTestId("tray-counts").textContent).toBe("0 running"), { timeout: 4000 });
  });

  it("never counts fewer than the run list does", async () => {
    world.running = [{ trace_id: "t1", raw_prompt: "a" }, { trace_id: "t2", raw_prompt: "b" }];
    mocks.open = 1;
    const view = await mount("/memory");
    await says(view, "2 running");
    mocks.open = 0;
  });
});

describe("the pill after a reply", () => {
  it("clears \"running\" when this tab's last turn ends, without waiting for the stream to say the run moved", async () => {
    world.running = [{ trace_id: "t-chat", raw_prompt: "hi", conversation_id: "s1" }];
    mocks.open = 1;
    const view = await mount("/memory");
    await says(view, "1 running");
    world.running = [];
    mocks.open = 0;
    act(() => { for (const fn of [...mocks.watchers]) fn(); });
    await atRest(view);
  });

  it("clears \"running\" the moment this tab reads the run's end, though the run list still calls it running", async () => {
    world.running = [{ trace_id: "t-ended", raw_prompt: "summarise the logs", conversation_id: "s1" }];
    const view = await mount("/memory");
    await says(view, "1 running");
    act(() => markRunSettled("t-ended"));
    await atRest(view);
  });

  it("clears \"running\" when the run's own row is written a moment after the reply ended, not only when it raced the first re-read", async () => {
    world.running = [{ trace_id: "t-task", raw_prompt: "every weekday tell me a fact", conversation_id: "s1" }];
    mocks.open = 1;
    const view = await mount("/memory");
    await says(view, "1 running");
    mocks.open = 0;
    act(() => { for (const fn of [...mocks.watchers]) fn(); });
    // The first re-read still finds the row: the turn's tail (the task it filed) writes it later.
    await new Promise((done) => setTimeout(done, 700));
    await says(view, "1 running");
    world.running = [];
    await atRest(view);
  });
});

describe("layer two: the line, this turn's steps and the way to a card", () => {
  const call = (span: string, over: Record<string, unknown>) => ({ kind: "tool_call", tool: "web_fetch", span_id: span, ...over });
  const turn = (over: Record<string, unknown> = {}) => ({
    key: 1, traceId: "t1", session: "c1", prompt: "Look up the school run\nand tell me", state: "running", startedMs: Date.now(), tookMs: 0,
    steps: [call("s1", { outcome: "ran", allowed: 1, input_summary: "example.com/school" }), call("s2", { outcome: "refused", tool: "mcp__mail__send_message", allowed: 0, status: "error" }),
            call("s3", { tool: "mcp__mail__draft_message", outcome: "held", status: "needs_approval" }), call("s4", { tool: "bash", outcome: "failed", status: "error", exit: 1 })],
    ...over,
  });
  const frame = (name: string, payload: Record<string, unknown> = {}) => feed({ on: "frame", name, payload: { trace_id: "t1", ...payload } });

  it("shows the line whole and this turn's steps, each with the gate's word, each a link to the run's trace at that step", async () => {
    mocks.turns = [turn()];
    const view = await mount("/memory");
    act(() => frame("accepted", { message_id: 3 }));
    const panel = await open(view);
    expect(within(panel).getByTestId("tray-now").textContent).toBe("Got it");
    const steps = within(panel).getAllByTestId("tray-step");
    expect(steps.map((li) => li.querySelector("span.truncate")?.textContent)).toEqual(
      ["Reading a web page — example.com/school", "send_message", "draft_message", "Running a command"]);
    expect(steps.map((li) => li.querySelector("a")!.firstElementChild!.textContent)).toEqual(["Allowed", "Refused", "Asked you", "Failed"]);
    expect(steps.map((li) => li.querySelector("a")!.getAttribute("href"))).toEqual(
      ["s1", "s2", "s3", "s4"].map((span) => `/chat/run/t1?span=${span}`));
    expect(within(panel).getByText("This turn").textContent).toBe("This turn 4");
  });

  it("falls back to this tab's last finished turn for ten minutes, and then to none", async () => {
    mocks.turns = [turn({ state: "done", startedMs: Date.now() - 60_000, tookMs: 4_000 })];
    const view = await mount("/memory");
    expect(within(await open(view)).getAllByTestId("tray-step")).toHaveLength(4);
    cleanup();
    mocks.turns = [turn({ state: "done", startedMs: Date.now() - 11 * 60_000, tookMs: 4_000 })];
    const later = await mount("/memory");
    expect(within(await open(later)).queryByTestId("tray-step")).toBeNull();
  });

  it("reads the steps of a run it holds no frames for from the run's trace", async () => {
    world.running = [{ trace_id: "t9", raw_prompt: "sort the receipts" }];
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/runs/t9/trace"
      ? Promise.resolve({ steps: [call("k1", { outcome: "ran", tool: "web_search", allowed: 1, input_summary: "receipts" })] }) : base(path, init)));
    const view = await mount("/memory");
    const panel = await open(view);
    await waitFor(() => expect(within(panel).getByTestId("tray-now").textContent).toBe("Working on: sort the receipts"));
    const [step] = await within(panel).findAllByTestId("tray-step");
    expect(step!.querySelector("a")!.getAttribute("href")).toBe("/chat/run/t9?span=k1");
  });

  it("says what it waits for and links the card, and draws no way to answer it", async () => {
    mocks.turns = [turn()];
    world.waiting = [{ trace_id: "t1", raw_prompt: "Look up the school run", conversation_id: "c1", status: "needs_approval" }];
    world.approvals = [{ id: 4, trace_id: "t1", sentence: "Send the report to Mara" }];
    const view = render(<MemoryRouter initialEntries={["/memory"]}><NeedsYouProvider><Tray /></NeedsYouProvider></MemoryRouter>);
    act(() => frame("done", { status: "needs_approval" }));
    await waitFor(() => expect(stateOf(view)).toBe("waiting"));
    const panel = await open(view);
    await waitFor(() => expect(within(panel).getByTestId("tray-now").textContent).toBe("Waiting for you: Send the report to Mara"));
    const link = within(panel).getAllByRole("link", { name: "Open the card" })[0]!;
    expect(link.getAttribute("href")).toBe("/chat/c1");
    expect(within(panel).queryByRole("button", { name: /allow|deny|approve|reject/i })).toBeNull();
    expect(pill(view).getAttribute("aria-label")).toBe("OpenAssist: waiting for you, Waiting for you: Send the report to Mara");
  });

  it("draws a tool name with markup as text", async () => {
    mocks.turns = [turn({ steps: [call("s1", { outcome: "ran", tool: "mcp__x__<img src=x onerror=alert(1)>", allowed: 1 })] })];
    const view = await mount("/memory");
    act(() => frame("accepted", { message_id: 3 }));
    const panel = await open(view);
    expect(panel.querySelector("img")).toBeNull();
    expect(within(panel).getByTestId("tray-step").textContent).toContain("<img src=x onerror=alert(1)>");
  });

  it("is named by its state and its line, and the pill says them in words and not numbers", async () => {
    mocks.turns = [turn()];
    const view = await mount("/memory");
    act(() => frame("accepted", { message_id: 3 }));
    expect(pill(view).getAttribute("aria-label")).toBe("OpenAssist: heard you, Got it");
    expect(pill(view).textContent).toContain("Got it");
  });
});
