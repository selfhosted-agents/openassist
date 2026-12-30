/* Parked for you holds the night's morning cards (docs/specs/park-resume.md, "What the card says"): each is a call a task's run kept for the owner, drawn from the
 * sentinel's own list (`GET /parked`), grouped by task, with Allow once, Deny and Details and nothing else. THE CONTROLS: a tap sends the fingerprint
 * the card showed and nothing more; no "for this task", no "Always allow", no "every run", no bulk; the count in the lede is `/parked`'s, and the
 * queue's rows for these cards are not counted or drawn twice; a read that failed says so; a decided card says the agent's own words. */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import { setHoldMs, undoHold } from "../src/kernel/lib/decidehold";
import Today from "../src/surfaces/today/Today";

const NOON = new Date(2026, 10, 5, 13, 4).getTime();
const HOUR = 3_600_000;
const park = (id: string, task: string, over: Record<string, unknown> = {}) => ({
  id, approval_id: Number(id.replace(/\D/g, "")), task, run_trace: `task-leg:${task}-1`, plugin: "github", tool: "create_issue", wire_tool: "mcp__github__create_issue",
  action: `create_issue: title ${id}`, why: "create_issue files an issue, and this machine asks first", rule: "irreversible-needs-approval", sources: [], read_something: false,
  parked_ms: NOON - 5 * HOUR, expires_ms: NOON + 60 * HOUR, age_ms: 5 * HOUR, state: "waiting", off_now: false, runnable: true, report: null, ...over,
});
const row = (c: ReturnType<typeof park>, over: Record<string, unknown> = {}) => ({
  id: c.approval_id, trace_id: c.run_trace, tool: c.wire_tool, plugin: "github", kind: "plugin_tool", rule: c.rule, requested_at: c.parked_ms, decided_at: null,
  content_sha256: `sha-${c.id}`, preview_verified: true, scopes: ["once"],
  parked: { id: c.id, task: c.task, plugin: "github", tool: "create_issue", parked_ms: c.parked_ms, expires_ms: c.expires_ms, sources: [], read_something: false, runnable: true },
  ...over,
});
const NIGHT = (cards: ReturnType<typeof park>[], over: Record<string, unknown> = {}) => ({
  version: 1, readable: true, says: "", waiting: cards.length, cards, recent: [], refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] }, ...over,
});
const FILES = { name: "filesystem", title: "Filesystem", state: "installed" };

function serve(night: unknown, approvals: unknown[] = [], fail: string[] = []) {
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (init?.method === "POST") return Promise.resolve({ status: "performing" });
    const name = path.startsWith("/parked") ? "parked" : path.startsWith("/approvals?state=paused") ? "paused" : path.startsWith("/approvals") ? "approvals" : path.startsWith("/plugins") ? "plugins"
      : path.startsWith("/audit") ? "ran" : path.startsWith("/ledger") ? "ledger" : path.startsWith("/settings") ? "levers" : path.startsWith("/memory/changes") ? "changes"
      : path.startsWith("/spaces") ? "spaces" : path.startsWith("/today/slept") ? "slept" : path.startsWith("/today/strip") ? "strip" : path.startsWith("/analyst") ? "analyst" : path.startsWith("/schedule") ? "schedule"
      : path.startsWith("/runs") ? "runs" : "chain";
    if (fail.includes(name)) return Promise.reject(new Error(`${name} is down`));
    const reads: Record<string, unknown> = {
      parked: night, approvals, paused: [], plugins: [FILES], ran: { total: 0 }, ledger: { cost: 0 }, levers: { settings: [] }, changes: { since: 0, changes: 0 }, spaces: [],
      slept: { from_ms: NOON - 15 * HOUR, to_ms: NOON - 6 * HOUR, runs: [] }, strip: { items: [] }, analyst: { state: "none", run: null, findings: [] }, schedule: { jobs: [] }, runs: { items: [] }, chain: { chain: [], answers_now: null },
    };
    return Promise.resolve(reads[name]);
  });
}

async function open() {
  const view = render(
    <MemoryRouter initialEntries={["/today"]}>
      <Routes><Route path="/today" element={<Today />} /><Route path="*" element={<p>elsewhere</p>} /></Routes>
    </MemoryRouter>);
  await act(async () => {});
  return view;
}
const parkedFor = () => screen.getByRole("region", { name: "Parked for you" });
const slept = () => screen.getByRole("region", { name: "While you slept" });
const posts = () => mocks.api.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method === "POST");

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); setHoldMs(0); });
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); setHoldMs(4000); });

describe("the morning cards on Today", () => {
  const A1 = park("park-1", "receipts_filer"), A2 = park("park-2", "receipts_filer"), B = park("park-3", "nightly_backup_check", { sources: ["web_fetch https://status.example.org/"], read_something: true });

  it("are one card for each call the night parked, grouped by task, with Allow once, Deny and Details and nothing else", async () => {
    serve(NIGHT([A1, A2, B]), [row(A1), row(A2), row(B)]);
    await open();
    const groups = within(parkedFor()).getAllByTestId("morning-group");
    expect(groups.map((g) => g.querySelector("p")!.textContent)).toEqual(["Receipts filer · 2 steps parked", "Nightly backup check · 1 step parked"]);
    const cards = within(parkedFor()).getAllByTestId("morning-card");
    expect(cards).toHaveLength(3);
    for (const card of cards) {
      expect(within(card).getAllByRole("button").map((b) => b.textContent)).toEqual(["Allow once", "Deny"]);
      expect(within(card).getByRole("link", { name: "Details" }).getAttribute("href")).toMatch(/^\/approvals\?card=\d+$/);
      expect(within(card).getByRole("link", { name: "Details" }).className, "44 wide as well as high, the word kept at the right edge").toMatch(/min-h-11.*min-w-11.*justify-end/);
      expect(within(card).getByText("Parked")).toBeTruthy();
    }
    const text = parkedFor().textContent!;
    for (const never of ["For this task", "Always", "every run", "Allow all", "Approve all", "Edit"]) expect(text).not.toContain(never);
  });

  it("are headlined as the Approvals page headlines them: the guard's sentence for the call, with the consequence in it, and not the tool's bare name", async () => {
    serve(NIGHT([A1]), [row(A1, { sentence: "Creates an issue at example.org/a — can't be undone." })]);
    await open();
    const card = parkedFor().querySelector("[data-park='park-1']") as HTMLElement;
    expect(card.querySelector("b")!.textContent).toBe("Creates an issue at example.org/a — can't be undone.");
    expect(within(card).queryByTestId("morning-unclear")).toBeNull();
  });

  it("keeps the safety check's can't-tell as the line under a plain question made from the tool's name, and never draws the machine's own Uses sentence", async () => {
    serve(NIGHT([B]), [row(B, { sentence: "Uses create issue on title park-3 — this machine can't tell what it does.", preview: { kind: "tool_call", tool: "mcp__github__create_issue", action: "title park-3" } })]);
    await open();
    const card = parkedFor().querySelector("[data-park='park-3']") as HTMLElement;
    expect(card.querySelector("b")!.textContent).toMatch(/^Create issue.*\?$/);
    expect(card.querySelector("b")!.textContent).not.toMatch(/^Uses|can't tell/);
    expect(within(card).getByTestId("morning-unclear").textContent).toMatch(/can't tell what it does/);
  });

  it("are full width, one under another, with Allow once and Deny as 44 px buttons", async () => {
    serve(NIGHT([A1, A2]), [row(A1), row(A2)]);
    await open();
    const grid = within(parkedFor()).getAllByTestId("morning-card")[0]!.parentElement!;
    expect(grid.className).toContain("grid-cols-1");
    expect(grid.className).not.toContain("grid-cols-2");
    const allow = within(parkedFor()).getAllByRole("button", { name: "Allow once" })[0]!;
    const deny = within(parkedFor()).getAllByRole("button", { name: "Deny" })[0]!;
    expect(allow.className).toContain("h-11");
    expect(deny.className).toContain("h-11");
  });

  it("do not have the same task said again beside them as a brief row: Ready, 1 step parked, Open brief", async () => {
    const jobs = [{ name: "receipts_filer", authored: true, enabled: true, deliver: ["today"], last_status: "ok", last_trace_id: "r1" },
      { name: "other_task", authored: true, enabled: true, deliver: ["today"], last_status: "ok", last_trace_id: "r2" }];
    serve(NIGHT([A1]), [row(A1)]);
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => path.startsWith("/schedule") ? Promise.resolve({ jobs })
      : path.startsWith("/today/slept") ? Promise.resolve({ from_ms: NOON - 15 * HOUR, to_ms: NOON - 6 * HOUR, runs: [{ job: "receipts_filer", trace_id: "r1" }, { job: "other_task", trace_id: "r2" }] })
      : path.startsWith("/runs") ? Promise.resolve({ items: [{ trace_id: path.includes("other_task") ? "r2" : "r1", status: "ok", parked_open: path.includes("other_task") ? 0 : 1, output: "done", started_ts: NOON - HOUR, ended_ts: NOON - HOUR }] })
      : base(path, init));
    await open();
    const briefs = screen.getAllByTestId("brief").map((b) => b.getAttribute("aria-label"));
    expect(briefs).toEqual(["Other task"]);
    expect(within(parkedFor()).getAllByTestId("morning-card")).toHaveLength(1);
  });

  it("show the call exactly as the file says it, why it asked, and what the run read, saying so even when the names were lost", async () => {
    const unnamed = park("park-4", "nightly_backup_check", { read_something: true });
    serve(NIGHT([B, unnamed, A1]), []);
    await open();
    const [nightly, , receipts] = ["park-3", "park-4", "park-1"].map((id) => parkedFor().querySelector(`[data-park='${id}']`) as HTMLElement);
    expect(within(nightly!).getByTestId("morning-action").textContent).toBe("create_issue: title park-3");
    expect(within(nightly!).getByTestId("morning-why").textContent).toContain("this machine asks first");
    expect(within(nightly!).getByTestId("morning-read").textContent).toBe("The run had read: web_fetch https://status.example.org/");
    expect(parkedFor().querySelector("[data-park='park-4'] [data-testid=morning-read]")!.textContent).toContain("read something earlier in the night; the name of it was not kept");
    // A card that names no source does not say the run was clean.
    expect(within(receipts!).queryByTestId("morning-read")).toBeNull();
    expect(within(receipts!).queryByText(/clean|read nothing/i)).toBeNull();
  });

  it("count in the lede from the safety check's list, and the queue's rows for them are neither counted nor drawn in Needs you twice", async () => {
    const waiting = { id: 99, trace_id: "t99", tool: "mcp__github__create_issue", plugin: "github", kind: "plugin_tool", rule: "plugin-tool-asks", requested_at: NOON - 60_000, decided_at: null, sentence: "Save a draft in Gmail" };
    serve(NIGHT([A1, A2]), [row(A1), row(A2), waiting]);
    await open();
    expect(screen.getByText("Three things need you. Two are parked, both from today.")).toBeTruthy();
    const needs = screen.getByRole("region", { name: "Needs you" });
    expect(within(needs).getAllByRole("link").map((l) => l.textContent)).toEqual(expect.arrayContaining([expect.stringContaining("Save a draft in Gmail")]));
    expect(needs.textContent).not.toContain("park-1");
    expect(within(needs).queryAllByText("create_issue")).toHaveLength(0);
  });

  it("count only the cards that can be tapped: one the console has not filed yet is drawn, and is not in the rail's count, so it is not in the lede either", async () => {
    const unfiled = park("park-3", "receipts_filer", { approval_id: null });
    const waiting = { id: 99, trace_id: "t99", tool: "mcp__github__create_issue", plugin: "github", kind: "plugin_tool", rule: "plugin-tool-asks", requested_at: NOON - 60_000, decided_at: null, sentence: "Save a draft in Gmail" };
    // The rail counts the queue's rows: the one parked card that has a row and the one waiting card.
    serve(NIGHT([A1, unfiled]), [row(A1), waiting]);
    await open();
    expect(screen.getByText("Two things need you. One is parked, from today.")).toBeTruthy();
    expect(within(parkedFor()).getAllByRole("button", { name: "Allow once" })).toHaveLength(2);
  });

  it("send the fingerprint the card showed and nothing more when Allow once is tapped, and nothing at all when Details is", async () => {
    serve(NIGHT([A1]), [row(A1)]);
    await open();
    await act(async () => { fireEvent.click(within(parkedFor()).getByRole("button", { name: "Allow once" })); });
    expect(posts()).toEqual([["/approvals/1/decide", { method: "POST", body: { decision: "approve", content_sha256: "sha-park-1" } }]]);
  });

  it("send a deny that carries no fingerprint and no scope", async () => {
    serve(NIGHT([A1]), [row(A1)]);
    await open();
    await act(async () => { fireEvent.click(within(parkedFor()).getByRole("button", { name: "Deny" })); });
    expect(posts()).toEqual([["/approvals/1/decide", { method: "POST", body: { decision: "deny" } }]]);
  });

  it("say the console's own sentence when it refuses a tap, and the card stays tappable", async () => {
    serve(NIGHT([A1]), [row(A1)]);
    await open();
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => init?.method === "POST"
      ? Promise.reject(new ApiError(409, "The run is still going: this card can be tapped when it has finished.", "not_ready")) : serveRead(path));
    function serveRead(path: string) { return Promise.resolve(path.startsWith("/parked") ? NIGHT([A1]) : path.startsWith("/approvals?state=paused") ? [] : path.startsWith("/approvals") ? [row(A1)] : path.startsWith("/plugins") ? [FILES] : {}); }
    await act(async () => { fireEvent.click(within(parkedFor()).getByRole("button", { name: "Allow once" })); });
    expect((await screen.findByTestId("morning-failed")).textContent).toBe("The run is still going: this card can be tapped when it has finished.");
    expect((within(parkedFor()).getByRole("button", { name: "Allow once" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("turn Allow off for a tool turned off since the night, and say why, while Deny still works", async () => {
    const off = park("park-5", "receipts_filer", { off_now: true });
    serve(NIGHT([off]), [row(off)]);
    await open();
    const card = parkedFor().querySelector("[data-park='park-5']") as HTMLElement;
    expect((within(card).getByRole("button", { name: "Allow once" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(card).getByTestId("morning-off").textContent).toContain("Off now");
    expect((within(card).getByRole("button", { name: "Deny" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("have no Allow while the queue has no row for the card yet, or its text does not match", async () => {
    const unfiled = park("park-6", "receipts_filer", { approval_id: null });
    serve(NIGHT([unfiled, A1]), [row(A1, { preview_verified: false })]);
    await open();
    for (const id of ["park-6", "park-1"]) {
      const card = parkedFor().querySelector(`[data-park='${id}']`) as HTMLElement;
      expect((within(card).getByRole("button", { name: "Allow once" }) as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it("show what the agent reported after an allow, in its words and never a bare Done, and what it said when it did not run", async () => {
    const said = "Allowed; the agent reported: Issue #412 created in example/homelab";
    const night = NIGHT([], { recent: [
      { approval_id: 7, run_trace: "task-leg:x-1", plugin: "github", tool: "create_issue", state: "allowed", decided_ms: NOON - 600_000, says: said, action: "create_issue: title x" },
      { approval_id: 8, run_trace: "task-leg:x-1", plugin: "github", tool: "create_issue", state: "denied", decided_ms: NOON - 500_000, says: "", action: "create_issue: title y" },
      { approval_id: 9, run_trace: "task-leg:x-1", plugin: "github", tool: "create_issue", state: "left", decided_ms: NOON - 400_000, says: "", action: "create_issue: title z" },
      { approval_id: 10, run_trace: "task-leg:x-1", plugin: "github", tool: "create_issue", state: "allowed", decided_ms: NOON - 3 * 86_400_000, says: said, action: "old" },
    ] });
    serve(night, []);
    await open();
    const decided = within(slept()).getAllByTestId("morning-card");
    expect(decided).toHaveLength(2);
    expect(within(decided[0]!).getByTestId("morning-said").textContent).toBe(said);
    expect(within(decided[0]!).getByText("Allowed")).toBeTruthy();
    expect(within(decided[1]!).getByTestId("morning-said").textContent).toBe("Closed. Nothing was run.");
    // A step that lapsed (Left) ran nothing and waits for nobody: it is a line in Tasks, not a card on Today.
    expect(slept().textContent).not.toMatch(/\bLeft\b/);
    expect(slept().textContent).not.toMatch(/\bDone\b/);
    for (const card of decided) expect(within(card).queryAllByRole("button")).toHaveLength(0);

    const tried = park("park-8", "receipts_filer", { report: "Did not run: The safety check did not run this [approval-unverified]: no" });
    serve(NIGHT([tried]), [row(tried)]);
    await open();
    expect(screen.getByTestId("morning-report").textContent).toContain("Did not run: The safety check did not run this");
  });

  it("draw a card once when the read lists its id twice", async () => {
    serve(NIGHT([A1, { ...A1 }, A2]), [row(A1), row(A2)]);
    await open();
    expect(within(parkedFor()).getAllByTestId("morning-card").map((c) => c.getAttribute("data-park"))).toEqual(["park-1", "park-2"]);
    expect(screen.getByText("Two things need you, both from today.")).toBeTruthy();
  });

  const cardsOf = (name: string) => within(screen.getByRole("region", { name })).getAllByTestId("morning-card").map((c) => c.getAttribute("data-park"));

  it("say a day the cards were parked on, and not that the night parked them, when they are from before today", async () => {
    const old = park("park-5", "receipts_filer", { parked_ms: NOON - 3 * 24 * HOUR });             // Monday, and today is Thursday
    const same = park("park-7", "receipts_filer", { parked_ms: NOON - 3 * 24 * HOUR + HOUR });
    serve(NIGHT([old, same]), [row(old), row(same)]);
    await open();
    expect(cardsOf("Monday")).toEqual(["park-5", "park-7"]);
    expect(screen.queryByRole("region", { name: "Today" })).toBeNull();
    expect(screen.getByRole("heading", { level: 2, name: /Parked for you/ })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "While you slept" })).toBeNull();
    expect(screen.getByText("Two things need you, both waiting since Monday.")).toBeTruthy();
    expect(screen.getByTestId("needs-parked").textContent).toBe("The two cards waiting are above.");
    expect(document.body.textContent).not.toMatch(/overnight|while you slept/i);
  });

  it("say a single card on an older day waits since it, and never that the night parked it", async () => {
    const old = park("park-5", "receipts_filer", { parked_ms: NOON - 3 * 24 * HOUR });
    const waiting = { id: 99, trace_id: "t99", tool: "mcp__github__create_issue", plugin: "github", kind: "plugin_tool", rule: "plugin-tool-asks", requested_at: NOON - 60_000, decided_at: null, sentence: "Save a draft in Gmail" };
    serve(NIGHT([old]), [row(old), waiting]);
    await open();
    expect(screen.getByText("Two things need you. One is parked, waiting since Monday.")).toBeTruthy();
  });

  it("keep While you slept for what the night itself left, and never put it over a parked card, from today or any day", async () => {
    const decidedAt = NOON - 600_000;
    const night = NIGHT([A1, park("park-5", "receipts_filer", { parked_ms: NOON - 3 * 24 * HOUR })], { recent: [
      { approval_id: 7, run_trace: "task-leg:x-1", plugin: "github", tool: "create_issue", state: "allowed", decided_ms: decidedAt, says: "Allowed; the agent reported: done", action: "create_issue: title x" }] });
    serve(night, [row(A1)]);
    await open();
    expect(within(parkedFor()).getByRole("heading", { level: 2 }).textContent).toContain("Parked for you");
    expect(within(parkedFor()).getAllByTestId("morning-card").map((c) => c.getAttribute("data-park"))).toEqual(["park-5", "park-1"]);
    expect(within(slept()).getAllByTestId("morning-card").map((c) => c.getAttribute("data-park"))).toEqual(["7"]);        // the decided card (its approval id), and no parked card
    expect(within(slept()).queryAllByRole("button", { name: "Allow once" })).toHaveLength(0);
  });

  it("draw no While you slept over cards that were only parked", async () => {
    serve(NIGHT([A1, A2]), [row(A1), row(A2)]);
    await open();
    expect(screen.queryByRole("region", { name: "While you slept" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "While you slept" })).toBeNull();
    expect(cardsOf("Today")).toEqual(["park-1", "park-2"]);
  });

  it("put a calendar day under one heading: yesterday's 7 am and its 5 pm are both Yesterday, and 12:30 today is Today", async () => {
    const early = park("park-6", "receipts_filer", { parked_ms: NOON - 30 * HOUR });               // 7:04 am yesterday
    const late = park("park-8", "receipts_filer", { parked_ms: NOON - 20 * HOUR });                // 5:04 pm yesterday, 20 h old
    const noon = park("park-9", "receipts_filer", { parked_ms: NOON - 34 * 60_000 });
    serve(NIGHT([early, late, noon]), [row(early), row(late), row(noon)]);
    await open();
    expect(cardsOf("Yesterday")).toEqual(["park-6", "park-8"]);
    expect(cardsOf("Today")).toEqual(["park-9"]);
    expect(screen.getByText("Three things need you: two from yesterday, one from today.")).toBeTruthy();
  });

  it("start a day at the owner's midnight: a card from 12:30 am is today's, one from 11:30 pm is yesterday's", async () => {
    const after = park("park-1", "receipts_filer", { parked_ms: new Date(2026, 10, 5, 0, 30).getTime() });
    const before = park("park-2", "receipts_filer", { parked_ms: new Date(2026, 10, 4, 23, 30).getTime() });
    serve(NIGHT([before, after]), [row(before), row(after)]);
    await open();
    expect([cardsOf("Yesterday"), cardsOf("Today")]).toEqual([["park-2"], ["park-1"]]);
  });

  it("say each day's own heading and a lede that counts them, the oldest first, with the Tasks link once", async () => {
    const monday = park("park-5", "receipts_filer", { parked_ms: NOON - 3 * 24 * HOUR });
    const yesterday = park("park-6", "nightly_backup_check", { parked_ms: NOON - 30 * HOUR });
    serve(NIGHT([A1, yesterday, monday]), [row(monday), row(yesterday), row(A1)]);                  // A1 is five hours old, this morning
    await open();
    expect(within(parkedFor()).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(["Monday", "Yesterday", "Today"]);
    expect([cardsOf("Monday"), cardsOf("Yesterday"), cardsOf("Today")]).toEqual([["park-5"], ["park-6"], ["park-1"]]);
    expect(screen.getByText("Three things need you: one since Monday, one from yesterday, one from today.")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Tasks" })).toHaveLength(1);
  });

  it("fold a long day after three cards with how many more, draw every day however long the night, and count them all in the lede", async () => {
    const monday = park("park-5", "receipts_filer", { parked_ms: NOON - 3 * 24 * HOUR });
    const many = Array.from({ length: 14 }, (_, i) => park(`park-${100 + i}`, i % 2 ? "receipts_filer" : "nightly_backup_check"));
    serve(NIGHT([...many, monday]), [...many, monday].map((c) => row(c)));
    await open();
    expect(cardsOf("Monday")).toEqual(["park-5"]);                          // a day past the first six is not cut off
    expect(cardsOf("Today")).toHaveLength(3);
    const more = within(screen.getByRole("region", { name: "Today" })).getByRole("button", { name: "+11 more" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("15 things need you: one since Monday, 14 from today.")).toBeTruthy();
    fireEvent.click(more);
    expect(cardsOf("Today")).toHaveLength(14);
    fireEvent.click(within(screen.getByRole("region", { name: "Today" })).getByRole("button", { name: "Show fewer" }));
    expect(cardsOf("Today")).toHaveLength(3);
  });

  it("say what the night refused and never parked, one line, with the safety check's reasons one tap away", async () => {
    const refused = { since_ms: NOON - 86_400_000, bounds: 0, private: 1, other: 0, count: 1, items: [{ ts_ms: NOON - 4 * HOUR, task: "receipts_filer", tool: "web_search", rule: "private-data", kind: "private", run_trace: "task-leg:r-1", span_id: "toolu_x", why: "this search carries an SSN, so it is refused" }] };
    serve(NIGHT([], { refused }), []);
    await open();
    const note = screen.getByTestId("refused-overnight");
    expect(note.textContent).toContain("Refused overnight, not parked: 1 search or page read that carried private data.");
    fireEvent.click(within(note).getByRole("button", { name: "Why" }));
    expect(note.textContent).toContain("this search carries an SSN, so it is refused");
  });

  it("say a read that failed in the section's place, with Retry, and keep the cards in Needs you so none disappears", async () => {
    const waiting = row(A1);
    serve(NIGHT([]), [waiting], ["parked"]);
    await open();
    expect(await screen.findByText(/Could not read what your tasks kept for you/)).toBeTruthy();
    expect(within(parkedFor()).getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Needs you" })).getAllByRole("link").length).toBeGreaterThan(0);
  });

  it("say a folder the safety check's cards could not be read from, and draw no cards from it", async () => {
    serve(NIGHT([A1], { readable: false, says: "The safety check's parked folder could not be read: permission denied" }), [row(A1)]);
    await open();
    expect(within(parkedFor()).getByText(/Could not read what your tasks kept for you: The safety check's parked folder could not be read/)).toBeTruthy();
    expect(within(parkedFor()).queryAllByTestId("morning-card")).toHaveLength(0);
  });

  it("draw no section for a quiet night", async () => {
    serve(NIGHT([]), []);
    await open();
    expect(screen.queryByRole("region", { name: "While you slept" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Parked for you" })).toBeNull();
    expect(screen.getByText("Nothing needs you.")).toBeTruthy();
  });
});

describe("one count for what waits on you", () => {
  const A1 = park("park-1", "receipts_filer"), A2 = park("park-2", "receipts_filer");

  it("says the lede's number in Needs you too, and does not say no card is waiting while a parked one waits above", async () => {
    serve(NIGHT([A1]), [row(A1)]);
    await open();
    expect(screen.getByText("One thing needs you, from today.")).toBeTruthy();
    const needs = screen.getByRole("region", { name: "Needs you" });
    expect(within(needs).getByRole("heading", { level: 2 }).textContent).toContain("1");
    expect(within(needs).getByTestId("needs-parked").textContent).toBe("The card waiting is above.");
    expect(needs.textContent).not.toContain("No card is waiting");
  });

  it("counts the parked cards and the cards of the queue together, and says so once under the rows", async () => {
    const live = { id: 700, trace_id: "t-live", tool: "mcp__github__create_issue", plugin: "github", kind: "plugin_tool", rule: "plugin-ask", requested_at: NOON - HOUR, decided_at: null,
      content_sha256: "sha-live", preview_verified: true, scopes: ["once"], parked: null, sentence: "Create an issue" };
    serve(NIGHT([A1, A2]), [row(A1), row(A2), live]);
    await open();
    expect(screen.getByText("Three things need you. Two are parked, both from today.")).toBeTruthy();
    const needs = screen.getByRole("region", { name: "Needs you" });
    expect(within(needs).getByRole("heading", { level: 2 }).textContent).toContain("3");
    expect(within(needs).getByTestId("needs-parked").textContent).toBe("Two more cards are waiting, above.");
    expect(within(needs).getAllByRole("link").length).toBeGreaterThan(1);
  });

  it("still says nothing is waiting when nothing is, parked or not", async () => {
    serve(NIGHT([]), []);
    await open();
    const needs = screen.getByRole("region", { name: "Needs you" });
    expect(needs.textContent).toContain("No card is waiting and no connector is missing a token.");
    expect(within(needs).queryByTestId("needs-parked")).toBeNull();
  });
});

describe("a card the owner denied that the safety check has not closed", () => {
  const closing = park("park-9", "receipts_filer", { approval_id: null, closing: true });

  it("is not drawn as 'still being filed' or as waiting: it says the deny stands, offers no tap, and does not count", async () => {
    serve(NIGHT([closing]), []);
    await open();
    const card = within(parkedFor()).getByTestId("morning-card");
    expect(within(card).getByTestId("morning-closing").textContent).toBe(
      "You denied this. Nothing will run. The safety check has not confirmed closing it yet, so it stays here until it does.");
    expect(within(card).getByText("Denied")).toBeTruthy();
    expect(within(card).queryAllByRole("button")).toHaveLength(0);
    expect(card.textContent).not.toMatch(/still being filed|Parked/);
    expect(screen.getByText("Nothing needs you.")).toBeTruthy();
  });

  it("asks the night again on a clock, so it goes when the safety check is back and no chat turn is needed", async () => {
    vi.useRealTimers();
    vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"], now: NOON });
    serve(NIGHT([closing]), []);
    await open();
    const reads = () => mocks.api.mock.calls.filter(([path]) => String(path).startsWith("/parked")).length;
    const before = reads();
    await act(async () => { vi.advanceTimersByTime(8100); });
    expect(reads()).toBeGreaterThan(before);
    serve(NIGHT([]), []);
    await act(async () => { vi.advanceTimersByTime(8100); });
    expect(screen.queryByTestId("morning-closing")).toBeNull();
  });
});

describe("a card the owner has just tapped, inside its Undo time", () => {
  const A1 = park("park-1", "receipts_filer");

  /** Time that moves, so the four seconds of the hold are the real ones and the toast's Undo is a real way back. */
  const slow = () => { vi.useRealTimers(); vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"], now: NOON }); setHoldMs(4000); };

  it("says it was denied, in words, with no Parked tag and no buttons, and the deny is not sent until the time is up; Undo puts the card back", async () => {
    slow();
    serve(NIGHT([A1]), [row(A1)]);
    await open();
    await act(async () => { fireEvent.click(within(parkedFor()).getByRole("button", { name: "Deny" })); });
    const card = within(parkedFor()).getByTestId("morning-card");
    expect(within(card).getByTestId("morning-held").textContent).toBe("Denying this. Nothing will run, unless you undo it.");
    expect(within(card).getByText("Denying")).toBeTruthy();
    expect(card.textContent).not.toMatch(/Parked|still being filed/);
    expect(within(card).queryAllByRole("button")).toHaveLength(0);
    expect(posts()).toHaveLength(0);
    act(() => { undoHold(); });
    expect(within(parkedFor()).getByText("Parked")).toBeTruthy();
    expect(within(parkedFor()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Allow once", "Deny"]);
    await act(async () => { vi.advanceTimersByTime(5000); });
    expect(posts()).toHaveLength(0);
  });

  it("says an Allow once was allowed and runs in a moment, and is drawn the same way a deny is", async () => {
    slow();
    serve(NIGHT([A1]), [row(A1)]);
    await open();
    await act(async () => { fireEvent.click(within(parkedFor()).getByRole("button", { name: "Allow once" })); });
    const card = within(parkedFor()).getByTestId("morning-card");
    expect(within(card).getByTestId("morning-held").textContent).toBe("Allowing this once. It runs in a moment, unless you undo it.");
    expect(within(card).getByText("Allowing")).toBeTruthy();
    expect(card.textContent).not.toContain("Parked");
    expect(within(card).queryAllByRole("button")).toHaveLength(0);
  });
});

describe("a card whose row is not there yet", () => {
  /* What `GET /parked` served for a write the owner had just allowed: no approval row to tap, and the sentinel's own working directory on the last row of the call. */
  const DIR = "/data/scratch/task-leg:6a28f989389c4c11a21510f325cff501";
  const write = park("park-7", "park_task", {
    approval_id: null, plugin: "filesystem", tool: "write_file", wire_tool: "mcp__filesystem__write_file", cwd: DIR,
    action: `/mnt/docs/park-a.txt\ncontent: park a\n\nworking directory: ${DIR}`,
  });

  it("keeps the agent's scratch folder out of the call and behind the working folder fold, as every other card does", async () => {
    serve(NIGHT([write]), []);
    await open();
    const card = within(parkedFor()).getByTestId("morning-card");
    expect(within(card).getByTestId("morning-action").textContent).toBe("/mnt/docs/park-a.txt\ncontent: park a");
    expect(card.textContent).not.toMatch(/working directory/);
    expect(within(card).getByTestId("working-folder-path").textContent).toBe(DIR);
  });

  it("leaves the row where it is for a card whose park carries no place of its own, since nothing vouches for the row", async () => {
    serve(NIGHT([{ ...write, cwd: undefined }]), []);
    await open();
    expect(within(within(parkedFor()).getByTestId("morning-card")).getByTestId("morning-action").textContent).toContain(`working directory: ${DIR}`);
  });
});
