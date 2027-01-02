/* EVERY ROW THE CHAT CALLS "REFUSED" IS LISTED UNDER ACTIVITY › REFUSED AND COUNTED IN ITS FIGURE (#138): one word on the row, `outcome` (`core/outcome.py`), read by `isRefusal` in `kernel/lib/calls.ts`
 * and nowhere re-derived from `allowed` or `status`. A refusal is `refused` or `sent_back`; a card (`held`) and a park (`parked`) are not. The server holds its half to the same rows
 * (`tests/api/test_events_refusals.py`, `GET /events?refused=1`). A call the loop refused instead of asking, or the reviewer sent back, has only an "asked" line at the gateway: the console's own ledger line says what became of it, once. */
import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import Activity from "../src/surfaces/activity/Activity";
import { deriveCalls } from "../src/surfaces/activity/callRows";
import { readAudit } from "../src/surfaces/activity/Log";
import { callsOf, isRefusal, isWait, outcomeOf } from "../src/kernel/lib/calls";
import { receiptOf } from "../src/surfaces/chat/receiptFacts";
import { traceRows } from "../src/surfaces/chat/traceRows";
import type { CallOutcome } from "../src/contract/wire";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const NOON = new Date(2026, 10, 5, 13, 0).getTime();
const TOLD = "Denied by policy [may-not-leave-box]: health may not leave the box";
const SENT_BACK = "Not run. A reviewer challenged this call: it does not match what you asked. Revise your approach.";

type Row = { case: string; outcome: CallOutcome; status: string | null; allowed: number | null; refused: boolean };
const rows: Row[] = [
  { case: "refused by the safety check", outcome: "refused", status: "denied", allowed: 0, refused: true },
  { case: "sent back by the reviewer, so it never ran", outcome: "sent_back", status: "challenged", allowed: 0, refused: true },
  { case: "refused with no status written", outcome: "refused", status: null, allowed: 0, refused: true },
  { case: "held on a card for the owner", outcome: "held", status: "needs_approval", allowed: 0, refused: false },
  { case: "parked for the owner's morning", outcome: "parked", status: "parked", allowed: 0, refused: false },
  { case: "ran", outcome: "ran", status: "ok", allowed: 1, refused: false },
  { case: "ran and failed on its own", outcome: "failed", status: "error", allowed: 1, refused: false },
  { case: "stepped over because the owner spoke", outcome: "skipped", status: "skipped", allowed: null, refused: false },
  { case: "a held-back tool only loaded", outcome: "loaded", status: "loaded", allowed: null, refused: false },
  { case: "no gate decision recorded", outcome: "ran", status: "ok", allowed: null, refused: false },
];

const asEvent = (row: Row, n: number) => ({ id: n + 1, kind: "tool_call", ts: NOON - 60_000 + n, trace_id: "t1", span_id: `e${n}`, tool: "mcp__browser__browser_navigate", ns: "work",
  outcome: row.outcome, allowed: row.allowed, status: row.status, says: row.refused ? TOLD : "" });
let events: ReturnType<typeof asEvent>[];
let gateway: Record<string, unknown[]>;
let cards: unknown[];

/** `GET /events?refused=1` as the server answers it: the rows whose outcome is a refusal (`tests/api/test_events_refusals.py` holds the server to the same table), newest first. */
function door(path: string) {
  const query = new URLSearchParams(path.split("?")[1]);
  const match = events.filter((e) => query.get("refused") === "1" && ["refused", "sent_back"].includes(e.outcome));
  return { events: match, total: match.length };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOON });
  events = [];
  gateway = { deny: [], need_approval: [], all: [] };
  cards = [];
  mocks.api.mockImplementation((path: string) => {
    if (path.startsWith("/audit?")) {
      const which = /decision=(\w+)/.exec(path)?.[1] ?? "all";
      return Promise.resolve({ lines: gateway[which] ?? [], total: (gateway[which] ?? []).length });
    }
    if (path.startsWith("/events?")) return Promise.resolve(door(path));
    if (path.startsWith("/runs")) return Promise.resolve({ items: [{ trace_id: "t1", raw_prompt: "Open the page", started_ts: NOON - 300_000, status: "ok", conversation_id: "c1" }], total: 1 });
    if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: cards, total: cards.length, limit: 100, cursor: null });
    if (path.startsWith("/approvals")) return Promise.resolve([]);
    if (path.startsWith("/plugins")) return Promise.resolve([]);
    if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0 });
    return Promise.resolve({});
  });
});
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); });

const shown = async (show: "all" | "asked" | "refused") =>
  deriveCalls({ lines: (await readAudit(show, null)).lines ?? [], cards: cards as never, runs: [{ trace_id: "t1", raw_prompt: "Open the page", started_ts: NOON - 300_000, status: "ok" }], show });

describe("one rule for a refused call", () => {
  it("keeps the waits the server keeps: a card and a park, and no other row", () => {
    expect(rows.filter(isWait).map((row) => row.outcome)).toEqual(["held", "parked"]);
  });

  it.each(rows.map((row) => [row.case, row] as const))("%s", (_case, row) => {
    expect(isRefusal(row)).toBe(row.refused);
    expect(outcomeOf({ tool: "web_fetch", outcome: row.outcome }).word === "Refused", "the chat says Refused of exactly these").toBe(row.refused);
  });

  it("counts the table the same in the Steps block, the receipt and the Refused reading", async () => {
    const wanted = rows.filter((row) => row.refused).length;
    const steps = rows.map((row, n) => ({ kind: "tool_call", span_id: `e${n}`, tool: "web_fetch", outcome: row.outcome, allowed: row.allowed, status: row.status }));
    expect(callsOf(steps as never).filter((call) => outcomeOf(call).word === "Refused")).toHaveLength(wanted);
    expect(receiptOf(steps as never, null, null, false).refused).toBe(wanted);
    events = rows.map(asEvent);
    expect(await shown("refused")).toHaveLength(wanted);
  });

  it("lists every refused row, whatever its status, in the Refused reading and counts it in the status line's figure", async () => {
    events = rows.map(asEvent);
    const wanted = rows.filter((row) => row.refused).length;
    expect(wanted).toBeGreaterThan(1);
    render(
      <MemoryRouter initialEntries={["/activity/refused"]}>
        <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
      </MemoryRouter>);
    await act(async () => {});
    await waitFor(() => expect(screen.getByRole("status", { name: "status" }).textContent).toContain(`${wanted} refused`));
    expect(await screen.findAllByTestId("call")).toHaveLength(wanted);
  });
});

describe("a step a task parked for the morning", () => {
  /* It carries `allowed: 0` like a refusal, and the run view once called it "refused". */
  it("reads parked, becomes a morning card, in the run view's trace: asking the owner, in no stop hue", () => {
    const parked = { seq: 1, kind: "tool_call", ts: 1, span_id: "p1", parent_id: null, tool: "web_fetch", input: null, says: "", outcome: "parked", allowed: 0, status: "parked", latency_ms: 0, step: 1 };
    const { rows } = traceRows([{ seq: 0, kind: "prompt", ts: 0, text: "go" }, parked] as never, "normal");
    const row = rows.find((r) => r.kind === "tool")!;
    expect(row.verdict).toBe("parked · becomes a morning card");
    expect([row.stop, row.needs]).toEqual([false, true]);
  });
});

describe("a call the loop refused or the reviewer sent back, which the gateway wrote only an asked line for", () => {
  const asked = { ts_ms: NOON - 61_000, trace_id: "t1", span_id: "e0", tool: "mcp__browser__browser_navigate", decision: "need_approval", known: true };

  it("is one refused row, in the console's words, and no asked row beside it", async () => {
    gateway.need_approval = [asked];
    gateway.all = [asked];
    events = [{ ...asEvent({ case: "", outcome: "sent_back", status: "challenged", allowed: 0, refused: true }, 0), says: SENT_BACK }];
    const [only, ...more] = await shown("refused");
    expect(more).toHaveLength(0);
    expect(only).toMatchObject({ kind: "refused", tool: "browser_navigate" });
    expect(only!.sub).toContain("A reviewer challenged this call");
    expect(only!.sub).not.toMatch(/mcp__/);
    expect(await shown("all")).toHaveLength(1);
  });

  it("stays one row when the owner answered the card: the card's own words, not a second row", async () => {
    gateway.need_approval = [asked];
    gateway.all = [asked];
    cards = [{ id: 9, span_id: "e0", trace_id: "t1", decided_at: NOON - 30_000, decision: "denied", requested_at: NOON - 40_000 }];
    events = [asEvent({ outcome: "refused", case: "", status: "denied", allowed: 0, refused: true }, 0)];
    const found = await shown("refused");
    expect(found).toHaveLength(1);
    expect(found[0]).toMatchObject({ kind: "asked", tag: { tone: "stop" } });
  });

  it("is one row, the gateway's, when the gateway refused it", async () => {
    const deny = { ...asked, decision: "deny", rule: "may-not-leave-box", plain: "health may not leave the box" };
    gateway.deny = [deny];
    gateway.all = [deny];
    events = [asEvent({ outcome: "refused", case: "", status: "denied", allowed: 0, refused: true }, 0)];
    expect(await shown("refused")).toHaveLength(1);
    expect(await shown("all")).toHaveLength(1);
  });
});

describe("which card, paid allow and refusal belong to which call", () => {
  const TOOL = "mcp__browser__browser_navigate";
  const asked = (trace: string | null, over: object = {}) => ({ ts_ms: NOON - 70_000, trace_id: trace, span_id: "c1", tool: TOOL, decision: "need_approval", known: true, ...over });
  const own = (trace: string, ts: number) => ({ ts_ms: ts, trace_id: trace, span_id: "c1", tool: TOOL, decision: "deny", known: true, fromEvents: true as const, plain: "The loop refused it" });
  const card = (trace: string | null, over: object = {}) => ({ id: 9, span_id: "c1", trace_id: trace, decision: "approved", scope: "once", tool: TOOL, requested_at: NOON - 69_000, decided_at: NOON - 50_000, ...over });
  const derive = (lines: object[], cards: object[]) => deriveCalls({ lines: lines as never, cards: cards as never, runs: [], show: "all" });

  it("never lets another trace's card, with the same provider call id, settle this trace's refusal", () => {
    const found = derive([asked("t1"), own("t1", NOON - 60_000)], [card("t2")]);
    expect(found).toHaveLength(1);
    expect(found[0]).toMatchObject({ kind: "refused", plain: "The loop refused it" });
  });

  it("never lets another trace's paid allow turn this trace's asked row into a ran one", () => {
    const paid = { ts_ms: NOON - 49_000, trace_id: "t2", span_id: "c1", tool: TOOL, decision: "allow", approval_id: "9", known: true };
    const found = derive([asked("t1"), paid], []);
    expect(found.find((call) => call.trace === "t1")).toMatchObject({ kind: "asked", ran: null });
  });

  it("still matches an audit line with no trace to the card that names its span, and a card with no trace to the line", () => {
    expect(derive([asked(null)], [card("t1")])[0]).toMatchObject({ kind: "asked", tag: { words: "allowed once" } });
    expect(derive([asked("t1")], [card(null)])[0]).toMatchObject({ kind: "asked", tag: { words: "allowed once" } });
  });

  it("shows a refusal recorded after the owner's yes as refused: the later word stands, not the card's", () => {
    const paid = { ts_ms: NOON - 49_000, trace_id: "t1", span_id: "c1", tool: TOOL, decision: "allow", approval_id: "9", known: true };
    const found = derive([asked("t1"), paid, own("t1", NOON - 48_000)], [card("t1")]);
    expect(found).toHaveLength(1);
    expect(found[0]).toMatchObject({ kind: "refused", plain: "The loop refused it", ran: false });
  });

  it("keeps the card's row when the refusal came before the owner's answer, and an owner's own no after it", () => {
    expect(derive([asked("t1"), own("t1", NOON - 60_000)], [card("t1")])[0]).toMatchObject({ kind: "asked" });
    const no = derive([asked("t1"), own("t1", NOON - 40_000)], [card("t1", { decision: "denied", scope: null })]);
    expect(no).toHaveLength(1);
    expect(no[0]).toMatchObject({ kind: "asked", tag: { tone: "stop" } });
  });
});
