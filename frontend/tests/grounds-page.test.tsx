/* The Grounds as the owner meets it: a quiet system is a still scene with nothing invented, work is a figure where the run says it is, and
 * every figure and place opens a panel with a real way on. The list says the same as the map. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Grounds from "../src/surfaces/grounds/Grounds";
import { standings } from "../src/surfaces/grounds/Figures";
import { planFor, along, doorOf, lengthOf, MAX_ROOMS, walk } from "../src/surfaces/grounds/layout";
import type { Figure } from "../src/surfaces/grounds/read";
import type { Approval, TraceStep } from "../src/contract/wire";
import type { Row } from "../src/kernel/lib/trayitems";
import { homeOf, whereOf } from "../src/surfaces/grounds/where";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const PLUGINS = [
  { name: "filesystem", title: "Filesystem", state: "installed", calls_today: 4, hosts: [] },
  { name: "mail", title: "Mail", state: "installed", calls_today: 1, hosts: ["gmail.googleapis.com"] },
];
const none = { items: [] };
const tree = (id: string) => ({ root: { trace_id: id, parent_trace_id: null, title: null, status: "running", started: null, pending_card: null }, subagents: [] });

function serve(over: Record<string, unknown> = {}) {
  const table: Record<string, unknown> = {
    "/runs?state=waiting": none, "/runs?state=running": none, "/runs?limit=1": { items: [{ trace_id: "z", ended_ts: Date.now() - 120_000 }] },
    "/schedule": { history: [], jobs: [] }, "/approvals": [], "/plugins": PLUGINS, ...over,
  };
  mocks.api.mockImplementation((path: string) => {
    if (path in table) {
      const found = table[path];
      return found instanceof Error ? Promise.reject(found) : Promise.resolve(found);
    }
    const sub = /^\/runs\/(.+)\/subagents$/.exec(path);
    if (sub) return Promise.resolve(tree(sub[1] as string));
    return Promise.reject(new Error(`unexpected read ${path}`));
  });
}

const open = () => render(<MemoryRouter initialEntries={["/grounds"]}><Grounds /></MemoryRouter>);
const figures = () => document.querySelectorAll("[data-figure]");

beforeEach(() => { mocks.api.mockReset(); });
afterEach(() => { vi.useRealTimers(); });

describe("the Grounds", () => {
  it("is a still scene when nothing runs: no figure, and it says when work last ended", async () => {
    serve();
    open();
    expect(await screen.findByText(/All quiet\. Last work ended/)).toBeTruthy();
    expect(figures()).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Filesystem, a sealed room" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Sentinel/ })).toBeTruthy();
  });

  it("stands a held run at the gate and counts it, from the card that is really pending", async () => {
    // The panel says how long the run has waited, to the second, from the clock at render. The fixture's start is 90 s
    // before the clock at serve(); on a loaded runner the render landed past the half second and read "1m 31s".
    // So the clock holds still: only Date is faked, and testing-library's waits keep their real timers.
    vi.useFakeTimers({ toFake: ["Date"], now: Date.parse("2026-11-16T12:00:00Z") });
    serve({
      "/runs?state=waiting": { items: [{ trace_id: "h1", raw_prompt: "Send the note", conversation_id: "s1", status: "needs_approval", started_ts: Date.now() - 90_000 }] },
      "/approvals": [{ id: 7, trace_id: "h1", tool: "mcp__mail__send", plugin: "mail", sentence: "Send an email to Sam", actionable: true }],
      "/runs/h1/trace": { steps: [] },
    });
    open();
    const figure = await screen.findByRole("button", { name: "Send the note. Waiting for you: Send an email to Sam" });
    expect(figure.getAttribute("class")).toContain("map-wait");
    expect(screen.getByText("1 waiting for you")).toBeTruthy();
    fireEvent.click(figure);
    const panel = screen.getByRole("complementary", { name: "Details" });
    expect(within(panel).getByText("1m 30s")).toBeTruthy();
    expect(within(panel).getByRole("link", { name: "Decide in Approvals" }).getAttribute("href")).toBe("/approvals");
    expect(within(panel).getByRole("link", { name: "Open the run" }).getAttribute("href")).toBe("/chat/s1");
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("waiting for you at the gate"));
  });

  it("says a waiting run's name without its own full stop, so the sentence about it does not start with one", async () => {
    serve({
      "/runs?state=waiting": { items: [{ trace_id: "h1", raw_prompt: "Create a new file in the folder.", conversation_id: "s1", status: "needs_approval", started_ts: Date.now() - 90_000 }] },
      "/approvals": [{ id: 7, trace_id: "h1", tool: "mcp__mail__send", plugin: "mail", sentence: "Send an email to Sam", actionable: true }],
      "/runs/h1/trace": { steps: [] },
    });
    open();
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Create a new file in the folder is waiting for you at the gate."));
  });

  it("says the shell's own number for what waits on the owner: a connector that needs its token counts, as it does on the rail's badge", async () => {
    serve({
      "/runs?state=waiting": { items: [{ trace_id: "h1", raw_prompt: "Send the note", conversation_id: "s1", status: "needs_approval", started_ts: Date.now() - 90_000 }] },
      "/approvals": [{ id: 7, trace_id: "h1", tool: "mcp__mail__send", plugin: "mail", sentence: "Send an email to Sam", actionable: true }],
      "/approvals?state=paused": [], "/parked": { cards: [], readable: true },
      "/plugins": [...PLUGINS, { name: "github", title: "GitHub", state: "needs_secret", hosts: [] }],
      "/runs/h1/trace": { steps: [] },
    });
    open();
    expect(await screen.findByText("2 waiting for you")).toBeTruthy();
    expect(screen.queryByText("1 waiting for you")).toBeNull();
  });

  it("puts a working run in the room its last call touched, and lights it", async () => {
    serve({
      "/runs?state=running": { items: [{ trace_id: "r1", raw_prompt: "Read the logs", conversation_id: "s1", status: "running" }] },
      "/runs/r1/trace": { steps: [{ outcome: "ran", seq: 1, kind: "tool_call", ts: 1, tool: "mcp__filesystem__read_file", allowed: 1, status: "ok" }] },
    });
    open();
    expect(await screen.findByRole("button", { name: "Read the logs. Last: read_file in Filesystem" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Filesystem, a sealed room, 1 working here" })).toBeTruthy();
    expect(document.querySelector(".map-lit")).not.toBeNull();
  });

  it("says what a room can reach, and links on to the connector and its calls", async () => {
    serve();
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Mail, a sealed room" }));
    const panel = screen.getByRole("complementary", { name: "Details" });
    expect(within(panel).getByText("gmail.googleapis.com")).toBeTruthy();
    expect(within(panel).getByRole("link", { name: "See its calls" }).getAttribute("href")).toBe("/activity/plugin/mail");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
  });

  it("says a room that reaches only machines of your own network reaches them, as its Access card does, never no network", async () => {
    serve({ "/plugins": [...PLUGINS, { name: "ops", title: "Ops", state: "installed", hosts: [], lan: [{ host: "nas.lan", scheme: "ssh" }] }] });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Ops, a sealed room" }));
    const panel = screen.getByRole("complementary", { name: "Details" });
    expect(within(panel).getByText("nas.lan (your network · SSH)")).toBeTruthy();
    expect(panel.textContent).not.toMatch(/no network|Nothing outside/);
  });

  it("has a list that holds the same places and work", async () => {
    serve({
      "/runs?state=running": { items: [{ trace_id: "r1", raw_prompt: "Read the logs", conversation_id: "s1", status: "running" }] },
      "/runs/r1/trace": { steps: [] },
    });
    open();
    await screen.findByText("1 working");
    fireEvent.click(screen.getByRole("button", { name: "List" }));
    const work = screen.getByRole("region", { name: "Working now" });
    expect(within(work).getByText("Read the logs")).toBeTruthy();
    const places = screen.getByRole("region", { name: "Places" });
    for (const name of ["Sentinel", "Box", "Filesystem", "Mail", "Chats", "Memory", "Tasks", "Vault"]) expect(within(places).getByText(name)).toBeTruthy();
    expect(within(places).queryByText("Add a connector")).toBeNull();
  });

  it("says a read that failed, and offers it again, rather than drawing an empty plate", async () => {
    serve({ "/runs?state=running": new Error("the runs read broke") });
    open();
    expect(await screen.findByText(/the runs read broke/)).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Map of your assistant" })).toBeNull();
    serve();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /try again/i })); });
    expect(await screen.findByText(/All quiet/)).toBeTruthy();
  });
});

describe("where figures stand", () => {
  const plan = planFor(1120, [{ name: "a", title: "A" }]);
  const at = (id: string, place: Figure["spot"]["place"]): Figure => ({ id, kind: "turn", group: "working", title: id, spot: { place, doing: "", tone: "run" } });

  it("queues at the gate down the avenue, and counts past what fits", () => {
    const { stands, over } = standings(plan, Array.from({ length: 8 }, (_, i) => at(`f${i}`, "gate")));
    expect(stands).toHaveLength(5);
    expect(new Set(stands.map((one) => one.at.x))).toEqual(new Set([plan.avenue]));
    expect(new Set(stands.map((one) => one.at.y)).size).toBe(5);
    expect(over[0]?.n).toBe(3);
  });

  it("never stacks two figures on one spot at a door", () => {
    const { stands } = standings(plan, [at("a", "chats"), at("b", "chats"), at("c", "chats")]);
    expect(new Set(stands.map((one) => `${one.at.x}:${one.at.y}`)).size).toBe(3);
  });
});

describe("reduced motion", () => {
  it("puts a figure where it is, with no walk, when the read moves it", async () => {
    document.documentElement.dataset.motion = "reduced";
    const { Figures } = await import("../src/surfaces/grounds/Figures");
    const plan = planFor(1120, [{ name: "a", title: "A" }]);
    const fig = (place: Figure["spot"]["place"]): Figure => ({ id: "f", kind: "turn", group: "working", title: "f", spot: { place, doing: "", tone: "run" } });
    const scene = (place: Figure["spot"]["place"]) => <svg><Figures plan={plan} figures={[fig(place)]} selected={null} onTap={() => {}} /></svg>;
    const view = render(scene("chats"));
    const g = () => document.querySelector("[data-figure]")!;
    const before = g().getAttribute("transform");
    view.rerender(scene("room:a"));
    expect(g().getAttribute("transform")).not.toBe(before);
    expect(g().getAttribute("class")).not.toContain("map-walking");
    delete document.documentElement.dataset.motion;
  });
});

describe("layout", () => {
  const rooms = (n: number) => Array.from({ length: n }, (_, i) => ({ name: `p${i}`, title: `P${i}` }));

  describe.each([358, 700, 1120])("planFor at %i", (width) => {
    it("keeps every lot on the plate, whatever the number of rooms", () => {
      for (const n of [0, 1, 6, 40]) {
        const plan = planFor(width, rooms(n));
        for (const lot of plan.lots) {
          expect(lot.x, `${lot.id} at n=${n}`).toBeGreaterThan(plan.plate.x);
          expect(lot.x).toBeLessThan(plan.plate.x + plan.plate.w);
          expect(lot.street).toBeLessThan(plan.height);
          expect(lot.base).toBeGreaterThan(0);
        }
      }
    });

    it("puts every room behind the wall and everything of yours in front of it", () => {
      const plan = planFor(width, rooms(6));
      for (const lot of plan.lots) {
        if (lot.side === "rooms") expect(lot.street).toBeLessThan(plan.wallY);
        else expect(lot.base).toBeGreaterThan(plan.wallY);
      }
    });

    it("gives two lots of one row room to stand apart", () => {
      const plan = planFor(width, rooms(9));
      const seen = new Set<string>();
      for (const lot of plan.lots) {
        const key = `${Math.round(lot.x)}:${lot.base}`;
        expect(seen.has(key), `${lot.id} sits on another lot`).toBe(false);
        seen.add(key);
      }
    });
  });

  describe("the walk", () => {
    const plan = planFor(1120, rooms(3));
    it("crosses the wall only on the avenue, so a call goes through the gate", () => {
      const path = walk(plan, doorOf(plan, "chats"), doorOf(plan, "room:p1"));
      const crossing = path.slice(1).filter((p, i) => {
        const a = path[i]!;
        return (a.y - plan.wallY) * (p.y - plan.wallY) < 0;
      });
      expect(crossing).toHaveLength(1);
      expect(crossing[0]!.x).toBe(plan.avenue);
    });

    it("stays on its own street inside a row", () => {
      const a = doorOf(plan, "chats"); const b = doorOf(plan, "vault");
      expect(walk(plan, a, b)).toEqual([a, b]);
    });

    it("is measured to its end", () => {
      const path = [{ x: 0, y: 0 }, { x: 3, y: 4 }, { x: 3, y: 10 }];
      expect(lengthOf(path)).toBe(11);
      expect(along(path, 5)).toEqual({ x: 3, y: 4 });
      expect(along(path, 99)).toEqual({ x: 3, y: 10 });
    });
  });

  describe("a thousand rooms", () => {
    it("draws what fits and says how many more", () => {
      const plan = planFor(1120, rooms(1000));
      expect(plan.hidden).toBe(1000 - MAX_ROOMS);
      expect(plan.lots.filter((lot) => lot.kind === "room")).toHaveLength(MAX_ROOMS);
      expect(plan.lots.find((lot) => lot.kind === "more")?.name).toBe(`${1000 - MAX_ROOMS} more`);
    });
    it("offers a connector only while the plate has room to say so", () => {
      expect(planFor(1120, rooms(2)).lots.some((lot) => lot.kind === "add")).toBe(true);
    });
  });
});

describe("where", () => {
  const rooms = [{ name: "filesystem", title: "Filesystem" }];
  const turn: Row = { id: "turn:a", kind: "turn", group: "working", title: "x", trace: "a", session: "s" };
  const job: Row = { id: "job:1", kind: "job", group: "working", title: "curate", trace: "b" };
  const tool = (name: string, outcome = "ran") => ({ seq: 1, kind: "tool_call", ts: 1, tool: name, outcome, status: "ok" }) as unknown as TraceStep;

  describe("whereOf", () => {
    it("keeps a run with no steps at home, starting", () => {
      expect(whereOf(turn, [], undefined, rooms)).toEqual({ place: "chats", doing: "Starting", tone: "run" });
      expect(whereOf(job, [], undefined, rooms).place).toBe("tasks");
    });

    it("puts a connector call in that connector's room, and says Last because the step has finished", () => {
      const spot = whereOf(turn, [tool("mcp__filesystem__read_file")], undefined, rooms);
      expect(spot.place).toBe("room:filesystem");
      expect(spot.doing).toBe("Last: read_file in Filesystem");
    });

    it("does not invent a room for a connector that is not installed", () => {
      expect(whereOf(turn, [tool("mcp__gone__read")], undefined, rooms).place).toBe("box");
    });

    it("sends built-ins to the place that does them", () => {
      expect(whereOf(turn, [tool("memory_read")], undefined, rooms).place).toBe("memory");
      expect(whereOf(turn, [tool("web_fetch")], undefined, rooms).place).toBe("box");
      expect(whereOf(turn, [tool("spawn")], undefined, rooms).place).toBe("tasks");
      expect(whereOf(turn, [tool("system_state")], undefined, rooms).place).toBe("chats");
    });

    it("stands a card at the gate, amber, whatever the steps say", () => {
      const needs: Row = { ...turn, group: "needs" };
      const card = { id: 1, tool: "mcp__filesystem__write_file", sentence: "Write a file" } as Approval;
      expect(whereOf(needs, [tool("memory_read")], card, rooms)).toEqual({ place: "gate", doing: "Waiting for you: Write a file", tone: "wait" });
    });

    it("keeps a plan with no card at home, still waiting", () => {
      expect(whereOf({ ...turn, group: "needs" }, [], undefined, rooms)).toMatchObject({ place: "chats", tone: "wait" });
    });

    it("stops a refused call at the gate, in the refused colour's tone", () => {
      expect(whereOf(turn, [tool("mcp__filesystem__write_file", "refused")], undefined, rooms)).toMatchObject({ place: "gate", tone: "stop" });
    });

    it("goes home to think after a call", () => {
      const think = { seq: 2, kind: "model_call", ts: 2 } as unknown as TraceStep;
      expect(whereOf(turn, [tool("mcp__filesystem__read_file"), think], undefined, rooms)).toEqual({ place: "chats", doing: "Thinking", tone: "run" });
    });
  });

  describe("the names", () => {
    it("sends a background task with no conversation to Tasks", () => {
      expect(homeOf({ kind: "child" })).toBe("tasks");
      expect(homeOf({ kind: "child", session: "s" })).toBe("chats");
    });
  });
});
