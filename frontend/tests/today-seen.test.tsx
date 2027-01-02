/* Today reads the task runs this browser has not seen: from the mark it left when Today was last left, or a day back with none, and it
 * leaves a new mark when it is left. The mark is a timestamp in `localStorage`; a browser that cannot keep one looks back a day. */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import Today from "../src/surfaces/today/Today";
import { FIRST_LOOK_MS, HELD_KEY, markSeen, SEEN_KEY, seenSince } from "../src/surfaces/today/words";

const NOON = new Date(2026, 10, 5, 13, 4).getTime();

let reads: Record<string, unknown>;
/** A task that delivers to Today, with one run since the mark: what makes a read worth marking. */
const WITH_A_RUN = { schedule: { jobs: [{ name: "fun_fact", authored: true, enabled: true, deliver: ["today"] }] },
  slept: { from_ms: 0, to_ms: 0, runs: [{ job: "fun_fact", trace_id: "t1", overnight: false, more: 2 }] },
  runs: { items: [{ trace_id: "t1", status: "ok", started_ts: NOON - 60_000, ended_ts: NOON - 30_000, output: "A fact.", cost: 0 }] } };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOON });
  window.localStorage.clear();
  reads = {
    approvals: [], paused: [], plugins: [{ name: "filesystem", title: "Filesystem", state: "installed" }], spaces: [], schedule: { jobs: [] }, runs: { items: [] }, summary: [],
    slept: { from_ms: 0, to_ms: 0, runs: [] }, ran: { total: 0 }, ledger: { cost: 0 }, levers: { settings: [] }, changes: { since: 0, changes: 0 },
    chain: { chain: [], answers_now: null }, models: { data: [] }, analyst: { state: "none", run: null, findings: [] }, strip: { items: [] }, account: {},
  };
  mocks.api.mockImplementation((path: string) => {
    const name = path === "/models" ? "models" : path.startsWith("/today/slept") ? "slept" : path.startsWith("/approvals?state=paused") ? "paused" : path.startsWith("/approvals") ? "approvals" : path.startsWith("/plugins") ? "plugins"
      : path.startsWith("/audit") ? "ran" : path.startsWith("/ledger") ? "ledger" : path.startsWith("/settings") ? "levers"
      : path.startsWith("/memory/changes") ? "changes" : path.startsWith("/spaces/summary") ? "summary" : path.startsWith("/spaces") ? "spaces"
      : path.startsWith("/account") ? "account" : path.startsWith("/today/strip") ? "strip" : path.startsWith("/analyst") ? "analyst" : path.startsWith("/schedule") ? "schedule" : path.startsWith("/runs/") ? path : path.startsWith("/runs") ? "runs" : "chain";
    return Promise.resolve(reads[name]);
  });
});
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); window.localStorage.clear(); });

const sleptAsked = (): string[] => mocks.api.mock.calls.map(([path]) => String(path)).filter((path) => path.startsWith("/today/slept"));

describe("the runs Today reads", () => {
  it("are those since the mark, or a day back with none, a mark in the future or not a number being none", () => {
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
    markSeen(NOON - 5_000);
    expect(seenSince(NOON)).toBe(NOON - 5_000);
    window.localStorage.setItem(SEEN_KEY, String(NOON + 60_000));
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
    window.localStorage.setItem(SEEN_KEY, "soon");
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
  });

  it("looks back a day when storage cannot be read, and never throws", () => {
    const read = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    const write = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    expect(seenSince(NOON)).toBe(NOON - FIRST_LOOK_MS);
    expect(() => markSeen(NOON)).not.toThrow();
    read.mockRestore(); write.mockRestore();
  });

  it("asks for the runs since the last visit, and a drawn read leaves the mark at the moment it began, which the next visit reads from", async () => {
    Object.assign(reads, WITH_A_RUN);
    markSeen(NOON - 7_200_000);
    const page = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    expect(sleptAsked()).toContain(`/today/slept?tz=owner&since=${NOON - 7_200_000}`);
    expect(page.getByTestId("brief-more").textContent, "the task's other runs are counted, not dropped").toBe("and 2 earlier runs");
    vi.setSystemTime(NOON + 60_000);
    page.unmount();
    expect(window.localStorage.getItem(SEEN_KEY), "the read's own moment, not the leaving's: a run that ended after it was never drawn").toBe(String(NOON));
    mocks.api.mockClear();
    render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    expect(sleptAsked()).toContain(`/today/slept?tz=owner&since=${NOON}`);
  });

  it("moves no mark over a read that drew nothing, failed, or was never on a visible page", async () => {
    markSeen(NOON - 7_200_000);
    const empty = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    empty.unmount();
    expect(window.localStorage.getItem(SEEN_KEY), "an empty read").toBe(String(NOON - 7_200_000));
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => (path.startsWith("/today/slept") ? Promise.reject(new Error("down")) : base(path)));
    const failed = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    failed.unmount();
    expect(window.localStorage.getItem(SEEN_KEY), "a failed read").toBe(String(NOON - 7_200_000));
    mocks.api.mockImplementation(base);
    Object.assign(reads, WITH_A_RUN);
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    const background = render(<MemoryRouter><Today /></MemoryRouter>);
    await act(async () => {});
    background.unmount();
    state.mockRestore();
    expect(window.localStorage.getItem(SEEN_KEY), "a tab never shown").toBe(String(NOON - 7_200_000));
  });
});

describe("a reminder and a failed task", () => {
  const task = (name: string, kind = "") => ({ name, kind, authored: true, enabled: true, deliver: ["today"] });
  const ran = (job: string, trace_id: string, status = "ok") => ({ job, trace_id, status, started_ts: NOON - 60_000, ended_ts: NOON - 30_000, output: `${trace_id} says`, cost: 0 });
  /** What the server holds: every run by its trace, and the ones it lists since the mark. */
  const serve = (runs: ReturnType<typeof ran>[], since: string[]) => {
    reads.schedule = { jobs: [task("call_mum", "reminder"), task("backup"), task("fun_fact")] };
    reads.runs = { items: runs };
    runs.forEach((run) => { reads[`/runs/${run.trace_id}`] = run; });
    reads.slept = { from_ms: 0, to_ms: 0, runs: runs.filter((run) => since.includes(run.trace_id)).map(({ job, trace_id }) => ({ job, trace_id, overnight: false })) };
  };
  const open = async () => { const page = render(<MemoryRouter><Today /></MemoryRouter>); await act(async () => {}); return page; };
  const cards = () => screen.queryAllByTestId("brief").map((card) => card.getAttribute("aria-label"));
  const card = (name: string) => within(screen.getByRole("article", { name }));
  const dismiss = (name: string) => fireEvent.click(card(name).getByRole("button", { name: `Dismiss ${name}` }));

  const ALL = [ran("call_mum", "m1"), ran("backup", "b1", "failed"), ran("fun_fact", "f1")];

  it("stay after Today was opened and left, until each is dismissed, and a finished task goes as before", async () => {
    serve(ALL, ["m1", "b1", "f1"]);
    (await open()).unmount();
    serve(ALL, []);
    const second = await open();
    expect(cards()).toEqual(["Call mum", "Backup"]);
    expect(screen.getByRole("region", { name: "From your tasks" }), "they are not new since the last look").toBeTruthy();
    dismiss("Call mum");
    expect(cards()).toEqual(["Backup"]);
    second.unmount();
    const third = await open();
    expect(cards(), "the dismissal outlives a reload").toEqual(["Backup"]);
    dismiss("Backup");
    third.unmount();
    await open();
    expect(cards()).toEqual([]);
    expect(JSON.parse(window.localStorage.getItem(HELD_KEY)!), "and nothing is left behind").toEqual({});
  });

  it("are told apart from a finished task: a reminder says Reminder, and only these two have a Dismiss", async () => {
    serve(ALL, ["m1", "b1", "f1"]);
    await open();
    expect(card("Call mum").getByText("Reminder")).toBeTruthy();
    expect(card("Call mum").queryByText("Finished")).toBeNull();
    expect(card("Backup").getByText("Failed")).toBeTruthy();
    expect(card("Fun fact").queryByRole("button", { name: /Dismiss/ })).toBeNull();
  });

  it("stay dismissed while the server still lists the run", async () => {
    serve(ALL, ["m1", "b1", "f1"]);
    const page = await open();
    dismiss("Call mum");
    page.unmount();
    await open();
    expect(cards()).toEqual(["Backup", "Fun fact"]);
  });

  it("give way only to the task's next one, so a task holds one card, and a later good run does not clear a failure", async () => {
    serve(ALL, ["m1", "b1"]);
    (await open()).unmount();
    const later = [...ALL, ran("call_mum", "m2"), ran("backup", "b2")];
    serve(later, ["m2", "b2"]);
    const both = await open();
    expect(cards().sort(), "one card a task, and the failure is the one drawn").toEqual(["Backup", "Call mum"]);
    expect(card("Backup").getByText("Failed")).toBeTruthy();
    both.unmount();
    serve(later, []);
    await open();
    expect(cards().sort()).toEqual(["Backup", "Call mum"]);
    expect(card("Call mum").getByText("m2 says")).toBeTruthy();
    expect(Object.keys(JSON.parse(window.localStorage.getItem(HELD_KEY)!)).sort()).toEqual(["b1", "m2"]);
  });

  it("hold one card a task even when two reads at once kept two", async () => {
    serve([{ ...ran("call_mum", "m1"), started_ts: NOON - 90_000 }, ran("call_mum", "m2")], []);
    window.localStorage.setItem(HELD_KEY, JSON.stringify({ m1: { status: "ok" }, m2: { status: "ok" } }));
    await open();
    expect(cards()).toEqual(["Call mum"]);
    expect(JSON.parse(window.localStorage.getItem(HELD_KEY)!)).toEqual({ m2: { status: "ok" } });
  });

  /** The schedule's word on a run whose own status is `ok`, and then the schedule moved on to another run. */
  const closed = (trace: string, last: object) => { reads.schedule = { jobs: [{ ...task("backup"), last_trace_id: trace, ...last }] }; };
  const UNDONE = { last_status: "unfinished" };

  it.each([["still listed", ["b1"]], ["no longer listed", []]])("keep the word they ended on once the schedule moves on, %s", async (_, since) => {
    for (const [last, word] of [[UNDONE, "Didn't finish"], [{ ...UNDONE, last_code: "refused" }, "Refused"]] as const) {
      window.localStorage.clear();
      serve([ran("backup", "b1")], ["b1"]);
      closed("b1", last);
      (await open()).unmount();
      serve([ran("backup", "b1")], since);
      closed("b2", { last_status: "running" });
      const moved = await open();
      expect(card("Backup").getByText(word)).toBeTruthy();
      moved.unmount();
    }
  });

  it("keep the word they ended on through a read that failed", async () => {
    serve([ran("backup", "b1")], ["b1"]);
    closed("b1", UNDONE);
    (await open()).unmount();
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => (path.startsWith("/runs") ? Promise.reject(new Error("down")) : base(path)));
    (await open()).unmount();
    mocks.api.mockImplementation(base);
    closed("b2", { last_status: "running" });
    await open();
    expect(card("Backup").getByText("Didn't finish")).toBeTruthy();
  });

  it("go when their task is deleted or their run is gone, and a read that fails keeps them", async () => {
    serve(ALL, ["m1", "b1"]);
    (await open()).unmount();
    serve(ALL, []);
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => (path === "/runs/b1" ? Promise.reject(new Error("down")) : base(path)));
    (await open()).unmount();
    mocks.api.mockImplementation(base);
    const back = await open();
    expect(cards()).toEqual(["Call mum", "Backup"]);
    back.unmount();
    reads.schedule = { jobs: [task("backup")] };
    await open();
    expect(cards()).toEqual(["Backup"]);
    expect(Object.keys(JSON.parse(window.localStorage.getItem(HELD_KEY)!))).toEqual(["b1"]);
  });

  it("are drawn as before by a browser that keeps nothing, and a dismissal still hides the card", async () => {
    serve(ALL, ["m1", "b1"]);
    window.localStorage.setItem(HELD_KEY, "null");
    const write = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    await open();
    dismiss("Call mum");
    expect(cards()).toEqual(["Backup"]);
    write.mockRestore();
  });
});
