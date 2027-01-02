/* A task's page at a glance: the four cells for what it touches, and Run now with its bar and what the run came to. The rest of the page is in `tasks-page.test.tsx`. */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useSyncExternalStore } from "react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Tasks from "../src/surfaces/tasks/Tasks";
import { Icon } from "../src/kernel/ui/Icon";
import { Touches } from "../src/kernel/ui/Touches";
import { unsay } from "../src/kernel/lib/said";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

/* The schedule's revision, moved by the test the way the stream moves it: a run that ends is read again. */
const stream = vi.hoisted(() => ({ rev: 0, subs: new Set<() => void>() }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => String(useSyncExternalStore((cb) => { stream.subs.add(cb); return () => { stream.subs.delete(cb); }; }, () => stream.rev)),
}));
const moved = () => act(async () => { stream.rev += 1; stream.subs.forEach((f) => f()); });

const NOON = new Date(2026, 10, 5, 13, 0).getTime();
const QUIET = { version: 1, readable: true, says: "", waiting: 0, cards: [], recent: [], refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] } };
const card = (name: string, title: string, over: Record<string, unknown> = {}) => ({
  name, title, summary: "Does one thing", group: "upkeep", icon: "bell", trigger: "schedule", enabled: true, authored: false, every: "day", on: "mon", at: "05:30", tz: "owner", when: "every day at 05:30",
  touches: { reads: "Audit log", writes: "One health row", sends: [] as string[] }, asks_model: false, model_use: "none", how: "The long account.", will_fire: true, next_ms: NOON + 3600_000,
  last_status: "ok", last_reason: "", last_finished_ms: NOON - 3600_000, recent: [], ...over,
});
let jobs: Record<string, unknown>[];
let history: Record<string, unknown>[];
const run = (status: string, over: Record<string, unknown> = {}) => ({ id: 99, job: "verify-chain", status, started_ts: NOON, finished_ts: status === "running" ? null : NOON + 2000, trace_id: "t99", reason: "", cost_usd: 0, scheduled_for: NOON, ...over });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: NOON });
  stream.rev = 0;
  jobs = [card("verify-chain", "Check the audit log")];
  history = [];
  mocks.api.mockImplementation((path: string, options?: { method?: string }) => {
    if (path === "/schedule/jobs/verify-chain/run" && options?.method === "POST") { history = [run("running")]; return Promise.resolve({ occurrence: 99 }); }
    if (path === "/schedule") return Promise.resolve({ jobs, groups: [{ key: "upkeep", label: "Upkeep" }], history, upcoming: [], error: null, scheduler: { alive: true } });
    if (path === "/settings") return Promise.resolve({ settings: [] });
    if (path.startsWith("/ledger")) return Promise.resolve({ by_task: [] });
    if (path === "/parked") return Promise.resolve(QUIET);
    if (path.startsWith("/spaces") || path === "/approvals" || path === "/plugins") return Promise.resolve([]);
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});
afterEach(() => { cleanup(); vi.useRealTimers(); mocks.api.mockReset(); unsay(); });

async function open(name: string) {
  render(<MemoryRouter initialEntries={[`/tasks/${name}`]}><Routes><Route path="/tasks/*" element={<Tasks />} /></Routes></MemoryRouter>);
  await act(async () => {});
}
const cells = () => within(screen.getByRole("list", { name: "What it touches" })).getAllByRole("listitem");

describe("the cells for what a task touches", () => {
  it("keeps the colours for their two meanings: purple only on what leaves the machine, green only on what stays, and none on plain words", () => {
    render(<Touches label="What it touches" items={[{ label: "Reads", value: "Audit log" }, { label: "Sends", value: "Alert to your phone", tone: "sent" }, { label: "Model", value: "On this machine", tone: "here" }]} />);
    const [reads, sends, model] = screen.getAllByRole("listitem");
    expect(reads!.textContent).toBe("ReadsAudit log");
    expect(reads!.innerHTML).not.toMatch(/text-sent|text-here/);
    expect(sends!.innerHTML).toContain("text-sent");
    expect(model!.innerHTML).toContain("text-here");
  });

  it("says what a built-in job sends, in words, and that it asks no model", async () => {
    jobs = [card("verify-chain", "Check the audit log", { touches: { reads: "Audit log", writes: "One health row", sends: ["Alert to your phone"] } })];
    await open("verify-chain");
    expect(cells().map((li) => li.textContent)).toEqual(["ReadsAudit log", "WritesOne health row", "SendsAlert to your phone", "ModelNone"]);
    expect(cells()[2]!.innerHTML).toContain("text-sent");
  });

  it("says where a model job's model runs: on this machine in green, or on cloud models in purple", async () => {
    jobs = [card("verify-chain", "Check the audit log", { asks_model: true, model_use: "here" })];
    await open("verify-chain");
    expect(cells()[3]!.textContent).toBe("ModelOn this machine");
    expect(cells()[3]!.innerHTML).toContain("text-here");
    cleanup();
    jobs = [card("verify-chain", "Check the audit log", { asks_model: true, model_use: "cloud" })];
    await open("verify-chain");
    expect(cells()[3]!.textContent).toBe("ModelCloud models");
    expect(cells()[3]!.innerHTML).toContain("text-sent");
  });
});

describe("a model that is not set up", () => {
  it("says None set up where a job asks a model and none is there, not On this machine", async () => {
    jobs = [card("verify-chain", "Check the audit log", { asks_model: true, model_use: "unset" })];
    await open("verify-chain");
    expect(cells()[3]!.textContent).toBe("ModelNone set up");
    expect(cells()[3]!.innerHTML, "no colour claims green for a model that is not there").not.toMatch(/text-here|text-sent/);
  });
});

/** The glyph an icon draws, to tell two apart without naming a path. */
const glyph = (name: "check" | "alert") => { const { container } = render(<Icon name={name} />); const d = container.querySelector("path")!.getAttribute("d"); cleanup(); return d; };

describe("Run now", () => {
  it("shows a bar with no figure while the run goes, and a full one with what it came to when it ends", async () => {
    await open("verify-chain");
    expect(screen.queryByRole("progressbar")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await act(async () => {});
    const bar = screen.getByRole("progressbar", { name: "Run progress" });
    expect(bar.hasAttribute("aria-valuenow"), "the scheduler reports no figure, so the bar claims none").toBe(false);
    expect((screen.getByRole("button", { name: /Running/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(document.querySelector("[aria-live=polite]")!.textContent).toBe("Running");
    history = [run("ok", { reason: "Chain intact" })];
    await moved();
    expect(screen.getByRole("progressbar", { name: "Run progress" }).getAttribute("aria-valuenow")).toBe("100");
    expect(document.querySelector("[aria-live=polite]")!.textContent).toBe("Finished just now");
    expect(screen.getByRole("button", { name: "Run again" })).toBeTruthy();
  });

  it("goes back to quiet when the route refuses the press: no run was made, so nothing finished", async () => {
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, options?: { method?: string }) => (path === "/schedule/jobs/verify-chain/run" && options?.method === "POST"
      ? Promise.reject(new Error("a run of this task is already going")) : was(path, options)));
    history = [run("ok", { reason: "Chain intact", id: 5 })];
    await open("verify-chain");
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await act(async () => {});
    expect(await screen.findByText(/did not start — a run of this task is already going/)).toBeTruthy();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(document.querySelector("[aria-live=polite]")!.textContent).toBe("");
    expect(screen.getByRole("button", { name: "Run now" })).toBeTruthy();
  });

  it("writes out a character that acts in a failed run's reason, as the history row does", async () => {
    await open("verify-chain");
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await act(async () => {});
    history = [run("failed", { reason: "The log could not be read \u202Eand this was hidden" })];
    await moved();
    const said = document.querySelector("[aria-live=polite]") as HTMLElement;
    expect(said.textContent).not.toContain("\u202E");
    expect(said.querySelector("[title]")).toBeTruthy();
  });

  it("says a run that failed in red and in words, under the same bar", async () => {
    await open("verify-chain");
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await act(async () => {});
    history = [run("failed", { reason: "The log could not be read." })];
    await moved();
    const said = document.querySelector("[aria-live=polite]") as HTMLElement;
    expect(said.textContent).toMatch(/^Failed: The log could not be read\./);
    expect(said.className).toContain("text-stop");
  });

  it("ticks a run that finished and never a run that failed: the failure wears the alert glyph", async () => {
    const ticked = glyph("check"), alert = glyph("alert");
    expect(ticked).not.toBe(alert);
    await open("verify-chain");
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await act(async () => {});
    history = [run("failed", { reason: "The log could not be read." })];
    await moved();
    expect(document.querySelector("[aria-live=polite] svg path")!.getAttribute("d")).toBe(alert);
    cleanup();
    await open("verify-chain");
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await act(async () => {});
    history = [run("ok", { reason: "Chain intact" })];
    await moved();
    expect(document.querySelector("[aria-live=polite] svg path")!.getAttribute("d")).toBe(ticked);
  });

  it("stays quiet before a press, and a job that runs on tap has Run now but no switch, and is never told it is off", async () => {
    jobs = [card("verify-chain", "Check the audit log", { trigger: "tap", enabled: false, every: "", at: "", when: "on tap", next_ms: null, will_fire: false })];
    await open("verify-chain");
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
    expect((screen.getByRole("button", { name: "Run now" }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByText(/It is off, so it will not run/)).toBeNull();
  });
});

describe("Back", () => {
  it("does not take focus from where it is when the list is reached another way than by leaving the task's page", async () => {
    jobs = [card("verify-chain", "Check the audit log"), card("curate", "Tidy memory")];
    const Rail = () => { const go = useNavigate(); return <button onClick={() => go("/tasks")}>Tasks in the rail</button>; };
    render(<MemoryRouter initialEntries={["/tasks/curate"]}><Routes><Route path="/tasks/*" element={<><Tasks /><Rail /></>} /></Routes></MemoryRouter>);
    await act(async () => {});
    await screen.findByRole("heading", { level: 1, name: "Tidy memory" });
    const rail = screen.getByRole("button", { name: "Tasks in the rail" });
    rail.focus();
    fireEvent.click(rail);
    await act(async () => {});
    expect(screen.getAllByTestId("task")).toHaveLength(2);
    expect(document.activeElement, "the press that brought the list stays where it is").toBe(rail);
  });

  it("lands on the row of the task the owner came from, so a keyboard does not start again at the top", async () => {
    jobs = [card("verify-chain", "Check the audit log"), card("curate", "Tidy memory")];
    const Back = () => { const go = useNavigate(); return <button onClick={() => go("/tasks")}>Back to the list</button>; };
    render(<MemoryRouter initialEntries={["/tasks/curate"]}><Routes><Route path="/tasks/*" element={<><Tasks /><Back /></>} /></Routes></MemoryRouter>);
    await act(async () => {});
    await screen.findByRole("heading", { level: 1, name: "Tidy memory" });
    fireEvent.click(screen.getByRole("button", { name: "Back to the list" }));
    await act(async () => {});
    const row = screen.getAllByTestId("task").find((r) => r.getAttribute("data-task") === "curate")!;
    expect(document.activeElement).toBe(within(row).getByRole("link", { name: "Tidy memory" }));
  });
});
