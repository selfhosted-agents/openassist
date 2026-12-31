/* A call the console refused before it reached the gateway (a task name no one could file, a tool this chat was not offered, a connector whose room is down) is a refusal
 * the chat shows ("Refused / did not run") and the gateway's own log has no line for. Activity's Refused reading and its "N refused" figure count it too, once: a call the
 * gateway also wrote a line for is not counted twice, and the Asked reading reads no events. Driven through the real `readAudit`; only the door's answers are faked. */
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
const event = (over: Record<string, unknown> = {}) => ({ ts: NOON - 60_000, trace_id: "t1", span_id: "e1", tool: "create_standing_task", ns: "work", allowed: 0, status: "denied", says: TOLD, ...over });
const gateway = (over: Record<string, unknown> = {}) => ({ ts_ms: NOON - 120_000, tool: "mcp__filesystem__read_file", decision: "deny", rule: "no-secret-paths", span_id: "g1", trace_id: "t1", known: true, ...over });

let lines: Record<string, unknown[]>;
let events: unknown[];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOON });
  lines = { deny: [], need_approval: [], all: [] };
  events = [];
  mocks.api.mockImplementation((path: string) => {
    if (path.startsWith("/audit?")) {
      const which = /decision=(\w+)/.exec(path)?.[1] ?? "all";
      return Promise.resolve({ lines: lines[which] ?? [], total: (lines[which] ?? []).length });
    }
    if (path.startsWith("/events?")) return Promise.resolve({ events });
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
    mocks.api.mockImplementation((path: string) => path.startsWith("/events?") ? Promise.resolve({ events: [event({ ts: NOON - 9_000_000, span_id: "old" }), event({ span_id: "new" })] })
      : Promise.resolve({ lines: [gateway()], total: 900, truncated: true }));
    const refused = calls(await readAudit("refused", null), "refused").filter((c) => c.tool === "create_standing_task");
    expect(refused).toHaveLength(1);
  });

  it("reads no events for the Asked reading, and a connector's own address lists only that connector's refusals", async () => {
    events = [event(), event({ span_id: "e2", tool: "mcp__filesystem__write_file" })];
    await readAudit("asked", null);
    expect(asked("/events")).toHaveLength(0);
    const own = calls(await readAudit("refused", "filesystem"), "refused");
    expect(own.map((c) => c.tool)).toEqual(["write_file"]);
  });

  it("says the refusal in the event's own words when it carries no rule, under a rule of its own", async () => {
    events = [event({ says: "Refused: the connector's room did not start." })];
    const [call] = calls(await readAudit("refused", null), "refused");
    expect(call!.rule).toBe("before-the-gate");
    expect(call!.sub).toContain("the connector's room did not start");
  });

  it("still lists the gateway's own lines when the events cannot be read", async () => {
    lines.deny = [gateway()];
    mocks.api.mockImplementation((path: string) => path.startsWith("/events?") ? Promise.reject(new Error("events are down"))
      : Promise.resolve({ lines: path.includes("decision=deny") ? [gateway()] : [], total: 1 }));
    expect(calls(await readAudit("refused", null), "refused").map((c) => c.tool)).toEqual(["read_file"]);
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
});
