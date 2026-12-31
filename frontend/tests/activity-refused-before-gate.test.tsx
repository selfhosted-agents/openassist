/* A call the console refused before it reached the gateway (a task name no one could file, a tool this chat was not offered, a connector whose room is down) is a refusal
 * the chat shows ("Refused / did not run") and the gateway's own log has no line for. Activity's Refused reading and its "N refused" figure count it too, once: a call the
 * gateway also wrote a line for is not counted twice, and the Asked reading reads no events. Driven through the real `readAudit`; only the door's answers are faked, and `/events` is
 * answered as the door does (`core/views/reads/charts.py`, pinned by `tests/api/test_events_refusals.py`): the connector and the window are filtered before the page is cut, `total` counts
 * every match, and a denied call carries `says`. */
import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import Activity from "../src/surfaces/activity/Activity";
import { deriveCalls } from "../src/surfaces/activity/callRows";
import { readAudit } from "../src/surfaces/activity/Log";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const NOON = new Date(2026, 10, 5, 13, 0).getTime();
const TOLD = "Denied by policy [confinement]: create_standing_task cannot run with the name '!!!': a task name needs at least one letter or digit, like \"daily_summary\". Give it a name and call again — no approval was asked.";
const event = (over: Record<string, unknown> = {}) => ({ id: 1, kind: "tool_call", ts: NOON - 60_000, trace_id: "t1", span_id: "e1", tool: "create_standing_task", ns: "work", allowed: 0, status: "denied", says: TOLD, ...over });
const gateway = (over: Record<string, unknown> = {}) => ({ ts_ms: NOON - 120_000, tool: "mcp__filesystem__read_file", decision: "deny", rule: "no-secret-paths", span_id: "g1", trace_id: "t1", known: true, ...over });

let lines: Record<string, unknown[]>;
let events: ReturnType<typeof event>[];

/** `GET /events?refused=1` as the door answers it (`core/runs/toolrefused.sql`): newest first, only the calls refused (`allowed` 0, no wait), `plugin` and `since_ms` filter before `limit` cuts, `total` is every match. */
function door(path: string) {
  const query = new URLSearchParams(path.split("?")[1]);
  const plugin = query.get("plugin"), since = Number(query.get("since_ms") || 0), limit = Number(query.get("limit") || 100);
  const match = events.filter((e) => query.get("refused") === "1" && e.allowed === 0 && !["needs_approval", "parked"].includes(e.status) && (!plugin || e.tool.startsWith(`mcp__${plugin}__`)) && e.ts >= since).sort((a, b) => b.ts - a.ts);
  return { events: match.slice(0, limit), total: match.length };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOON });
  lines = { deny: [], need_approval: [], all: [] };
  events = [];
  mocks.api.mockImplementation((path: string) => {
    if (path.startsWith("/audit?")) {
      const which = /decision=(\w+)/.exec(path)?.[1] ?? "all";
      return Promise.resolve({ lines: lines[which] ?? [], total: (lines[which] ?? []).length });
    }
    if (path.startsWith("/events?")) return Promise.resolve(door(path));
    if (path.startsWith("/runs")) return Promise.resolve({ items: [{ trace_id: "t1", raw_prompt: "Make me a daily summary", started_ts: NOON - 300_000, status: "ok", conversation_id: "c1" }], total: 1 });
    if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 100, cursor: null });
    if (path.startsWith("/approvals")) return Promise.resolve([]);
    if (path.startsWith("/plugins")) return Promise.resolve([]);
    if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0 });
    return Promise.resolve({});
  });
});
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); });

const calls = (audit: Awaited<ReturnType<typeof readAudit>>, show: "all" | "asked" | "refused") =>
  deriveCalls({ lines: audit.lines ?? [], cards: [], runs: [{ trace_id: "t1", raw_prompt: "Make me a daily summary", started_ts: NOON - 300_000, status: "ok" }], show });
const asked = (prefix: string) => mocks.api.mock.calls.filter(([p]) => String(p).startsWith(prefix));

describe("a refusal before the gate", () => {
  it("is a refused call in the Refused reading, with the sentence the chat was told and no gateway line behind it", async () => {
    events = [event()];
    const found = calls(await readAudit("refused", null), "refused");
    expect(found.map((c) => [c.tool, c.kind, c.rule, c.trace])).toEqual([["create_standing_task", "refused", "confinement", "t1"]]);
    expect(found[0]!.sub).toContain("a task name needs at least one letter or digit");
    expect(found[0]!.sub).not.toContain("Denied by policy");
  });

  it("is listed under All as well, beside what the gateway wrote, newest first", async () => {
    lines.all = [gateway()];
    events = [event()];
    expect(calls(await readAudit("all", null), "all").map((c) => c.tool)).toEqual(["create_standing_task", "read_file"]);
  });

  it("is not counted twice when the gateway wrote a line for the same call", async () => {
    lines.deny = [gateway({ span_id: "e1", tool: "create_standing_task" })];
    events = [event()];
    expect(calls(await readAudit("refused", null), "refused")).toHaveLength(1);
  });

  it("is not counted when it is older than the oldest gateway line of a log cut short: the gateway may have written that one", async () => {
    events = [event({ ts: NOON - 9_000_000, span_id: "old" }), event({ span_id: "new" })];
    mocks.api.mockImplementation((path: string) => path.startsWith("/events?") ? Promise.resolve(door(path)) : Promise.resolve({ lines: [gateway()], total: 900, truncated: true }));
    const refused = calls(await readAudit("refused", null), "refused").filter((c) => c.tool === "create_standing_task");
    expect(refused.map((c) => c.key)).toHaveLength(1);
    expect(asked("/events")[0]![0]).toContain(`since_ms=${NOON - 120_000}`);
  });

  it("reads no events for the Asked reading, and a connector's own address lists only that connector's refusals", async () => {
    events = [event(), event({ span_id: "e2", tool: "mcp__filesystem__write_file" })];
    await readAudit("asked", null);
    expect(asked("/events")).toHaveLength(0);
    const own = calls(await readAudit("refused", "filesystem"), "refused");
    expect(own.map((c) => c.tool)).toEqual(["write_file"]);
    expect(asked("/events")[0]![0]).toContain("plugin=filesystem");
  });

  it("is a connector's own refusal even when 200 newer refusals belong to other connectors: the connector is filtered before the page is cut", async () => {
    events = [event({ span_id: "mine", tool: "mcp__filesystem__write_file", ts: NOON - 500_000 }),
      ...Array.from({ length: 205 }, (_, n) => event({ span_id: `g${n}`, tool: "mcp__gmail__send", ts: NOON - 100_000 + n }))];
    const own = await readAudit("refused", "filesystem");
    expect(calls(own, "refused").map((c) => c.tool)).toEqual(["write_file"]);
    expect(own.truncated).toBeFalsy();
  });

  it("says the window cut it when more than 200 refusals were wanted, so a count from it is a floor", async () => {
    events = Array.from({ length: 205 }, (_, n) => event({ span_id: `g${n}`, ts: NOON - 100_000 + n }));
    const all = await readAudit("refused", null);
    expect(calls(all, "refused")).toHaveLength(200);
    expect(all.truncated).toBe(true);
  });

  it("is told apart by its trace as well as its span: a provider reuses call ids between traces", async () => {
    lines.deny = [gateway({ span_id: "call_1", trace_id: "t-gateway", tool: "create_standing_task" })];
    events = [event({ span_id: "call_1", trace_id: "t-other" })];
    expect(calls(await readAudit("refused", null), "refused")).toHaveLength(2);
    events = [event({ span_id: "call_1", trace_id: "t-gateway" })];
    expect(calls(await readAudit("refused", null), "refused")).toHaveLength(1);
  });

  it("is not counted a second time against a gateway line that names no trace", async () => {
    lines.deny = [gateway({ span_id: "call_1", trace_id: null, tool: "create_standing_task" })];
    events = [event({ span_id: "call_1", trace_id: "t1" })];
    expect(calls(await readAudit("refused", null), "refused")).toHaveLength(1);
  });

  it("says the refusal in the event's own words when it carries no rule, under a rule of its own", async () => {
    events = [event({ says: "Refused: the connector's room did not start." })];
    const [call] = calls(await readAudit("refused", null), "refused");
    expect(call!.rule).toBe("before-the-gate");
    expect(call!.sub).toContain("the connector's room did not start");
  });

  it("still lists the gateway's own lines when the events cannot be read, and says they could not", async () => {
    lines.deny = [gateway()];
    mocks.api.mockImplementation((path: string) => path.startsWith("/events?") ? Promise.reject(new Error("events are down"))
      : Promise.resolve({ lines: path.includes("decision=deny") ? [gateway()] : [], total: 1 }));
    const read = await readAudit("refused", null);
    expect(calls(read, "refused").map((c) => c.tool)).toEqual(["read_file"]);
    expect(read.missed).toBe("events are down");
  });

  it("raises the status line's N refused, and ends 'Nothing has been refused.' on the Refused reading", async () => {
    events = [event()];
    render(
      <MemoryRouter initialEntries={["/activity/refused"]}>
        <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
      </MemoryRouter>);
    await act(async () => {});
    await waitFor(() => expect(screen.getByRole("status", { name: "status" }).textContent).toMatch(/1 refused/));
    expect(screen.queryByText("Nothing has been refused.")).toBeNull();
    expect(await screen.findByText("create_standing_task")).toBeTruthy();
  });

  it("reads the refusals as 'not all read' when /events fails: no 'Nothing has been refused.' and no figure for the count", async () => {
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/events?")) return Promise.reject(new Error("events are down"));
      if (path.startsWith("/audit?")) return Promise.resolve({ lines: [], total: 0 });
      if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
      if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 100, cursor: null });
      if (path.startsWith("/approvals") || path.startsWith("/plugins")) return Promise.resolve([]);
      return Promise.resolve({ cost: 0 });
    });
    render(
      <MemoryRouter initialEntries={["/activity/refused"]}>
        <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
      </MemoryRouter>);
    await act(async () => {});
    expect((await screen.findByTestId("refusals-unread")).textContent).toContain("events are down");
    expect(screen.queryByText("Nothing has been refused.")).toBeNull();
    expect(screen.getByText("Nothing found, but not everything could be read.")).toBeTruthy();
    expect(screen.getByRole("status", { name: "status" }).textContent).not.toMatch(/refused/);
  });

  it("keeps the gateway's rows on screen when /events fails, with the alert above them and no refused figure", async () => {
    lines.deny = [gateway()];
    const answer = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => path.startsWith("/events?") ? Promise.reject(new Error("events are down")) : answer(path));
    render(
      <MemoryRouter initialEntries={["/activity/refused"]}>
        <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
      </MemoryRouter>);
    await act(async () => {});
    expect(await screen.findByText("read_file")).toBeTruthy();
    expect(screen.getByTestId("refusals-unread")).toBeTruthy();
    expect(screen.getByRole("status", { name: "status" }).textContent).not.toMatch(/refused/);
  });

  it("prints the refused figure as a floor when the window cut refusals", async () => {
    events = Array.from({ length: 205 }, (_, n) => event({ span_id: `g${n}`, ts: NOON - 100_000 + n }));
    render(
      <MemoryRouter initialEntries={["/activity/refused"]}>
        <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
      </MemoryRouter>);
    await act(async () => {});
    await waitFor(() => expect(screen.getByRole("status", { name: "status" }).textContent).toMatch(/200\+ refused/));
  });
});
