/* The Overview page (`/overview`): one read, drawn as a header line, a map, a timeline and, when quiet, the Today line. What this file holds is what the page adds to the read: nothing is
 * drawn that the read did not carry, at most four blocks stand on the screen, a press on a mark opens it and moves nothing, an answer to a held call puts the page back on now, and
 * every field of the one panel names where it was read from. */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
/** The revision the page reads again on: a test moves it and renders again, the way the stream does. */
const rev = vi.hoisted(() => ({ n: 0 }));

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => String(rev.n) }));
vi.mock("../src/surfaces/overview/scale", async (real) => ({ ...(await real<Record<string, unknown>>()), SETTLE_MS: 30 }));

import type { OverviewLive } from "../src/contract/wire";
import { act } from "@testing-library/react";
import { dropHolds, setHoldMs, undoHold } from "../src/kernel/lib/decidehold";
import Overview from "../src/surfaces/overview/Overview";
import { HOUR, MIN, NOW, bare, busy, card, idle, multi, pending, recorded, resetIds, run, span } from "./overview-fixtures";

let world: { reads: OverviewLive[]; asked: string[]; failing: string | null; trace: OverviewLive; cards: Record<string, unknown>[] | null };
/** `cards` is what `GET /approvals` lists: the shell's one number counts it, and by default it is the cards the Overview names. */
let seq = 0;
function serve(held: OverviewLive[], trace: OverviewLive = recorded(NOW), cards: Record<string, unknown>[] | null = null) {
  /* A card's decision is kept for the page's life, by its id: each test's cards are numbered apart, so one test's answer is not another's. */
  seq += 1;
  const reads = held.map((r) => ({ ...r, needs: r.needs.map((c) => ({ ...c, id: c.id + seq * 1000 })) }));
  world = { reads, asked: [], failing: null, trace, cards };
  mocks.api.mockImplementation((path: string) => {
    world.asked.push(path);
    if (world.failing) return Promise.reject(new Error(world.failing));
    if (path.startsWith("/overview/live?trace=")) return Promise.resolve(world.trace);
    if (path === "/approvals?state=pending") return Promise.resolve(pending(world.reads[0] ?? bare()));
    if (path === "/approvals") return Promise.resolve(world.cards ?? pending(world.reads[0] ?? bare()));
    if (path === "/approvals?state=paused" || path === "/waiting/plans" || path === "/plugins") return Promise.resolve([]);
    if (path === "/parked") return Promise.resolve({ readable: true, cards: [] });
    if (path.startsWith("/approvals/")) return Promise.resolve({ decided: true, resumed: true, status: "running" });
    return Promise.resolve(world.reads.length > 1 ? world.reads.shift() : world.reads[0]);
  });
}
const Where = () => <output data-testid="where">{useLocation().pathname + useLocation().search}</output>;
const page = (at = "/overview") => render(<MemoryRouter initialEntries={[at]}><Overview /><Where /></MemoryRouter>);
const blocks = () => [...document.querySelectorAll("[data-block]")].map((el) => el.getAttribute("data-block"));
const panel = () => screen.getByTestId("panel");
const press = (name: RegExp | string) => fireEvent.click(screen.getAllByRole("button", { name })[0]!);

beforeEach(() => { rev.n = 0; resetIds(); });
afterEach(() => { cleanup(); mocks.api.mockReset(); vi.unstubAllGlobals(); });

describe("the header line", () => {
  it("says what the machine is doing in one sentence: runs working, and what needs you", async () => {
    serve([multi(NOW)]);
    page();
    expect((await screen.findByTestId("status")).textContent).toBe("4 runs working · 1 needs you");
    expect(screen.getByTestId("live-dot").getAttribute("data-dot")).toBe("wait");
  });

  it("says All quiet with the last run and the next, and draws no chip, when nothing runs and nothing waits", async () => {
    serve([idle(NOW)]);
    page();
    const text = (await screen.findByTestId("status")).textContent!;
    expect(text).toMatch(/^All quiet · last run .+, next .+/);
    expect(screen.queryByRole("group", { name: "Needs you" })).toBeNull();
    expect(screen.getByTestId("live-dot").getAttribute("data-dot")).toBe("quiet");
  });

  it("says nothing has run yet for a machine that has not, and offers the way to ask", async () => {
    serve([bare(NOW)]);
    page();
    expect((await screen.findByTestId("status")).textContent).toBe("All quiet · nothing has run yet");
    expect(screen.getByRole("link", { name: "Ask something" }).getAttribute("href")).toBe("/chat");
  });
});

describe("the four blocks", () => {
  it.each([["idle", idle], ["multi", multi], ["busy", busy]] as const)("%s: never more than four stand on the screen, and the chip and the Today line never together", async (_name, make) => {
    serve([make(NOW)]);
    page();
    await screen.findByTestId("map");
    const got = blocks();
    expect(got.length).toBeLessThanOrEqual(4);
    expect(got.includes("need") && got.includes("today")).toBe(false);
    expect(got).toContain("header");
    expect(got).toContain("map");
    expect(got).toContain("timeline");
  });

  it("holds when a panel and the legend are closed: opening the panel is a fifth thing only because it was asked for", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    expect(panel().getAttribute("data-open")).toBe("false");
  });
});

describe("the idle map", () => {
  it("draws the day's marks dim on the shut walls, a refusal among them, and opens the report from the Today line", async () => {
    serve([idle(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    expect(map.getAttribute("data-quiet")).toBe("true");
    expect(within(map).getByRole("button", { name: /web_fetch · refused/ })).toBeTruthy();
    expect(within(map).getAllByRole("button", { name: /· allowed/ }).length).toBeGreaterThanOrEqual(3);
    expect(screen.getByTestId("today-line").textContent).toBe("Today: 9 runs · 1 refused · 3 hosts reached · $0.41");
    fireEvent.click(screen.getByTestId("today-line"));
    expect(screen.getByTestId("panel-title").textContent).toBe("What crossed the walls");
    expect(within(panel()).getByText("gmail.googleapis.com")).toBeTruthy();
  });

  it("hides the provider box until a model call has run, and folds the rooms nothing touched into one line", async () => {
    serve([idle(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    expect(within(map).queryByRole("button", { name: /Model provider/ })).toBeNull();
    expect(within(map).getByRole("button", { name: /Show/ }).textContent).toMatch(/\+\d+ stopped/);
  });
});

describe("the busy map", () => {
  it("draws rooms, hosts and Keys with the model chain, the runs with their readers, and a dot waiting at the Sentinel for the call in flight", async () => {
    serve([multi(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    expect(within(map).getByRole("button", { name: /^GitHub, busy/ })).toBeTruthy();
    expect(within(map).getByRole("button", { name: /Keys, hostd.*FreeLLMAPI → Claude → Ollama/ })).toBeTruthy();
    expect(within(map).getByRole("button", { name: /Reader Finance reader, running/ })).toBeTruthy();
    expect(within(map).getByRole("button", { name: /Is VM 101 stuck\? Restart it if so\., waiting on you/ })).toBeTruthy();
    expect(map.querySelectorAll("[data-flight=deciding]")).toHaveLength(1);
    expect(map.querySelectorAll("[data-flight=held]")).toHaveLength(1);
    expect(map.querySelectorAll("[data-flight=model]").length).toBeGreaterThanOrEqual(1);
    expect(within(map).getByRole("button", { name: /Model provider: FreeLLMAPI/ })).toBeTruthy();
  });

  it("folds twelve rooms by group, so no more than eight rows stand, and every room is still one press away", async () => {
    serve([busy(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    const rows = [...map.querySelectorAll("[data-node^='room:']")];
    expect(rows.length).toBeLessThanOrEqual(8);
    const groups = rows.filter((r) => r.getAttribute("data-node")!.startsWith("room:group:"));
    expect(groups.length).toBeGreaterThanOrEqual(1);
    fireEvent.click(groups[0]!);
    expect(screen.getByTestId("panel-kind").textContent).toBe("folded rooms");
    expect(within(panel()).getAllByRole("button").length).toBeGreaterThanOrEqual(3);
  });

  it("opens the rooms nothing touched when the fold line is pressed", async () => {
    serve([idle(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    const before = map.querySelectorAll("[data-node^='room:']").length;
    fireEvent.click(within(map).getByRole("button", { name: /Show/ }));
    expect(map.querySelectorAll("[data-node^='room:']").length).toBeGreaterThan(before);
  });
});

describe("the timeline", () => {
  it("draws a lane for each run to four, and the rest as +n lanes", async () => {
    serve([busy(NOW)]);
    page();
    const strip = await screen.findByLabelText("Timeline", { selector: "section" });
    expect(strip.querySelectorAll("[data-lane]")).toHaveLength(4);
    expect(within(strip).getByRole("button", { name: /\+2 lanes/ })).toBeTruthy();
    fireEvent.click(within(strip).getByRole("button", { name: /\+2 lanes/ }));
    expect(strip.querySelectorAll("[data-lane]")).toHaveLength(6);
  });

  it("draws the real waits as amber bands, the open one without a figure and the answered ones with how long they waited", async () => {
    serve([multi(NOW)]);
    page();
    const strip = await screen.findByLabelText("Timeline", { selector: "section" });
    fireEvent.click(within(strip).getByRole("button", { name: /\+1 lane/ }));
    const bands = [...strip.querySelectorAll("[data-mark=band]")];
    expect(bands.some((b) => b.getAttribute("data-open") === "true")).toBe(true);
    expect(within(strip).getByText("waited 6.2 s")).toBeTruthy();
  });

  it("draws a reader's calls inside the parent's lane at half height, and not as a lane of its own", async () => {
    serve([multi(NOW)]);
    page();
    const strip = await screen.findByLabelText("Timeline", { selector: "section" });
    fireEvent.click(within(strip).getByRole("button", { name: /\+1 lane/ }));
    expect(strip.querySelector("[data-lane=r1a]")).toBeNull();
    const lane = strip.querySelector("[data-lane=r1]")!;
    const marks = [...lane.querySelectorAll("[data-mark=tool]")] as HTMLElement[];
    expect(marks.some((m) => m.style.height === "2px" || m.style.height === "3px")).toBe(true);
    expect(marks.some((m) => m.style.height === "2px")).toBe(true);
  });

  it("says how many runs were earlier today, from the day's own count and not the last 24 hours', and opens those runs, each a way to replay it", async () => {
    serve([multi(NOW)]);                     // 18 runs in the last 24 hours, 12 since midnight, 5 on the strip
    page();
    fireEvent.click(await screen.findByRole("button", { name: /earlier · 7 runs/ }));
    expect(screen.getByTestId("panel-title").textContent).toBe("Earlier today");
    expect(within(panel()).getAllByRole("button", { name: /^Earlier run \d/ })).toHaveLength(7);
    fireEvent.click(within(panel()).getByRole("button", { name: /^Earlier run 3/ }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/overview?trace=e3"));
  });

  it("opens the report of what crossed the walls from the earlier runs, so it is still one press away while the Today line is gone", async () => {
    serve([multi(NOW)]);
    page();
    fireEvent.click(await screen.findByRole("button", { name: /earlier · 7 runs/ }));
    fireEvent.click(within(panel()).getByRole("button", { name: /What crossed the walls/ }));
    expect(screen.getByTestId("panel-title").textContent).toBe("What crossed the walls");
  });

  it("says nothing is earlier when the runs of the last 24 hours were all yesterday evening's", async () => {
    const m = multi(NOW);
    serve([{ ...m, facts: { ...m.facts, runs: 40, today: { ...m.facts.today, runs: 5 } } }]);
    page();
    await screen.findByTestId("map");
    expect(screen.queryByRole("button", { name: /earlier ·/ })).toBeNull();
  });
});

describe("a press", () => {
  it("on a mark opens it and leaves the page exactly where it was: the address, the playhead and the header", async () => {
    serve([multi(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    const where = screen.getByTestId("where").textContent;
    fireEvent.click(within(map).getAllByRole("button", { name: /search_threads · allowed/ })[0]!);
    expect(panel().getAttribute("data-open")).toBe("true");
    expect(screen.getByTestId("where").textContent).toBe(where);
    expect(screen.queryByTestId("playhead")).toBeNull();
    expect(screen.getByTestId("status").textContent).not.toContain("Replaying");
    const strip = screen.getByLabelText("Timeline", { selector: "section" });
    fireEvent.click(within(strip).getAllByRole("button", { name: /· allowed/ })[0]!);
    expect(screen.getByTestId("where").textContent).toBe(where);
    expect(screen.queryByTestId("playhead")).toBeNull();
  });

  it("closes the panel with Escape and with its button", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    press(/^GitHub/);
    expect(panel().getAttribute("data-open")).toBe("true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(panel().getAttribute("data-open")).toBe("false");
    press(/^GitHub/);
    fireEvent.click(screen.getByRole("button", { name: "Close details" }));
    expect(panel().getAttribute("data-open")).toBe("false");
  });
});

describe("the playhead", () => {
  it("moves with the arrow keys, says the page is replaying and how far behind, and the one button takes it back to live", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    fireEvent.keyDown(screen.getByRole("slider"), { key: "ArrowLeft" });
    expect(screen.getByTestId("status").textContent).toMatch(/^Replaying .+ · \d+ runs? working/);
    expect(screen.getByTestId("playhead")).toBeTruthy();
    expect(screen.getByTestId("tl-clock").textContent).toMatch(/behind live/);
    fireEvent.click(screen.getByTestId("go-live"));
    expect(screen.getByTestId("status").textContent).toBe("4 runs working · 1 needs you");
    expect(screen.queryByTestId("playhead")).toBeNull();
  });

  it("is put back on live by an answer to a held call, so the answer is about now", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    fireEvent.keyDown(screen.getByRole("slider"), { key: "ArrowLeft" });
    expect(screen.getByTestId("status").textContent).toContain("Replaying");
    fireEvent.click(await within(await screen.findByRole("group", { name: "Needs you" })).findByRole("button", { name: "Don't allow" }));
    await waitFor(() => expect(screen.getByTestId("status").textContent).not.toContain("Replaying"));
    expect(screen.queryByTestId("playhead")).toBeNull();
  });

  it("leaves the red mark on the Sentinel once a held call is refused, among more than a wall keeps", async () => {
    const m = multi(NOW);
    const refused = span({ trace_id: "r3", span_id: "held-vm", ts: NOW - 1000, tool: "mcp__homelab__restart_vm", origin: "homelab", verdict: "denied", status: "denied", sentinel_at: NOW - 30_000, latency_ms: 0 });
    const many = Array.from({ length: 7 }, (_, i) => span({ trace_id: "r3", ts: NOW - 500 + i, tool: "mcp__homelab__list_vms", origin: "homelab", sentinel_at: NOW - 500 + i, latency_ms: 0 }));
    serve([{ ...m, needs: [], spans: [...m.spans.filter((s) => s.span_id !== "held-vm"), refused, ...many] }]);
    page();
    const map = await screen.findByTestId("map");
    const kinds = [...map.querySelectorAll("[data-node^='mark:'] [data-kind]")].map((r) => r.getAttribute("data-kind"));
    expect(kinds).toContain("denied");
    expect(within(map).getAllByRole("button", { name: /restart_vm · refused/ })).toHaveLength(1);
  });
});

describe("the chip", () => {
  const chipOf = async () => screen.findByRole("group", { name: "Needs you" });

  it("is on the title line: one ask says its words, its exact call with the arguments, and has Allow once and Deny on the chip itself", async () => {
    serve([multi(NOW)]);
    page();
    const chip = await chipOf();
    expect(chip.textContent).toMatch(/Restart VM 101 \(web-app\) on node1\./);
    expect(chip.textContent).toMatch(/waiting \d+ s/);
    expect(await within(chip).findByTestId("approval-action")).toBeTruthy();
    expect(within(chip).getByTestId("approval-action").textContent).toBe('mcp__homelab__restart_vm(vmid=101, node="node1")');
    expect(within(chip).getByRole("button", { name: "Allow once" })).toBeTruthy();
    expect(within(chip).getByRole("button", { name: "Don't allow" })).toBeTruthy();
    expect(screen.queryByTestId("need-card")).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).parentElement!.contains(chip)).toBe(true);
  });

  it("opens to the whole card for the scopes and the reason", async () => {
    serve([multi(NOW)]);
    page();
    const chip = await chipOf();
    await within(chip).findByTestId("approval-action");
    fireEvent.click(within(chip).getByTestId("need-toggle"));
    const whole = await screen.findByTestId("need-card");
    expect(await within(whole).findByRole("button", { name: /Allow for this task/ })).toBeTruthy();
  });

  it("counts several and lists one compact row each, kept to about 240 px and scrolling inside itself", async () => {
    serve([busy(NOW)]);
    page();
    const chip = await chipOf();
    expect(chip.textContent).toContain("+2 more");
    expect(chip.textContent).not.toMatch(/\d+ needs? you/);
    fireEvent.click(within(chip).getByTestId("need-toggle"));
    const list = await screen.findByTestId("need-card");
    const asks = await within(list).findAllByTestId(/^ask-/);
    expect(asks).toHaveLength(3);
    for (const row of asks) {
      expect(within(row).getByRole("button", { name: "Allow once" })).toBeTruthy();
      expect(within(row).getByRole("button", { name: "Don't allow" })).toBeTruthy();
    }
    expect(list.className).toContain("max-h-60");
    expect(list.className).toContain("overflow-y-auto");
    expect(within(list).getAllByTestId("approval-action")[1]!.textContent).toBe('web_fetch(url="https://www.example.com/cost-of-living?income=••••")');
  });

  it("closes after the last decision and leaves no strip behind", async () => {
    setHoldMs(60_000);
    try {
      serve([busy(NOW)]);
      page();
      fireEvent.click(within(await chipOf()).getByTestId("need-toggle"));
      const list = await screen.findByTestId("need-card");
      for (const row of await within(list).findAllByTestId(/^ask-/)) fireEvent.click(within(row).getByRole("button", { name: "Don't allow" }));
      await waitFor(() => expect(screen.queryByRole("group", { name: "Needs you" })).toBeNull());
      expect(screen.queryByTestId("need-card")).toBeNull();
      expect(document.body.textContent).not.toMatch(/denied · /);
    } finally { dropHolds(); setHoldMs(0); }
  });

  it("gives an install, a mail and a private-data call their own card, since a line is not how they are read", async () => {
    const m = multi(NOW);
    serve([{ ...m, needs: [card(9, { tool: "plugin", plugin: "gmail", rule: "PLUGIN:install", kind: "plugin_install", sentence: "Install Gmail" })] }]);
    page();
    const chip = await chipOf();
    fireEvent.click(within(chip).getByTestId("need-toggle"));
    expect((await screen.findByRole("link", { name: "Review the install" })).getAttribute("href")).toMatch(/^\/plugins\/install\/\d+$/);
    expect(within(chip).queryByRole("button", { name: "Allow once" })).toBeNull();
  });

  describe("a call longer than its line, as measured", () => {
    beforeEach(() => {
      Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get: () => 40 });
      Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 20 });
    });
    afterEach(() => {
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientHeight;
    });

    it("offers no Allow once on the chip, and Details opens the full card, whose box scrolls", async () => {
      serve([multi(NOW)]);
      page();
      const chip = await chipOf();
      expect(await within(chip).findByTestId("approval-cramped")).toBeTruthy();
      expect(within(chip).queryByRole("button", { name: "Allow once" })).toBeNull();
      fireEvent.click(within(chip).getByTestId("need-toggle"));
      const whole = await screen.findByTestId("need-card");
      expect(await within(whole).findByRole("button", { name: /Allow for this task/ })).toBeTruthy();
      expect(within(whole).getByRole("button", { name: /^Allow once/ })).toBeTruthy();
      expect(within(whole).getByTestId("approval-continues"), "the full card's box scrolls, and says to read it to its end").toBeTruthy();
    });

    it("gives each row of the list its full card in place of a line it cannot show", async () => {
      serve([busy(NOW)]);
      page();
      fireEvent.click(within(await chipOf()).getByTestId("need-toggle"));
      const list = await screen.findByTestId("need-card");
      const asks = await within(list).findAllByTestId(/^ask-/);
      expect(asks).toHaveLength(3);
      for (const row of asks) {
        expect(within(row).queryByTestId("approval-cramped")).toBeNull();
        expect(within(row).getByRole("button", { name: /Allow for this task/ })).toBeTruthy();
      }
    });
  });

  it("is drawn for a card the read says waits and for no other", async () => {
    serve([{ ...multi(NOW), needs: [] }]);
    page();
    await screen.findByTestId("map");
    expect(screen.queryByRole("group", { name: "Needs you" })).toBeNull();
  });

  it("says the number the rail's badge and the tray's pill say, and where the rest are when the held calls are fewer", async () => {
    const m = multi(NOW);
    serve([{ ...m, needs: [] }], undefined, [{ id: 1 }, { id: 2 }]);
    page();
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("4 runs working · 2 need you · 1 run waiting on you"));
    const chip = await chipOf();
    expect(chip.textContent).toContain("What needs you is in Today");
    expect(chip.textContent).not.toMatch(/\d/);
    expect(within(chip).getByRole("link", { name: "Open Today" }).getAttribute("href")).toBe("/today");
    cleanup();
    serve([m], undefined, [{ id: 9 }, { id: 10 }, { id: 11 }]);
    page();
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("4 runs working · 3 need you"));
  });
});

describe("the counts, at the tap", () => {
  beforeEach(() => setHoldMs(60_000));
  afterEach(() => { dropHolds(); setHoldMs(0); });

  it("leave a card at once when it is answered, in the chip and in the header and in the one number, and come back with it if Undo is pressed", async () => {
    serve([busy(NOW)]);
    page();
    const chip = await screen.findByRole("group", { name: "Needs you" });
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("3 runs working · 3 need you"));
    fireEvent.click(within(chip).getByTestId("need-toggle"));
    const list = await screen.findByTestId("need-card");
    fireEvent.click(within((await within(list).findAllByTestId(/^ask-/))[0]!).getByRole("button", { name: "Don't allow" }));
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("3 runs working · 2 need you"));
    expect(screen.getByRole("group", { name: "Needs you" }).textContent).toContain("+1 more");
    expect(within(screen.getByTestId("need-card")).getAllByTestId(/^ask-/)).toHaveLength(2);
    act(() => { undoHold(); });
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("3 runs working · 3 need you"));
    expect(screen.getByRole("group", { name: "Needs you" }).textContent).toContain("+2 more");
    expect(within(screen.getByTestId("need-card")).getAllByTestId(/^ask-/)).toHaveLength(3);
  });

  it("leave the header when the one ask is answered, and the chip with it", async () => {
    serve([multi(NOW)]);
    page();
    const chip = await screen.findByRole("group", { name: "Needs you" });
    expect(screen.getByTestId("status").textContent).toBe("4 runs working · 1 needs you");
    fireEvent.click(await within(chip).findByRole("button", { name: "Don't allow" }));
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("4 runs working"));
    expect(screen.queryByRole("group", { name: "Needs you" })).toBeNull();
    act(() => { undoHold(); });
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("4 runs working · 1 needs you"));
  });
});

describe("the timeline's labels", () => {
  it("turn round before the right edge: a refusal near now reads leftward from its tick, so it is never cut", async () => {
    serve([multi(NOW)]);
    page();
    const label = await screen.findByText("1 refused", { selector: "span" });
    expect(label.style.right).not.toBe("");
    expect(label.style.left).toBe("");
  });
});

describe("the one panel", () => {
  const notes = (): { dts: number; dds: number; notes: string[] } => {
    const p = panel();
    return { dts: p.querySelectorAll("dt").length, dds: p.querySelectorAll("dd").length, notes: [...p.querySelectorAll("[data-note]")].map((n) => n.textContent ?? "") };
  };

  it("says its fields in plain words for each thing a press can open: every field has its label, and no caption is a wire key", async () => {
    serve([{ ...multi(NOW), skips: [{ id: 99, trace_id: "r1", span_id: null, ts: NOW - 170_000, provider: "claude", model: null, status: "skipped", reason: "over the cap", latency_ms: 0 }] }]);
    page();
    const map = await screen.findByTestId("map");
    const things: [string, RegExp | string][] = [
      ["a tool call", /search_threads · allowed/], ["a refusal", /web_fetch · refused/], ["a hold", /restart_vm · needs you/], ["a room", /^GitHub, busy/], ["Keys", /^Keys, hostd/], ["a run", /^Any emails/],
      ["a reader", /^Reader Finance reader/], ["the provider", /^Model provider/], ["the Sentinel", "Sentinel policy gate"], ["Smokescreen", "Smokescreen egress gate"], ["a crossing", /gmail\.googleapis\.com, crossed/],
      ["a key forward", /forwarded with its key/], ["a host", /api\.github\.com, public/],
    ];
    for (const [name, label] of things) {
      fireEvent.click(within(map).getAllByRole("button", { name: label })[0]!);
      expect(panel().getAttribute("data-open"), name).toBe("true");
      const got = notes();
      expect(got.dds, `${name} has fields`).toBeGreaterThan(0);
      expect(got.dts, name).toBe(got.dds);
      for (const note of got.notes) expect(note, `${name}: a caption that is a wire key`).not.toMatch(/[a-z]_[a-z]|[a-z]\.[a-z]/);
      /* The exact action on a held call's card is the call as it will run, tool id and all: that is the card's own words, not the panel's. */
      const words = panel().cloneNode(true) as HTMLElement;
      words.querySelectorAll("pre").forEach((n) => n.remove());
      expect(words.textContent, `${name}: a tool id`).not.toContain("mcp__");
    }
  });

  it("says what became of a call in words: the decision names the verdict and what the call did, never the status the server wrote", async () => {
    serve([multi(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    const decision = (): string => [...panel().querySelectorAll("dt")].find((dt) => dt.textContent === "decision")!.nextElementSibling!.textContent!;
    fireEvent.click(within(map).getAllByRole("button", { name: /search_threads · allowed/ })[0]!);
    expect(decision()).toBe("Allowed · ran");
    fireEvent.click(within(map).getAllByRole("button", { name: /web_fetch · refused/ })[0]!);
    expect(decision()).toBe("Refused");
    fireEvent.click(within(map).getAllByRole("button", { name: /restart_vm · needs you/ })[0]!);
    expect(decision()).toBe("Held for you");
  });

  it("draws a model call with its key, its tokens and what the chain went past, and a tool call with its ticket and what crossed", async () => {
    serve([{ ...multi(NOW), skips: [{ id: 99, trace_id: "r1", span_id: "s1", ts: NOW - 170_000, provider: "claude", model: null, status: "skipped", reason: "over the cap", latency_ms: 0 }] }]);
    page();
    const map = await screen.findByTestId("map");
    fireEvent.click(within(map).getAllByRole("button", { name: /forwarded with its key/ })[0]!);
    const model = panel().textContent!;
    expect(model).toContain("added by hostd; the provider answered 200 in 300 ms");
    expect(model).toContain("crossed hostd’s Smokescreen slot");
    expect(model).toContain("3,200 in · 300 out · 2,800 cached");
    fireEvent.click(within(map).getAllByRole("button", { name: /search_threads · allowed/ })[0]!);
    const tool = panel().textContent!;
    expect(tool).toContain("signed, bound to this call");
    expect(tool).toContain("gmail.googleapis.com");
    expect(tool).toContain("run in its room");
  });

  it("hides a field the read did not carry: no ticket line with no ticket fact, no crossed line where the broker was not asked", async () => {
    resetIds();
    const m = multi(NOW);
    const bareSpan = span({ trace_id: "r4", ts: NOW - 5000, tool: "mcp__github__get_pull", origin: "github", ticket: null, crossed: null, sentinel_at: null, outcome: null, rule: null, latency_ms: 800 });
    serve([{ ...m, spans: [...m.spans, bareSpan] }]);
    page();
    const map = await screen.findByTestId("map");
    fireEvent.click(within(map).getAllByRole("button", { name: /get_pull · allowed/ }).at(-1)!);
    const labels = [...panel().querySelectorAll("dt")].map((d) => d.textContent);
    expect(labels).not.toContain("ticket");
    expect(labels).not.toContain("crossed");
    expect(labels).not.toContain("rule");
    expect(labels).not.toContain("performed");
    expect(labels).toContain("decision");
  });

  it("says a refused call did not run and why, and that a call the critic sent back is not a refusal", async () => {
    serve([multi(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    fireEvent.click(within(map).getAllByRole("button", { name: /web_fetch · refused/ })[0]!);
    expect(panel().textContent).toContain("Refused at Sentinel: That page’s address would carry something private.");
    expect(panel().textContent).toContain("It did not run");
    cleanup();
    const m = multi(NOW);
    serve([{ ...m, spans: [...m.spans, span({ trace_id: "r4", ts: NOW - 4000, tool: "bash", origin: "built-in", verdict: "denied", status: "challenged", came_to: "sent_back", latency_ms: 0, sentinel_at: NOW - 4000 })] }]);
    page();
    const again = await screen.findByTestId("map");
    fireEvent.click(within(again).getAllByRole("button", { name: /bash · sent back to the model/ })[0]!);
    expect(panel().textContent).toContain("The critic sent this call back to the model, so it did not run.");
    expect(panel().textContent).not.toContain("Refused at Sentinel");
  });

  it("writes out every character in a server's words that would act, rather than drawing it", async () => {
    const m = multi(NOW);
    serve([{ ...m, spans: [...m.spans, span({ trace_id: "r4", ts: NOW - 4000, tool: "mcp__github__open‮issue", origin: "github", latency_ms: 100 })] }]);
    page();
    const map = await screen.findByTestId("map");
    fireEvent.click(within(map).getAllByRole("button", { name: /open.*issue/ }).at(-1)!);
    expect(within(panel()).getByTitle("a character that acts, written out as what it is").textContent).toBe("\\u202e");
    expect(map.textContent).not.toContain("‮");
  });
});

describe("a replayed run", () => {
  it("is drawn from the run's own record, as past, with no chip and no call in the air", async () => {
    serve([multi(NOW)]);
    page("/overview?trace=r1");
    expect((await screen.findByTestId("status")).textContent).toMatch(/^Replay · /);
    expect(world.asked).toContain("/overview/live?trace=r1");
    expect(screen.getByTestId("live-dot").getAttribute("data-dot")).toBe("past");
    expect(screen.getByTestId("map").querySelectorAll("[data-flight]")).toHaveLength(0);
    expect(screen.getByTestId("playhead")).toBeTruthy();
    expect(screen.queryByTestId("today-line")).toBeNull();
  });

  it("goes back to live from its own button and clears the address", async () => {
    serve([multi(NOW)]);
    page("/overview?trace=r1");
    fireEvent.click(await screen.findByTestId("leave-replay"));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/overview"));
    expect((await screen.findByTestId("status")).textContent).toBe("4 runs working · 1 needs you");
  });

  it("says the run is not here when the server holds nothing under it, and that a replay was cut at its limit", async () => {
    serve([multi(NOW)], { ...recorded(NOW), runs: [] });
    page("/overview?trace=gone");
    expect(await screen.findByText(/That run is not here\./)).toBeTruthy();
    cleanup();
    serve([multi(NOW)], { ...recorded(NOW), tree_partial: true });
    page("/overview?trace=r1");
    expect(await screen.findByText(/This replay was cut at its limit/)).toBeTruthy();
  });

  it("opens from a run's panel", async () => {
    serve([multi(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    fireEvent.click(within(map).getByRole("button", { name: /^Any emails/ }));
    fireEvent.click(within(panel()).getByRole("button", { name: "Replay this run" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/overview?trace=r1"));
  });
});

describe("the list", () => {
  it("is the same calls as words, in place of the map and the strip, newest first, and the map comes back", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    fireEvent.click(screen.getByTestId("list-toggle"));
    const rows = within(await screen.findByRole("list", { name: /Calls in the last hour/ })).getAllByRole("listitem");
    expect(rows.length).toBeGreaterThan(5);
    expect(screen.queryByTestId("map")).toBeNull();
    expect(rows[0]!.textContent).toContain("web_fetch");
    expect(rows[0]!.textContent).toContain("Refused");
    expect(rows.some((r) => r.textContent!.includes("Assistant → Keys · hostd → FreeLLMAPI"))).toBe(true);
    fireEvent.click(screen.getByTestId("list-toggle"));
    expect(await screen.findByTestId("map")).toBeTruthy();
  });
});

describe("the legend", () => {
  it("describes what is drawn and nothing that is not: no ticket tag, no key tag", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    fireEvent.click(screen.getByTestId("help"));
    const legend = within(screen.getByRole("dialog", { name: "How to read the map" }));
    expect(legend.getAllByRole("listitem").length).toBe(8);
    expect(document.body.textContent).not.toMatch(/ticket tag|key is added|the key/i);
    expect(screen.getByTestId("map").querySelectorAll("[aria-label=ticket], [aria-label=key]")).toHaveLength(0);
  });
});

describe("the Today line's window", () => {
  it("says Today with every figure from midnight, a call the critic sent back counted as refused", async () => {
    serve([idle(NOW)]);
    page();
    await screen.findByTestId("map");
    expect(screen.getByTestId("today-line").textContent).toMatch(/^Today: 9 runs · 1 refused · 3 hosts/);
    fireEvent.click(screen.getByTestId("today-line"));
    expect(within(panel()).getAllByText("since midnight").length).toBeGreaterThan(0);
  });
});

describe("the report's windows", () => {
  const report = async (read: OverviewLive, press: () => HTMLElement) => {
    serve([read]);
    page();
    await screen.findByTestId("map");
    fireEvent.click(press());
    return within(panel());
  };
  const viaToday = () => screen.getByTestId("today-line");
  const viaEarlier = () => { fireEvent.click(screen.getByRole("button", { name: /earlier ·/ })); return screen.getByRole("button", { name: /What crossed the walls/ }); };

  it("says its own stretch over each list, so a list never seems to disagree with the totals", async () => {
    const inPanel = await report(idle(NOW), viaToday);
    for (const heading of ["Hosts reached · today", "Refused · today", "Asked you · waiting, and answered in the last hour"]) expect(inPanel.getByText(heading)).toBeTruthy();
    expect(inPanel.getAllByText("last 24 hours").length).toBeGreaterThan(0);
    expect(inPanel.getAllByText("since midnight").length).toBeGreaterThan(0);
  });

  it("says how many of today's refusals it lists, where the day had more than the wall kept", async () => {
    const read = idle(NOW);
    const inPanel = await report({ ...read, facts: { ...read.facts, today: { ...read.facts.today, refused: 4 } } }, viaToday);
    expect(inPanel.getByText("Refused · newest 1 of 4 today")).toBeTruthy();
  });

  it("lists a call the critic sent back with the day's refusals, as the count says", async () => {
    const read = idle(NOW);
    const sentBack = span({ trace_id: "r4", ts: NOW - 4000, tool: "bash", origin: "built-in", verdict: "denied", status: "challenged", came_to: "sent_back", latency_ms: 0, sentinel_at: NOW - 4000 });
    const inPanel = await report({ ...read, spans: [...read.spans, sentBack], facts: { ...read.facts, today: { ...read.facts.today, refused: 2 } } }, viaToday);
    expect(inPanel.getByText("Refused · today")).toBeTruthy();
  });

  it("lists no refusal from before midnight, though the hour reaches back past it", async () => {
    const read = multi(NOW);                // midnight 20 minutes ago; the day refused 2, one of them in the hour after it
    const before = span({ trace_id: "r1", ts: NOW - 30 * 60_000, tool: "web_fetch", origin: "edge", verdict: "denied", status: "denied", rule: "private-data", sentinel_at: NOW - 30 * 60_000 });
    const inPanel = await report({ ...read, spans: [before, ...read.spans], spend: { ...read.spend, since: NOW - 20 * 60_000 } }, viaEarlier);
    expect(inPanel.getByText("Refused · newest 1 of 2 today")).toBeTruthy();
  });
});

describe("the list's order", () => {
  it("is by time, newest first, whatever order the rows came in", async () => {
    const m = multi(NOW);
    serve([{ ...m, spans: [...m.spans].reverse() }]);
    page();
    await screen.findByTestId("map");
    fireEvent.click(screen.getByTestId("list-toggle"));
    const rows = within(await screen.findByRole("list", { name: /Calls in the last hour/ })).getAllByRole("listitem");
    expect(rows[0]!.textContent).toContain("web_fetch");
    expect(rows.at(-1)!.textContent).toContain("auto · free");
  });
});

describe("reduced motion", () => {
  it("draws no animation, only marks in place, and says the same things", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduced-motion"), media: q, addEventListener: () => {}, removeEventListener: () => {} }));
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    expect(document.querySelectorAll(".working-pulse, .animate-ping")).toHaveLength(0);
    expect(screen.getByTestId("status").textContent).toBe("4 runs working · 1 needs you");
    expect(screen.getByTestId("map").querySelectorAll("[data-flight=held]")).toHaveLength(1);
  });

  it("draws the pulse when motion is allowed", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener: () => {}, removeEventListener: () => {} }));
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    expect(document.querySelectorAll(".working-pulse, .animate-ping").length).toBeGreaterThan(0);
  });
});

describe("the live read", () => {
  it("reads the whole hour first and then asks only for what came after the cursor", async () => {
    const first = { ...multi(NOW), cursor: 3 };
    serve([first, { ...first, cursor: 4, since: 3, spans: [span({ trace_id: "r4", tool: "mcp__github__list_prs", origin: "github", ts: NOW - 1000 })] }]);
    const { rerender } = page();
    await screen.findByTestId("map");
    expect(world.asked[0]).toBe("/overview/live");
    rev.n = 1;
    rerender(<MemoryRouter><Overview /><Where /></MemoryRouter>);
    await waitFor(() => expect(world.asked).toContain("/overview/live?since=3"));
  });

  it("adds the new spans to the ones it holds, once each, and drops none of them", async () => {
    const first = { ...multi(NOW), cursor: 3 };
    const fresh = span({ trace_id: "r4", tool: "mcp__github__list_prs", origin: "github", ts: NOW - 1000, latency_ms: 10 });
    serve([first, { ...first, cursor: 4, since: 3, spans: [fresh] }, { ...first, cursor: 4, since: 4, spans: [fresh] }]);
    const { rerender } = page();
    const map = await screen.findByTestId("map");
    expect(within(map).queryAllByRole("button", { name: /list_prs/ })).toHaveLength(0);
    rev.n = 1;
    rerender(<MemoryRouter><Overview /><Where /></MemoryRouter>);
    await waitFor(() => expect(within(map).queryAllByRole("button", { name: /list_prs · allowed/ })).toHaveLength(1));
    rev.n = 2;
    rerender(<MemoryRouter><Overview /><Where /></MemoryRouter>);
    await waitFor(() => expect(world.asked).toContain("/overview/live?since=4"));
    expect(within(map).queryAllByRole("button", { name: /list_prs · allowed/ })).toHaveLength(1);
  });

  it("reads the hour whole again once the calls have been quiet a moment, for what is written after a call (its crossings, its key)", async () => {
    const first = { ...multi(NOW), cursor: 3 };
    serve([first, { ...first, cursor: 4, since: 3, spans: [] }]);
    const { rerender } = page();
    await screen.findByTestId("map");
    rev.n = 1;
    rerender(<MemoryRouter><Overview /><Where /></MemoryRouter>);
    await waitFor(() => expect(world.asked).toContain("/overview/live?since=3"));
    await waitFor(() => expect(world.asked.filter((p) => p === "/overview/live").length).toBeGreaterThanOrEqual(2));
  });

  it("says plainly when the read fails, with a way to try again", async () => {
    serve([multi(NOW)]);
    world.failing = "the store is busy";
    page();
    expect(await screen.findByText(/Could not read what the assistant is doing: the store is busy/)).toBeTruthy();
    world.failing = null;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("map")).toBeTruthy();
  });
});

describe("what the page keeps out", () => {
  it("draws no element for a field the read does not have: no key tag where hostd proved none, no crossing where the rooms could not be asked", async () => {
    const m = multi(NOW);
    serve([{ ...m, egress_read: false, forwards_read: false, spans: m.spans.map((s) => ({ ...s, crossed: null, key: null, outcome: null })) }]);
    page();
    const map = await screen.findByTestId("map");
    expect(map.querySelectorAll("[data-node^='cross:']")).toHaveLength(0);
    expect(map.querySelectorAll("[data-node^='forward:']")).toHaveLength(0);
    expect(map.textContent).toContain("crossings not read");
  });

  it("draws a card's nav entry from the same count as Today, and nothing for a call the read does not name", async () => {
    serve([{ ...multi(NOW), needs: [card(1, { trace_id: "gone", span_id: "x" })] }]);
    page();
    await screen.findByTestId("map");
    expect(screen.getByTestId("map").querySelectorAll("[data-flight=held]")).toHaveLength(0);
  });
});

describe("a run waiting on you is never a run working", () => {
  const DAY = 24 * HOUR;
  /** A held plan from a week ago: its status says it waits, and no card is filed for it. */
  const held = () => run({ trace_id: "plan", title: "Plan, without running anything", state: "waiting", status: "needs_spec", live: true, started_ts: NOW - 7 * DAY, ended_ts: NOW - 7 * DAY + 5_000 });

  it("leaves the map quiet but never reads All quiet: the header says the run waits on you, amber, and the day's crossings and the Today line are there", async () => {
    serve([{ ...idle(NOW), runs: [held()] }]);
    page();
    expect((await screen.findByTestId("status")).textContent).toBe("1 run waiting on you");
    expect(screen.getByTestId("live-dot").getAttribute("data-dot")).toBe("wait");
    const map = screen.getByTestId("map");
    expect(map.getAttribute("data-quiet")).toBe("true");
    expect(within(map).getByRole("button", { name: /^Plan, without running anything, waiting on you/ })).toBeTruthy();
    expect(screen.getByTestId("today-line")).toBeTruthy();
    expect(within(map).getAllByRole("button", { name: /crossed/ }).length).toBeGreaterThan(0);
  });

  it("says only what needs you when cards wait and nothing works, with the chip and no Today line, and the rail's number the same", async () => {
    const old = card(1, { trace_id: "gone", span_id: "x", requested_at: NOW - 60 * HOUR, tool: "mcp__filesystem__write_file", plugin: "filesystem", sentence: "Write a file" });
    serve([{ ...idle(NOW), runs: [held()], needs: [old] }]);
    page();
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("1 needs you · 1 run waiting on you"));
    expect(screen.getByTestId("live-dot").getAttribute("data-dot")).toBe("wait");
    expect(screen.getByTestId("map").getAttribute("data-quiet")).toBe("true");
    expect(screen.getByRole("group", { name: "Needs you" })).toBeTruthy();
    expect(screen.queryByTestId("today-line")).toBeNull();
  });

  it("counts the runs going and not the ones waiting, beside the same needs-you number", async () => {
    serve([multi(NOW)]);
    page();
    expect((await screen.findByTestId("status")).textContent).toBe("4 runs working · 1 needs you");
    expect(screen.getByTestId("map").getAttribute("data-quiet")).toBe("false");
  });

  it("is a waiting lane in the strip, with its amber band, where a run is parked and no card is filed", async () => {
    const parked = run({ trace_id: "plan", title: "Plan, without running anything", state: "waiting", status: "needs_spec", live: true, started_ts: NOW - 5 * MIN, ended_ts: NOW - 4 * MIN });
    serve([{ ...bare(NOW), runs: [parked], facts: { ...bare(NOW).facts, today: { runs: 1, refused: 0 }, today_runs: [{ trace_id: "plan", title: parked.title, state: "waiting", started_ts: parked.started_ts, ended_ts: parked.ended_ts }] } }]);
    page();
    const strip = await screen.findByLabelText("Timeline", { selector: "section" });
    const lane = strip.querySelector("[data-lane=plan]")!;
    expect(lane.querySelector("[data-mark=band][data-open=true]")).toBeTruthy();
    expect(lane.querySelector("[aria-label='run ended']")).toBeNull();
  });
});

describe("the count of what needs you is said once on the page", () => {
  const counts = (): string[] => document.body.textContent!.match(/\d+ needs? you/g) ?? [];

  it.each([["one ask", multi], ["three asks", busy]] as const)("%s: the header says it and the chip says the oldest ask and how many more, not the figure again", async (_name, make) => {
    serve([make(NOW)]);
    page();
    await screen.findByRole("group", { name: "Needs you" });
    await waitFor(() => expect(counts()).toHaveLength(1));
    expect(screen.getByTestId("status").textContent).toMatch(/\d+ needs? you/);
  });

  it("holds when the rest wait elsewhere: the chip points at Today without a figure of its own", async () => {
    const m = multi(NOW);
    serve([{ ...m, needs: [] }], undefined, [{ id: 1 }, { id: 2 }]);
    page();
    await screen.findByRole("group", { name: "Needs you" });
    await waitFor(() => expect(counts()).toEqual(["2 need you"]));
  });
});

describe("one clock, the app's own", () => {
  it("is the same in the timeline, the header and every panel: the locale's hour cycle, never a 24-hour strip beside 12-hour panels", async () => {
    const real = Date.prototype.toLocaleTimeString;
    vi.spyOn(Date.prototype, "toLocaleTimeString").mockImplementation(function (this: Date, locales?: Intl.LocalesArgument, options?: Intl.DateTimeFormatOptions) { return real.call(this, locales ?? "en-US", options); });
    try {
      serve([multi(NOW)]);
      page();
      const strip = await screen.findByLabelText("Timeline", { selector: "section" });
      const hour = /\d{1,2}:\d{2}(:\d{2})?\s?(AM|PM)/;
      expect(screen.getByTestId("tl-clock").textContent).toMatch(hour);
      const labels = [...strip.querySelectorAll("[data-axis] span")].map((n) => n.textContent ?? "").filter((t) => /\d:\d/.test(t));
      expect(labels.length).toBeGreaterThan(0);
      for (const text of labels) expect(text).toMatch(hour);
      fireEvent.click(within(screen.getByTestId("map")).getByRole("button", { name: /^Any emails/ }));
      expect(panel().textContent).toMatch(hour);
      fireEvent.keyDown(screen.getByRole("slider"), { key: "ArrowLeft" });
      expect(screen.getByTestId("status").textContent).toMatch(hour);
    } finally { vi.restoreAllMocks(); }
  });
});

describe("one source for each number", () => {
  it("says the same host tally in the host panel and in the report: the connections the rooms' proxies counted, not the gateway's lines", async () => {
    const m = multi(NOW);
    serve([{ ...m, hosts: m.hosts.map((h) => (h.host === "api.github.com" ? { ...h, calls: 117 } : h)),
             facts: { ...m.facts, reached: [{ host: "api.github.com", via: "room", name: "github", calls: 7, bytes_in: 2_000, bytes_out: 100 }] } }]);
    page();
    const map = await screen.findByTestId("map");
    fireEvent.click(within(map).getAllByRole("button", { name: /api\.github\.com, public/ })[0]!);
    expect(panel().textContent).toContain("×7");
    expect(panel().textContent).not.toContain("117");
    fireEvent.click(screen.getByRole("button", { name: /earlier · 7 runs/ }));
    fireEvent.click(within(panel()).getByRole("button", { name: /What crossed the walls/ }));
    expect(within(panel()).getByText("×7 · 2.1 kB")).toBeTruthy();
  });

  it("says in the Sentinel panel the number the header says for what waits, though the 24 hours hold none that is still held", async () => {
    const m = multi(NOW);
    const old = card(5, { trace_id: "r3", span_id: "held-vm", requested_at: NOW - 60 * HOUR });
    serve([{ ...m, needs: [old], facts: { ...m.facts, held: 0 } }]);
    page();
    expect((await screen.findByTestId("status")).textContent).toBe("4 runs working · 1 needs you");
    fireEvent.click(within(screen.getByTestId("map")).getByRole("button", { name: "Sentinel policy gate" }));
    const rows = Object.fromEntries([...panel().querySelectorAll("dt")].map((dt) => [dt.textContent, dt.nextElementSibling?.textContent ?? ""]));
    expect(rows["waiting on you"]).toBe("1");
    expect(rows["last 24 hours"]).not.toMatch(/waiting/);
  });

  it("leaves the report's tool-call totals to the calls, and the asks to the list that names them", async () => {
    serve([multi(NOW)]);
    page();
    fireEvent.click(await screen.findByRole("button", { name: /earlier · 7 runs/ }));
    fireEvent.click(within(panel()).getByRole("button", { name: /What crossed the walls/ }));
    const totals = [...panel().querySelectorAll("dt")].find((dt) => dt.textContent === "tool calls")!.nextElementSibling!.textContent!;
    expect(totals).not.toMatch(/waiting/);
    expect(panel().textContent).toContain("restart_vm");
    expect(panel().textContent).not.toContain("mcp__");
  });
});

describe("the legend", () => {
  it("closes on Escape and on a press outside it, and Escape does not also close the panel under it", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    press(/^GitHub/);
    fireEvent.click(screen.getByTestId("help"));
    expect(screen.getByRole("dialog", { name: "How to read the map" })).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "How to read the map" })).toBeNull();
    expect(panel().getAttribute("data-open")).toBe("true");
    fireEvent.click(screen.getByTestId("help"));
    fireEvent.pointerDown(screen.getByTestId("map"));
    expect(screen.queryByRole("dialog", { name: "How to read the map" })).toBeNull();
    fireEvent.click(screen.getByTestId("help"));
    fireEvent.pointerDown(screen.getByRole("dialog", { name: "How to read the map" }));
    expect(screen.getByRole("dialog", { name: "How to read the map" })).toBeTruthy();
  });
});

describe("the panel beside the map", () => {
  const rect = (right: number): DOMRect => ({ x: 0, y: 0, top: 0, left: 0, bottom: 100, right, width: right, height: 100, toJSON: () => ({}) });

  it("leaves the map room on a desktop: the page stands back from the panel by what it would cover, and gives the room back when it closes", async () => {
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    const root = screen.getByTestId("overview-body");
    vi.stubGlobal("innerWidth", 1440);
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(rect(1400));
    try {
      expect(root.style.paddingRight).toBe("");
      press(/^GitHub/);
      expect(root.style.paddingRight).toBe("368px");            // the content reaches 1400; the panel starts at 1440 - 392, and a gap of 16
      fireEvent.click(screen.getByRole("button", { name: "Close details" }));
      expect(root.style.paddingRight).toBe("");
    } finally { vi.restoreAllMocks(); }
  });

  it("never clips the map: docked, the drawing scales to the room left and has no width of its own to scroll; undocked it keeps its floor", async () => {
    serve([multi(NOW)]);
    page();
    const map = await screen.findByTestId("map");
    expect(map.getAttribute("class")).toContain("min-w-[960px]");
    vi.stubGlobal("innerWidth", 1440);
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(rect(1400));
    try {
      press(/^GitHub/);
      expect(screen.getByTestId("overview-body").style.paddingRight).not.toBe("");
      expect(map.getAttribute("class")).not.toContain("min-w-");
      fireEvent.click(screen.getByRole("button", { name: "Close details" }));
      expect(map.getAttribute("class")).toContain("min-w-[960px]");
    } finally { vi.restoreAllMocks(); }
  });

  it("follows the layout while the panel is open: a change in the page's own width moves the room, not only a window resize", async () => {
    const watchers: (() => void)[] = [];
    vi.stubGlobal("ResizeObserver", class { constructor(cb: () => void) { watchers.push(cb); } observe() {} disconnect() {} unobserve() {} });
    serve([multi(NOW)]);
    page();
    await screen.findByTestId("map");
    vi.stubGlobal("innerWidth", 1440);
    const at = vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(rect(1400));
    try {
      press(/^GitHub/);
      const root = screen.getByTestId("overview-body");
      expect(root.style.paddingRight).toBe("368px");
      at.mockReturnValue(rect(1300));                           // the sidebar closed under an open panel
      act(() => { watchers.forEach((w) => w()); });
      expect(root.style.paddingRight).toBe("268px");
    } finally { vi.restoreAllMocks(); }
  });
});

describe("the map on a phone", () => {
  const narrow = () => vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("47.5rem") || q.includes("reduced-motion"), media: q, addEventListener: () => {}, removeEventListener: () => {} }));

  it("is stacked to the width of the screen and never a box that scrolls sideways: the runs, then each room with its host, then Keys", async () => {
    narrow();
    serve([multi(NOW)]);
    page();
    const stack = await screen.findByTestId("map");
    expect(stack.hasAttribute("data-stacked")).toBe(true);
    expect(screen.queryByTestId("map-scroll")).toBeNull();
    expect(within(stack).getByRole("button", { name: /^Any emails/ })).toBeTruthy();
    expect(within(stack).getByRole("button", { name: /^GitHub, busy/ })).toBeTruthy();
    expect(within(stack).getByRole("button", { name: /api\.github\.com, public/ })).toBeTruthy();
    expect(within(stack).getByRole("button", { name: /web_fetch · refused/ })).toBeTruthy();
    expect(within(stack).getByRole("button", { name: /^Keys, hostd/ })).toBeTruthy();
    expect(within(stack).getByRole("button", { name: "Sentinel policy gate" })).toBeTruthy();
    expect(within(stack).getByRole("button", { name: "Smokescreen egress gate" })).toBeTruthy();
    fireEvent.click(within(stack).getByRole("button", { name: /^GitHub, busy/ }));
    expect(screen.getByTestId("panel-kind").textContent).toBe("room · connector container");
  });

  it("gives the axis a finger's height and keeps the earlier button out from under it", async () => {
    narrow();
    serve([multi(NOW)]);
    page();
    const axis = (await screen.findByLabelText("Timeline", { selector: "section" })).querySelector("[data-axis]")!;
    expect(axis.className).toContain("max-nav:h-9");
  });
});
