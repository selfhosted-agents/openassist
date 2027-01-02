/* Tasks: the owner's tasks as rows with a switch and Run now, the product's jobs folded, one page per task, and a sheet that says a new task
 * in a sentence. Every figure is `GET /schedule`'s. The walls: a dead scheduler and a failed run's reason are said on the page; Run now never
 * double-sends; a saved task is born off; a sentence that cannot be read says what to say and saves nothing. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Tasks from "../src/surfaces/tasks/Tasks";
import { SaidToast } from "../src/kernel/shell/SaidToast";
import { unsay } from "../src/kernel/lib/said";
import { parentOf } from "../src/kernel/shell/BackLink";
import { narrowColumn } from "../src/kernel/shell/column";
import { VIEWS } from "../src/surfaces";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));

const NOON = new Date(2026, 10, 5, 13, 0).getTime();
/** What the server says of a name: its words, capitalised (`core/views/reads/schedule.py::title_of`). */
const titled = (name: string) => name[0]!.toUpperCase() + name.slice(1).replace(/_/g, " ");
/** What the server adds to a job for its page (`core/views/reads/schedule.py::_facts`), for a task the owner wrote. */
const facts = (name: string) => ({ title: titled(name), summary: "Tell me what needs a reply", group: "", icon: "spark", trigger: "schedule",
  touches: { reads: "As allowed per run", writes: "Waits for your OK", sends: [] as string[] }, asks_model: true, model_use: "here" });
const job = (name: string, over: Record<string, unknown> = {}) => ({
  name, ...facts(name),
  enabled: true, authored: true, box: "console", every: "day", on: "mon", at: "07:00", tz: "America/Los_Angeles", when: "every day at 07:00 America/Los_Angeles",
  allow_cloud: false, manual_approve: false, instructions: "Tell me what needs a reply.", how: "", will_fire: true, next_ms: NOON + 3600_000,
  last_status: "ok", last_reason: "3 replies to write", last_finished_ms: NOON - 3600_000, last_occurrence: 7, recent: ["ok", "ok", "failed", "needs_approval", "ok"],
  space: "", deliver: ["today"], said: "", made_in: "", budget_usd: 0.5, ...over,
});
const BRIEF = job("morning_brief", { said: "every morning at 7, tell me what needs a reply", made_in: "Morning triage · Nov 3", space: "work" });
const SHIPPED = job("curate", { title: "Tidy memory", summary: "Merges and ages what it remembers", group: "memory", icon: "memory", authored: false, how: "Merges, ages and holds facts", at: "02:00", every: "day", deliver: [], said: "", space: "", recent: [], budget_usd: undefined });
const GROUPS = [{ key: "memory", label: "Memory" }, { key: "suggest", label: "Suggestions" }, { key: "security", label: "Security" }, { key: "upkeep", label: "Upkeep" }];
const TAP = { ...SHIPPED, name: "ntfy-test", title: "Test phone alert", summary: "Sends one test alert", group: "upkeep", icon: "bell", enabled: false, trigger: "tap", every: "", on: "", at: "", when: "on tap", next_ms: null, will_fire: false, last_status: null, recent: [] };

const QUIET_NIGHT = { version: 1, readable: true, says: "", waiting: 0, cards: [], recent: [], refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] } };
type World = { jobs: unknown[]; history: unknown[]; spaces: unknown[]; scheduler?: Record<string, unknown>; error?: string | null; night?: unknown };
let world: World;
const sent: { path: string; options?: { method?: string; body?: unknown } }[] = [];

function serve(over: Partial<World> = {}, rules: Record<string, (body: unknown) => unknown> = {}) {
  world = { jobs: [BRIEF, SHIPPED], history: [], spaces: [], ...over };
  sent.length = 0;
  mocks.api.mockImplementation((path: string, options?: { method?: string; body?: unknown }) => {
    sent.push({ path, options });
    const rule = rules[`${options?.method ?? "GET"} ${path.split("?")[0]}`];
    if (rule) return Promise.resolve().then(() => rule(options?.body));
    if (path === "/schedule") return Promise.resolve({ jobs: world.jobs, groups: GROUPS, history: world.history, upcoming: [], error: world.error ?? null, scheduler: world.scheduler ?? { alive: true } });
    if (path === "/settings") return Promise.resolve({ settings: [{ key: "assistant.tz", value: "Asia/Tokyo" }] });
    if (path.startsWith("/ledger")) return Promise.resolve({ by_task: [] });
    if (path.startsWith("/spaces")) return Promise.resolve(world.spaces);
    /* What the night parked (the section above the tasks, and the words on their rows and history): a quiet night unless a test says otherwise. */
    if (path === "/parked") return Promise.resolve(world.night ?? QUIET_NIGHT);
    if (path === "/approvals" || path === "/plugins") return Promise.resolve([]);
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
}
const calls = (method: string, prefix: string) => sent.filter((s) => (s.options?.method ?? "GET") === method && s.path.startsWith(prefix));
const exact = (method: string, path: string) => sent.filter((s) => (s.options?.method ?? "GET") === method && s.path === path);

const Where = () => <output data-testid="where">{useLocation().pathname}</output>;
async function open(at = "/tasks") {
  const view = render(<MemoryRouter initialEntries={[at]}><Routes><Route path="/tasks/*" element={<><Tasks /><Where /><SaidToast /></>} /></Routes></MemoryRouter>);
  await act(async () => {});
  return view;
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); });
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); unsay(); });

const rows = () => screen.getAllByTestId("task");
const by = (name: string) => rows().find((r) => r.getAttribute("data-task") === name)!;

describe("the list", () => {
  it("has a title with one status line, a New task button, and your tasks first, then the built-in jobs in groups, as rows that open their page", async () => {
    serve();
    await open();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Tasks");
    expect(screen.getByText("2 of 2 on")).toBeTruthy();
    expect(screen.getByRole("button", { name: /New task/ })).toBeTruthy();
    expect(rows().map((r) => r.getAttribute("data-task"))).toEqual(["morning_brief", "curate"]);
    expect(within(screen.getByRole("region", { name: "Your tasks" })).getAllByTestId("task")).toHaveLength(1);
    expect(screen.getByText("Built in")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Memory" })).getAllByTestId("task")).toHaveLength(1);
    const row = by("morning_brief");
    expect(within(row).getByRole("link", { name: "Morning brief" }).getAttribute("href")).toBe("/tasks/morning_brief");
    expect(row.textContent, "a name, what it does, when it runs; where it shows up and its history are on its page").toMatch(/^Morning briefTell me what needs a reply07:00/);
    expect(within(by("curate")).getByRole("link", { name: "Tidy memory" }).getAttribute("href")).toBe("/tasks/curate");
    expect(by("curate").textContent).toMatch(/^Tidy memoryMerges and ages what it remembers02:00/);
  });

  it("names the switch for its task, offers the schedule as a button that says how the last run went, and has no Run now, history bar or Fix on a row", async () => {
    serve();
    await open();
    const row = by("morning_brief");
    expect(within(row).getByRole("switch", { name: "Morning brief" }).getAttribute("aria-checked")).toBe("true");
    expect(within(row).getByRole("button", { name: "Morning brief: last run finished. Runs every day at 07:00 AM PST. Change" }).getAttribute("aria-expanded")).toBe("false");
    expect(within(row).queryByRole("button", { name: /^Run .* now$/ })).toBeNull();
    expect(within(row).queryByRole("img")).toBeNull();
    expect(within(row).queryByRole("link", { name: /Fix/ })).toBeNull();
  });

  it("says the zone after a time that is not the owner's, in the row, its button's name and the task's page alike, and none after one that follows the owner's clock", async () => {
    serve({ jobs: [job("mine", { tz: "owner" }), { ...SHIPPED, tz: "UTC", at: "07:30" }, { ...SHIPPED, name: "weekly", title: "Weekly", every: "week", on: "sun", tz: "UTC", at: "07:30" }], groups: GROUPS });
    await open();
    const chip = (name: string) => within(by(name)).getByRole("button", { name: /\. Change$/ });
    expect(chip("mine").textContent).toBe("07:00 AM");
    expect(chip("mine").getAttribute("aria-label")).toBe("Mine: last run finished. Runs every day at 07:00 AM. Change");
    expect(chip("curate").textContent).toBe("07:30 AM UTC");
    expect(chip("curate").getAttribute("aria-label")).toBe("Tidy memory: last run finished. Runs every day at 07:30 AM UTC. Change");
    expect(chip("weekly").textContent).toBe("Sun 07:30 AM UTC");
    cleanup();
    serve({ jobs: [{ ...SHIPPED, tz: "UTC", at: "07:30" }], groups: GROUPS });
    await open("/tasks/curate");
    expect(screen.getByRole("region", { name: "Schedule" }).textContent).toContain("Every day at 07:30 AM · UTC");
  });

  it("says a failed last run in the row's line, in red, and its status line links to the first one; a task never run and a one-off say so in their schedule button", async () => {
    serve({ jobs: [job("bad", { last_status: "failed", last_reason: "site-backup unreachable for 40 s\nsecond line" }), job("new_one", { last_status: null, last_finished_ms: null, recent: [] }),
      job("once", { every: "once", on: "2026-12-01", at: "09:00", last_status: null, last_finished_ms: null })] });
    await open();
    const line = by("bad").querySelector(".text-stop")!;
    expect(line.textContent).toBe("Failed: site-backup unreachable for 40 s");
    expect(line.getAttribute("title"), "a line that is cut is whole in its title, though it is drawn through Shown").toBe("Failed: site-backup unreachable for 40 s");
    expect(by("bad").textContent).not.toContain("second line");
    expect(screen.getByRole("link", { name: "1 failed" }).getAttribute("href")).toBe("/tasks/bad");
    expect(screen.getByText(/^3 of 3 on/)).toBeTruthy();
    expect(within(by("bad")).getByRole("button", { name: /^Bad: last run failed\. / })).toBeTruthy();
    expect(within(by("new_one")).getByRole("button", { name: /^New one: not run yet\. / })).toBeTruthy();
    expect(by("new_one").textContent).toContain("Tell me what needs a reply");
    expect(within(by("once")).getByRole("button", { name: "Once: not run yet. Runs once, Dec 1 at 09:00 AM PST. Change" }).textContent).toBe("Dec 1 09:00 AM PST");
  });

  it("dims a task that is off where it stands, with its switch off and its line saying what switching it on agrees to", async () => {
    serve({ jobs: [job("off_one", { enabled: false }), job("mine", {})] });
    await open();
    expect(rows().map((r) => r.getAttribute("data-task")), "in its place, not folded away").toEqual(["off_one", "mine"]);
    const row = by("off_one");
    expect(within(row).getByRole("switch", { name: "Off one" }).getAttribute("aria-checked")).toBe("false");
    expect(row.textContent).toContain("$0.50 a run when on");
    expect(within(row).getByRole("button", { name: "Off one: off. Runs every day at 07:00 AM PST. Change" })).toBeTruthy();
    expect(within(row).queryByText("Off"), "no pill says it: the switch does").toBeNull();
    expect(screen.getByText("1 of 2 on")).toBeTruthy();
  });

  it("says a dead scheduler and an unreadable schedule file above the rows, in the one red", async () => {
    serve({ scheduler: { alive: false }, error: "ValueError: bad json" });
    await open();
    expect(screen.getByText("The scheduler is not running, so nothing here will start on its own.").className).toContain("text-stop");
    expect(screen.getByText("The schedule file did not load: ValueError: bad json")).toBeTruthy();
  });

  it("says a scheduler that is running but failing every tick, with what it names and when it last went well", async () => {
    const why = "PolicyKeyError: agent.silent_days is required in /policy.json and must be a positive integer";
    serve({ scheduler: { alive: true, failed_ticks: 3, tick_error: why, last_ok_ms: Date.now() - 3 * 3600_000 } });
    await open();
    const said = screen.getByText(/The scheduler is running but cannot start anything/);
    expect(said.className).toContain("text-stop");
    expect(said.textContent).toContain("agent.silent_days");
    expect(said.textContent).toMatch(/last went well 3h 0m ago/);
  });

  it("says a failing scheduler that has not had a good pass since it started", async () => {
    serve({ scheduler: { alive: true, failed_ticks: 2, tick_error: "RuntimeError: x", last_ok_ms: null } });
    await open();
    expect(screen.getByText(/has not had a good pass since it started/)).toBeTruthy();
  });

  it("says nothing of a scheduler whose last tick went well", async () => {
    serve({ scheduler: { alive: true, failed_ticks: 0, tick_error: null, last_ok_ms: Date.now() } });
    await open();
    expect(screen.queryByText(/cannot start anything/)).toBeNull();
  });

  it("says there is no task yet, and still lists the built-in jobs", async () => {
    serve({ jobs: [SHIPPED] });
    await open();
    expect(screen.getByRole("heading", { level: 2, name: "Your tasks" })).toBeTruthy();
    expect(screen.getByText(/No task yet\. Say one in plain words/)).toBeTruthy();
    expect(rows().map((r) => r.getAttribute("data-task"))).toEqual(["curate"]);
  });

  it("groups the built-in jobs by what they are for, folds a group shut, and says of a shut group how many are on, or that one failed", async () => {
    const security = (name: string, over: Record<string, unknown>) => ({ ...SHIPPED, name, title: titled(name), group: "security", ...over });
    serve({ jobs: [SHIPPED, security("analyst", { last_status: "failed", last_reason: "the model did not answer" }), security("verify_chain", { enabled: false })] });
    await open();
    expect(screen.getByText(/^2 of 3 on/)).toBeTruthy();
    const head = (name: string) => within(screen.getByRole("region", { name })).getByRole("button", { name: new RegExp(`^${name}`) });
    expect(head("Security").getAttribute("aria-expanded")).toBe("true");
    expect(head("Security").textContent, "open, it says only that one failed").toContain("1 failed");
    fireEvent.click(head("Security"));
    expect(head("Security").getAttribute("aria-expanded")).toBe("false");
    expect(rows().map((r) => r.getAttribute("data-task")), "its rows go and the others stay").toEqual(["curate"]);
    expect(head("Security").textContent, "a failure outranks the count").toContain("1 failed");
    fireEvent.click(head("Memory"));
    expect(head("Memory").textContent).toContain("1 of 1 on");
    expect(screen.queryByRole("region", { name: "Suggestions" }), "a group with no job draws nothing").toBeNull();
  });

  it("says a job that runs only when tapped is on tap: no clock to change, no switch, a button that runs it, and it is not counted as on or off", async () => {
    serve({ jobs: [SHIPPED, TAP] });
    await open();
    const row = by("ntfy-test");
    expect(row.textContent).toBe("Test phone alertSends one test alertOn tap");
    expect(within(row).queryByRole("switch")).toBeNull();
    expect(within(row).queryByRole("button", { name: /Change/ })).toBeNull();
    expect(within(row).getByRole("button", { name: "Run Test phone alert now" })).toBeTruthy();
    expect(screen.getByText("1 of 1 on")).toBeTruthy();
  });

  it("opens the schedule under its row with the time in focus, closes it on Escape with the focus back on its button, and a save reads the schedule again", async () => {
    serve({}, { "PUT /schedule/jobs/morning_brief": () => ({ name: "morning_brief" }) });
    await open();
    const chip = within(by("morning_brief")).getByRole("button", { name: /Change$/ });
    fireEvent.click(chip);
    expect(chip.getAttribute("aria-expanded")).toBe("true");
    const group = await screen.findByRole("group", { name: "Schedule for Morning brief" });
    await waitFor(() => expect(document.activeElement).toBe(within(group).getByLabelText("Time")));
    fireEvent.keyDown(group, { key: "Escape" });
    expect(screen.queryByRole("group", { name: "Schedule for Morning brief" })).toBeNull();
    expect(document.activeElement).toBe(chip);
    fireEvent.click(chip);
    const again = await screen.findByRole("group", { name: "Schedule for Morning brief" });
    fireEvent.change(within(again).getByLabelText("Time"), { target: { value: "08:30" } });
    fireEvent.click(within(again).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT", "/schedule/jobs/morning_brief")).toHaveLength(1));
    expect(calls("PUT", "/schedule/jobs/morning_brief")[0]!.options).toMatchObject({ body: { every: "day", at: "08:30" } });
    await waitFor(() => expect(screen.queryByRole("group", { name: "Schedule for Morning brief" })).toBeNull());
    expect(await screen.findByText("Saved. The new schedule is in force.")).toBeTruthy();
    expect(exact("GET", "/schedule").length).toBeGreaterThan(1);
  });

  it("on a phone puts the schedule in the row's line as words, with no button to change it there", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("47.5rem"), media: query, addEventListener() {}, removeEventListener() {} }));
    try {
      serve({ jobs: [job("bad", { last_status: "failed", last_reason: "no route" }), SHIPPED, TAP] });
      await open();
      expect(by("bad").textContent).toMatch(/^Bad 07:00 AM PST · Failed: no route/);
      expect(within(by("bad")).queryByRole("button", { name: /Change/ })).toBeNull();
      expect(within(by("bad")).getByRole("switch", { name: "Bad" })).toBeTruthy();
      expect(by("ntfy-test").textContent).toMatch(/^Test phone alert On tap · Sends one test alert/);
    } finally { vi.unstubAllGlobals(); }
  });

  it("gives a job that runs only when tapped no schedule to change", async () => {
    serve({ jobs: [TAP] });
    await open("/tasks/ntfy-test");
    expect(screen.getAllByText("on tap").length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /change/i })).toBeNull();
  });

  it("says why the schedule could not be read, with a Retry", async () => {
    mocks.api.mockRejectedValue(new Error("the console is down"));
    await open();
    /* The schedule and what the night parked are two reads, and each says so. */
    expect((await screen.findAllByText(/the console is down/)).length).toBe(2);
    expect(screen.getAllByRole("button", { name: /Retry|try again/i }).length).toBeGreaterThan(1);
  });
});

describe("the switch and Run now", () => {
  it("answers the switch at once, writes it once, and says when it was refused", async () => {
    serve({}, { "PUT /schedule/jobs/morning_brief/enabled": () => ({ name: "morning_brief", enabled: false }) });
    await open();
    const sw = within(by("morning_brief")).getByRole("switch", { name: "Morning brief" });
    expect(sw.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(sw);
    expect(within(by("morning_brief")).getByRole("switch").getAttribute("aria-checked")).toBe("false");
    await waitFor(() => expect(calls("PUT", "/schedule/jobs/morning_brief/enabled")).toHaveLength(1));
    expect(calls("PUT", "/schedule/jobs/morning_brief/enabled")[0]!.options).toMatchObject({ body: { enabled: false } });
    await waitFor(() => expect(exact("GET", "/schedule").length).toBeGreaterThan(1));       // and the schedule is read again once it is answered
  });

  it("switches a built-in job from its row too, and puts the switch back when the route refuses, saying so by the job's title", async () => {
    serve({}, { "PUT /schedule/jobs/curate/enabled": () => { throw new Error("the schedule file is read-only"); } });
    await open();
    const sw = within(by("curate")).getByRole("switch", { name: "Tidy memory" });
    fireEvent.click(sw);
    expect(await screen.findByText(/Tidy memory was not switched off — the schedule file is read-only/)).toBeTruthy();
    await waitFor(() => expect(within(by("curate")).getByRole("switch").getAttribute("aria-checked")).toBe("true"));
    expect(calls("PUT", "/schedule/jobs/curate/enabled")[0]!.options).toMatchObject({ body: { enabled: false } });
  });

  it("a cancelled password sheet leaves one lead: Not saved: <the act>, not the row's own lead before it", async () => {
    const { ApiError } = await import("../src/kernel/lib/api");
    const cancelled = Object.assign(new ApiError(403, "Turn on the task morning_brief", "presence_required"), { declined: true });
    serve({}, { "PUT /schedule/jobs/morning_brief/enabled": () => Promise.reject(cancelled) });
    await open();
    fireEvent.click(within(by("morning_brief")).getByRole("switch"));
    const said = await screen.findByText("Not saved: you cancelled “Turn on the task morning_brief”.");
    expect(said.textContent!.match(/Not saved|was not switched/g)).toHaveLength(1);
  });

  it("starts a job that runs on tap once and not twice, tells the owner by its title, and reads the schedule again", async () => {
    let release: (v: unknown) => void = () => {};
    serve({ jobs: [TAP] }, { "POST /schedule/jobs/ntfy-test/run": () => new Promise((r) => { release = r; }) });
    await open();
    const run = within(by("ntfy-test")).getByRole("button", { name: "Run Test phone alert now" });
    fireEvent.click(run);
    fireEvent.click(run);
    await act(async () => {});
    expect(calls("POST", "/schedule/jobs/ntfy-test/run")).toHaveLength(1);
    await act(async () => { release({ occurrence: 99 }); });
    expect(await screen.findByText("Test phone alert started now.")).toBeTruthy();
    expect(exact("GET", "/schedule").length).toBeGreaterThan(1);
  });

  it("draws no Run now on a task's row: it is on the task's page, and a task that is off does not run", async () => {
    serve({ jobs: [job("off_one", { enabled: false }), job("on_one")] });
    await open();
    for (const row of rows()) expect(within(row).queryByRole("button", { name: /Run .* now|Run now/ })).toBeNull();
    expect(calls("POST", "/schedule/jobs/")).toHaveLength(0);
  });

  it("says a run that is going in the row's line, with a pulse, and offers no second run", async () => {
    serve({ jobs: [TAP], history: [{ id: 5, job: "ntfy-test", status: "running", started_ts: NOON, scheduled_for: NOON }] });
    await open();
    expect(by("ntfy-test").textContent).toContain("Running…");
    expect(within(by("ntfy-test")).getByRole("button", { name: "Run Test phone alert now" }).hasAttribute("disabled")).toBe(true);
  });

  it("says why a start was refused", async () => {
    serve({ jobs: [TAP] }, { "POST /schedule/jobs/ntfy-test/run": () => { throw new Error("a run of this task is already going"); } });
    await open();
    fireEvent.click(within(by("ntfy-test")).getByRole("button", { name: "Run Test phone alert now" }));
    expect(await screen.findByText(/Test phone alert did not start — a run of this task is already going/)).toBeTruthy();
  });
});

describe("a failed run's reason on a task's row and its history", () => {
  const OLD = "qwen2.5:7b-instruct's window here is 16,384 tokens, and the tools offered this turn (about 17,095) with the 2,048 kept back for its answer already fill it, so no message could fit. Nothing was sent. Turn some of a connector's tools Off on its page, or raise `agent.local_window_tokens` (now 16,384) together with Ollama's own `OLLAMA_CONTEXT_LENGTH`, which has to be at least as large.";
  const NEW = "GitHub's tools fill this model's window, so nothing was sent.\n\nqwen2.5:7b-instruct holds 16,384 tokens. Tools offered take about 17,367, and GitHub is the biggest.\n\n" + OLD;

  it("is the lead sentence on the row, never the account, and an old account (stored before the lead existed) says the same lead with no number in it", async () => {
    serve({ jobs: [job("old_run", { last_status: "refused", last_reason: OLD }), job("new_run", { last_status: "refused", last_reason: NEW })] });
    // No code: the console had no record of why, so the row says the lead of the run's own account, as it did.
    await open();
    expect(by("old_run").textContent).toContain("Failed: The tools offered this turn fill this model's window, so nothing was sent.");
    expect(by("old_run").textContent).not.toMatch(/16,384|17,095|…/);
    expect(by("new_run").textContent).toContain("Failed: GitHub's tools fill this model's window, so nothing was sent.");
    for (const name of ["old_run", "new_run"]) expect(by(name).textContent).not.toMatch(/agent\.local_window_tokens|OLLAMA|Turn some of a connector/);
  });

  it("is the same line in the task's history, where it once ran on to 120 characters and stopped inside a word", async () => {
    serve({ history: [{ id: 8, job: "morning_brief", status: "failed", started_ts: NOON - 86_400_000, trace_id: "t8", reason: OLD, cost_usd: null, scheduled_for: NOON - 86_400_000 }] });
    await open("/tasks/morning_brief");
    const run = screen.getAllByTestId("run")[0]!;
    expect(run.textContent).toContain("Failed: The tools offered this turn fill this model's window, so nothing was sent.");
    expect(run.textContent).not.toMatch(/16,384|17,095/);
    expect(run.textContent).not.toMatch(/OLLAMA|agent\.local/);
  });
});

describe("what holds for every task, said under how it runs", () => {
  it("says a write while the owner is away parks as a morning card, and that a task cannot make another task, under How it works on the page of a task the owner made", async () => {
    serve();
    await open("/tasks/morning_brief");
    fireEvent.click(screen.getByRole("button", { name: "How it works" }));
    const notes = within(await screen.findByRole("list", { name: "Rules for every task" }));
    expect(notes.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Changes wait for your OK in the morning.", "A task can't create another task."]);
  });
});

describe("where a task shows up", () => {
  it("says Shows up in: Today for a task that delivers to Today, and Activity only for one that lists nowhere, never 'Delivers to' or 'History only'", async () => {
    serve({ jobs: [job("fun_fact", { deliver: ["today"] }), job("quiet_one", { deliver: [] })] });
    await open("/tasks/fun_fact");
    const page = await screen.findByText("Shows up in");
    expect(page.closest("div.flex")!.textContent, "Today draws a run of any hour").toBe("Shows up inToday");
    expect(document.body.textContent).not.toMatch(/Delivers to|History only/);
    cleanup();
    await open("/tasks/quiet_one");
    expect((await screen.findByText("Shows up in")).closest("div.flex")!.textContent).toBe("Shows up inActivity only");
    expect(document.body.textContent).not.toMatch(/Delivers to|History only/);
  });

  it("leaves it to the task's page, not the list's row", async () => {
    serve({ jobs: [job("quiet_one", { deliver: [] })] });
    await open();
    expect(rows()[0]!.textContent).not.toMatch(/Activity|Today|History/);
  });
});

describe("a failed run on a row says what happened in plain words", () => {
  /* The code is the console's (`last_code`, `core/scheduler/outcomes.py`): from the occurrence's status and its own record, never from the text of a run. */
  const MINT = "the sentinel did not mint a capability for this turn: task-leg:5867bde4f3a6";
  const CAUTIOUS = [job("blocked", { last_status: "failed", last_reason: MINT, last_code: "refused" }),
    job("unreachable", { last_status: "failed", last_reason: "The sentinel could not be reached, so nothing ran. It is tried again shortly; if it stays down, run it again from its page, or it runs at its next time.", last_code: "unreachable" }),
    job("too_big", { last_status: "refused", last_reason: "GitHub's tools fill this model's window, so nothing was sent.\n\nqwen2.5:7b-instruct holds 16,384 tokens.", last_code: "tools_fill_window", last_plugin: "github" }),
    job("too_big_unnamed", { last_status: "refused", last_reason: "The tools fill this model's window.", last_code: "tools_fill_window" }),
    job("plain_fail", { last_status: "failed", last_reason: "site-backup unreachable for 40 s" })];

  it("never shows the safety check's own record, a capability, a run's id or a window on a row", async () => {
    serve({ jobs: CAUTIOUS });
    await open();
    for (const row of rows()) expect(row.textContent, row.getAttribute("data-task")!).not.toMatch(/sentinel|capabilit|task-leg|window|mint/i);
    expect(by("blocked").textContent).toContain("Refused: The safety check would not let it start, so nothing ran.");
    expect(by("unreachable").textContent).toContain("Failed: The safety check could not be reached, so nothing ran. It tries again shortly.");
    expect(by("too_big").textContent).toContain("Failed: GitHub's tools are too much for this model to read at once, so nothing was sent.");
    expect(by("too_big_unnamed").textContent).toContain("Failed: The tools offered are too much for this model to read at once, so nothing was sent.");
  });

  it("says all of a task held to this machine's guidance on its row, not the first sentence", async () => {
    const guide = "This task may only use a model on this machine. Pick one for it in Tasks, or let it use cloud models.";
    serve({ jobs: [job("held_here", { last_status: "refused", last_reason: guide, last_code: "not_on_this_machine" })] });
    await open();
    expect(rows()[0]!.textContent).toContain(`Failed: ${guide}`);
  });

  it("says a refusal by the safety check as refused, and never as an outage that tries again", async () => {
    serve({ jobs: CAUTIOUS });
    await open();
    const denied = by("blocked").textContent!;
    expect(denied).not.toMatch(/could not be reached|tries again/);
    expect(by("unreachable").textContent).toContain("tries again shortly");
  });

  it("reads no code out of a run's own words: a model's sentence about a sentinel or a capability is said as it is", async () => {
    serve({ jobs: [job("chatty", { last_status: "failed", last_reason: "I could not get a capability from the sentinel, so I wrote the note by hand." })] });
    await open();
    expect(rows()[0]!.textContent).toContain("Failed: I could not get a capability from the sentinel, so I wrote the note by hand.");
  });

  it("offers no Fix on a row: the row opens the task's page, and a failure in the status line links to it", async () => {
    serve({ jobs: CAUTIOUS });
    await open();
    expect(screen.queryAllByRole("link", { name: /Fix/ })).toHaveLength(0);
    expect(by("plain_fail").textContent).toContain("Failed: site-backup unreachable for 40 s");
    for (const name of ["blocked", "unreachable", "too_big", "plain_fail"]) expect(within(by(name)).getByRole("link", { name: titled(name) }).getAttribute("href")).toBe(`/tasks/${name}`);
    expect(screen.getByRole("link", { name: "5 failed" }).getAttribute("href")).toBe("/tasks/blocked");
  });
});

describe("a task's page", () => {
  const RUNS = [
    { id: 9, job: "morning_brief", status: "ok", started_ts: NOON - 600_000, finished_ts: NOON - 590_000, trace_id: "tr9", reason: "3 replies to write\nmore", cost_usd: 0.011, scheduled_for: NOON - 600_000 },
    { id: 8, job: "morning_brief", status: "failed", started_ts: NOON - 86_400_000, trace_id: null, reason: "site-backup unreachable", cost_usd: null, scheduled_for: NOON - 86_400_000 },
    { id: 7, job: "other", status: "ok", started_ts: NOON, trace_id: "x", reason: "no", cost_usd: 1, scheduled_for: NOON },
  ];

  it("reads in one look: the name and one sentence, four cells for what it touches, when it runs, its settings, the last runs, and the whole account shut", async () => {
    serve({ history: RUNS });
    await open("/tasks/morning_brief");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Morning brief");
    expect(screen.getByText("Tell me what needs a reply")).toBeTruthy();
    const touches = within(screen.getByRole("list", { name: "What it touches" })).getAllByRole("listitem").map((li) => li.textContent);
    expect(touches).toEqual(["ReadsAs allowed per run", "WritesWaits for your OK", "SendsWeb reads need no tap; nothing else without asking", "ModelOn this machine"]);
    const when = screen.getByRole("region", { name: "Schedule" });
    expect(when.textContent).toContain("Every day at 07:00 AM · America/Los_Angeles");
    expect(when.textContent).toContain("Next run");
    const settings = screen.getByRole("region", { name: "Settings" });
    expect(settings.textContent).toContain("Shows up inToday");
    expect(within(settings).getByRole("link", { name: "work" }).getAttribute("href")).toBe("/spaces/work");
    expect(settings.textContent).toContain("Runs on its own");
    expect(settings.textContent, "the words are under How it works, and the cloud flag is the Model cell").not.toMatch(/What it does|Cloud models|Local only/);
    // THE BUDGET READS AS THE PROTOTYPE'S ROW, a figure and not a field; Change opens the field (a task's own lower budget is the owner's to set).
    expect(within(settings).queryByLabelText("Budget per run in dollars")).toBeNull();
    expect(within(settings).getByText("$0.50")).toBeTruthy();
    expect(within(settings).getByRole("button", { name: "Change the budget per run" })).toBeTruthy();
    expect(settings.textContent).not.toMatch(/Pre-allowed/);                 // nothing here reads a list of steps
    const hist = screen.getAllByTestId("run");
    expect(hist).toHaveLength(2);                                       // another task's run is not this task's
    expect(hist[0]!.textContent).toContain("Finished: 3 replies to write");
    expect(hist[0]!.textContent).toContain("$0.01");
    expect(within(hist[0]!).getByRole("link").getAttribute("href")).toBe("/tasks/morning_brief/runs/tr9");
    expect(hist[1]!.textContent).toContain("Failed: site-backup unreachable");
    expect(within(hist[1]!).queryByRole("link")).toBeNull();
    expect(screen.queryByRole("link", { name: "All runs" })).toBeNull();                      // the heading holds no link
    expect(screen.getByRole("heading", { level: 2, name: "Recent runs" })).toBeTruthy();
    const fold = screen.getByRole("button", { name: "How it works" });
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(/every morning at 7/)).toBeNull();
    fireEvent.click(fold);
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    const said = screen.getByRole("region", { name: "How it works" });
    expect(said.textContent).toContain("“every morning at 7, tell me what needs a reply”");
    expect(said.textContent).toContain("Morning triage · Nov 3");
    expect(said.textContent).toContain("Tell me what needs a reply.");
  });

  it("shows the owner's words and the whole of the instructions, with their line breaks, before the switch is on and without opening anything", async () => {
    const LINES = "Read the inbox.\nList what needs a reply.\nDraft each reply, and stop there.";
    serve({ jobs: [job("morning_brief", { enabled: false, said: "every morning at 7, tell me what needs a reply", instructions: LINES })] });
    await open("/tasks/morning_brief");
    expect(screen.getByRole("button", { name: "How it works" }).getAttribute("aria-expanded")).toBe("false");
    const account = screen.getByRole("region", { name: "What it will do" });
    expect(account.textContent).toContain("“every morning at 7, tell me what needs a reply”");
    expect(account.textContent).toContain(LINES);
    expect(account.querySelector("p.whitespace-pre-wrap")?.textContent, "the breaks are the owner's: drawn, not run together").toBe(LINES);
  });

  it("says what a cloud model is sent in the purple Sends cell, as the route serves it, and not the words for a task held to this machine", async () => {
    serve({ jobs: [job("morning_brief", { model_use: "cloud", allow_cloud: true, model: "anthropic/claude-haiku", touches: { reads: "As allowed per run", writes: "Waits for your OK", sends: ["What it reads, to a cloud model"] } })] });
    await open("/tasks/morning_brief");
    const cells = within(screen.getByRole("list", { name: "What it touches" })).getAllByRole("listitem");
    expect(cells.map((li) => li.textContent)).toEqual(["ReadsAs allowed per run", "WritesWaits for your OK", "SendsWhat it reads, to a cloud model", "ModelCloud models"]);
    expect(cells[2]!.innerHTML).toContain("text-sent");
  });

  it("folds the same words away once the task is on, and draws them once under How it works", async () => {
    serve({ jobs: [job("morning_brief", { enabled: true, instructions: "Read the inbox.\nList what needs a reply." })] });
    await open("/tasks/morning_brief");
    expect(screen.queryByRole("region", { name: "What it will do" })).toBeNull();
    expect(screen.queryByText(/List what needs a reply/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "How it works" }));
    expect(screen.getAllByText(/List what needs a reply/)).toHaveLength(1);
  });

  it("prices a script task's run as local and free: it calls no model", async () => {
    const SCRIPT = job("morning_brief", { kind: "script", instructions: "#!/bin/sh\necho hi", said: "" });
    serve({ jobs: [SCRIPT], history: [{ ...RUNS[0]!, cost_usd: null, price: "none" }] });
    await open("/tasks/morning_brief");
    expect(screen.getByTestId("run").textContent).toContain("local · $0.00");
  });

  it("says when it has not run, and offers Run now and the switch, named for the task, in its head", async () => {
    serve({ jobs: [job("fresh", { last_status: null })], history: [] });
    await open("/tasks/fresh");
    expect(screen.getByText("It has not run yet.")).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 2, name: "Recent runs" })).toBeNull();           // a heading only over runs
    expect(screen.getByRole("button", { name: /Run now/ })).toBeTruthy();
    expect(screen.getByRole("switch", { name: "Fresh" }).getAttribute("aria-checked")).toBe("true");
  });

  it("calls a task made in chat what it will do, never \"You said\" over the model's instructions", async () => {
    const made = job("stretch_reminder", { said: "", instructions: "Stretch to stay flexible and energized", made_in: "Every weekday at 8am, remind me to stretch · Nov 16" });
    serve({ jobs: [made] });
    await open("/tasks/stretch_reminder");
    fireEvent.click(screen.getByRole("button", { name: "How it works" }));
    const account = screen.getByRole("region", { name: "How it works" });
    expect(account.textContent).not.toContain("You said");
    expect(account.textContent).toContain("What it will doStretch to stay flexible and energized");
  });

  it("draws a reminder as its words and when, with no model, budget or approval it does not have", async () => {
    serve({ jobs: [job("call_mum", { kind: "reminder", instructions: "Call mum", said: "remind me to call mum tomorrow at 9am", budget_usd: undefined, summary: "Call mum", asks_model: false, model_use: "none" })],
      history: [{ id: 1, job: "call_mum", status: "ok", started_ts: NOON, trace_id: "t1", cost_usd: null }] });
    await open("/tasks/call_mum");
    const settings = screen.getByRole("region", { name: "Settings" });
    expect(settings.textContent).not.toMatch(/Model|Budget|Before each run/);
    expect(within(screen.getByRole("list", { name: "What it touches" })).getByText("None").closest("li")!.textContent).toBe("ModelNone");
    fireEvent.click(screen.getByRole("button", { name: "How it works" }));
    const account = screen.getByRole("region", { name: "How it works" });
    expect(account.textContent).toContain("What it showsCall mum");
    expect(account.textContent).not.toMatch(/OK in the morning/);
    expect(screen.getByTestId("run").textContent).toContain("local · $0.00");
  });

  it("names the switch for the task, not for its state, and says when a task that is off will not run", async () => {
    serve({ jobs: [job("off_one", { enabled: false }), job("on_one", { enabled: true })] });
    await open("/tasks/off_one");
    const off = screen.getByRole("switch", { name: "Off one" });
    expect(off.getAttribute("aria-checked")).toBe("false");
    expect(screen.queryByRole("switch", { name: /^(On|Off)$/ })).toBeNull();
    expect(screen.getByText("It is off, so it will not run. Switch it on first.")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Run now/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("draws Delete task red, as the prototype does (`btn danger`): it is the one destructive control on the page", async () => {
    serve();
    await open("/tasks/morning_brief");
    const button = screen.getByRole("button", { name: "Delete task" });
    expect(button.className).toMatch(/border-stop/);
  });

  it("asks first, as a chat's delete does: Cancel deletes nothing, Delete takes the task, goes back to the list and says so", async () => {
    serve({}, { "DELETE /schedule/tasks/morning_brief": () => ({ name: "morning_brief", removed: true }) });
    await open("/tasks/morning_brief");
    fireEvent.click(screen.getByRole("button", { name: "Delete task" }));
    const sheet = await screen.findByRole("dialog");
    expect(sheet.textContent).toContain("its runs and what they cost stay in Activity");
    expect(calls("DELETE", "/schedule/tasks/morning_brief")).toHaveLength(0);
    fireEvent.click(within(sheet).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls("DELETE", "/schedule/tasks/morning_brief")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Delete task" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/tasks"));
    expect(calls("DELETE", "/schedule/tasks/morning_brief")).toHaveLength(1);
    expect((await screen.findByTestId("said-toast")).textContent).toBe("Task deleted.");
  });

  it("offers a product job only the switch and Run now, says it is built in, and keeps its whole account, word for word, under How it works", async () => {
    serve();
    await open("/tasks/curate");
    expect(screen.getByText("Built in", { selector: "p,div,span" })).toBeTruthy();
    expect(screen.getByText("Merges and ages what it remembers")).toBeTruthy();
    expect(screen.queryByText(/Merges, ages and holds facts/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "How it works" }));
    const account = screen.getByRole("region", { name: "How it works" });
    expect(account.textContent).toContain("Merges, ages and holds facts");
    expect(account.textContent).toContain("Built in · core/jobs/manifest.py · curate");
    expect(screen.queryByRole("button", { name: "Delete task" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Settings" })).toBeNull();
    expect(document.body.textContent, "the sentence about a diff is gone").not.toMatch(/reviewed in a diff/);
  });

  it("says there is no such task rather than drawing an empty page", async () => {
    serve();
    await open("/tasks/nothing_here");
    expect(await screen.findByText("There is no such task.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open Tasks" }).getAttribute("href")).toBe("/tasks");
  });
});

describe("the budget a switch-on agrees to", () => {
  const PUT = "PUT /schedule/jobs/morning_brief/enabled";
  const put = () => calls("PUT", "/schedule/jobs/morning_brief/enabled").map((c) => c.options?.body);
  /** The field, opened by Change when it is not open yet: the row reads as a figure until then. */
  const amount = () => {
    const change = screen.queryByRole("button", { name: "Change the budget per run" });
    if (change) fireEvent.click(change);
    return screen.getByLabelText("Budget per run in dollars") as HTMLInputElement;
  };
  /** Each taken write reads the schedule again; the test waits for that so nothing is in flight when the mock is reset. */
  const reread = (writes: number) => waitFor(() => expect(exact("GET", "/schedule").length).toBeGreaterThan(writes));

  it("shows the amount beside the switch of a task that is off, and switching on agrees to exactly that amount", async () => {
    serve({ jobs: [job("morning_brief", { enabled: false, budget_usd: 0.5 })] }, { [PUT]: () => ({ name: "morning_brief", enabled: true }) });
    await open("/tasks/morning_brief");
    const how = screen.getByRole("region", { name: "Settings" });
    expect(how.textContent).toContain("Budget per run");
    expect(how.textContent).toContain("$0.50");
    expect(how.textContent).not.toContain("Agreed when you switch it on");              // said only while the field is open
    expect(amount().value).toBe("0.50");
    expect(how.textContent).toContain("Agreed when you switch it on");
    fireEvent.click(screen.getByRole("switch", { name: "Morning brief" }));
    await waitFor(() => expect(put()).toHaveLength(1));
    expect(put()[0]).toEqual({ enabled: true, budget_usd: 0.5 });
    await reread(1);
  });

  it("agrees to the amount the owner typed, and to 0 when they type 0 (a task that stays on this machine)", async () => {
    serve({ jobs: [job("morning_brief", { enabled: false })] }, { [PUT]: () => ({ name: "morning_brief", enabled: true }) });
    await open("/tasks/morning_brief");
    fireEvent.change(amount(), { target: { value: "2.5" } });
    fireEvent.click(screen.getByRole("switch", { name: "Morning brief" }));
    await waitFor(() => expect(put()).toHaveLength(1));
    expect(put()[0]).toEqual({ enabled: true, budget_usd: 2.5 });
    fireEvent.click(screen.getByRole("switch", { name: "Morning brief" }));       // off, then on again with a zero
    await waitFor(() => expect(put()).toHaveLength(2));
    expect(put()[1]).toEqual({ enabled: false });
    fireEvent.change(amount(), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("switch", { name: "Morning brief" }));
    await waitFor(() => expect(put()).toHaveLength(3));
    expect(put()[2]).toEqual({ enabled: true, budget_usd: 0 });
    await reread(3);
  });

  it("will not switch a task on over an amount that is not a number of dollars from 0 to 100, and says why", async () => {
    serve({ jobs: [job("morning_brief", { enabled: false })] }, { [PUT]: () => ({ name: "morning_brief", enabled: true }) });
    await open("/tasks/morning_brief");
    for (const bad of ["", "lots", "-1", "101", "1e2", "0.5.5"]) {
      fireEvent.change(amount(), { target: { value: bad } });
      const sw = screen.getByRole("switch", { name: "Morning brief" });
      expect(sw.hasAttribute("disabled"), `"${bad}"`).toBe(true);
      expect(sw.getAttribute("title")).toBe("Enter the most one run may spend, from $0 to $100, to switch it on.");
      expect(amount().getAttribute("aria-invalid")).toBe("true");
    }
    fireEvent.click(screen.getByRole("switch", { name: "Morning brief" }));
    expect(put()).toHaveLength(0);
    fireEvent.change(amount(), { target: { value: "$100" } });
    expect(screen.getByRole("switch", { name: "Morning brief" }).hasAttribute("disabled")).toBe(false);
  });

  it("changes the amount of a task that is on only when the owner presses Save, and that agrees to the new amount", async () => {
    serve({ jobs: [job("morning_brief", { budget_usd: 1 })] }, { [PUT]: () => ({ name: "morning_brief", enabled: true }) });
    await open("/tasks/morning_brief");
    expect(screen.queryByText(/The most one run may spend on models that bill you/)).toBeNull();
    expect(screen.getByText("$1.00")).toBeTruthy();
    expect(amount().value).toBe("1.00");
    expect(screen.getByText(/The most one run may spend on models that bill you/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save" })).toHaveProperty("disabled", true);        // nothing changed yet
    fireEvent.change(amount(), { target: { value: "0.25" } });
    expect(put()).toHaveLength(0);                                     // typing writes nothing
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(put()).toHaveLength(1));
    expect(put()[0]).toEqual({ enabled: true, budget_usd: 0.25 });
    await reread(1);
    await waitFor(() => expect(screen.queryByLabelText("Budget per run in dollars")).toBeNull());      // Save closes the field
    fireEvent.change(amount(), { target: { value: "abc" } });
    expect(screen.getByRole("button", { name: "Save" })).toHaveProperty("disabled", true);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Budget per run in dollars")).toBeNull();
    expect(screen.getByText("$1.00")).toBeTruthy();                    // Cancel drops the draft
  });

  it("says when the amount was not taken", async () => {
    serve({ jobs: [job("morning_brief", { budget_usd: 1 })] }, { [PUT]: () => { throw new Error("terms could not be written"); } });
    await open("/tasks/morning_brief");
    fireEvent.change(amount(), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Morning brief's budget was not changed — terms could not be written/)).toBeTruthy();
  });

  it("puts a refused switch-on back off", async () => {
    serve({ jobs: [job("morning_brief", { enabled: false })] }, { [PUT]: () => { throw new Error("the task's terms could not be written"); } });
    await open("/tasks/morning_brief");
    fireEvent.click(screen.getByRole("switch", { name: "Morning brief" }));
    expect(await screen.findByText(/Morning brief was not switched on — the task's terms could not be written/)).toBeTruthy();
    expect(screen.getByRole("switch", { name: "Morning brief" }).getAttribute("aria-checked")).toBe("false");
  });

  it("draws no amount for a job the product ships", async () => {
    serve();
    await open("/tasks/curate");
    expect(screen.queryByLabelText("Budget per run in dollars")).toBeNull();
    expect(screen.queryByText("Budget per run")).toBeNull();
  });

  it("says on the row of a task that is off what switching it on agrees to, and sends that amount from the list", async () => {
    serve({ jobs: [job("morning_brief", { enabled: false, budget_usd: 0.5 }), job("local_one", { enabled: false, budget_usd: 0 }), job("running", { budget_usd: 2 })] },
      { [PUT]: () => ({ name: "morning_brief", enabled: true }) });
    await open();
    expect(by("morning_brief").textContent).toContain("$0.50 a run when on");
    expect(by("local_one").textContent).toContain("$0.00 · local a run when on");
    expect(by("running").textContent).not.toMatch(/a run when on/);
    fireEvent.click(within(by("morning_brief")).getByRole("switch"));
    await waitFor(() => expect(put()).toHaveLength(1));
    expect(put()[0]).toEqual({ enabled: true, budget_usd: 0.5 });
    await reread(1);
  });
});

describe("the new-task sheet", () => {
  const FIELDS = { name: "list_my_open_tasks", task: "List my open tasks", every: "week", on: "fri", at: "17:00", tz: "UTC", said: "every Friday at 17:00, list my open tasks", deliver: ["today"] };
  const understand = (body: unknown) => {
    const text = String((body as { sentence?: string }).sentence);
    if (!/at \d/.test(text)) throw Object.assign(new Error("Say a time of day, like “at 7”, “at 17:30” or “at 9pm”."), { status: 400 });
    return { fields: { ...FIELDS, said: text }, when: "Fridays at 17:00 UTC", title: "List my open tasks", budget_usd: 0.5, pre_allows: [] };
  };
  const say = async (text: string) => {
    fireEvent.click(screen.getByRole("button", { name: /New task/ }));
    const box = await screen.findByLabelText("What and when");
    fireEvent.change(box, { target: { value: text } });
    return box;
  };

  it("reads a sentence a moment after the last key, shows what a save would store, and saves it off with one card waiting", async () => {
    vi.useRealTimers();
    serve({}, { "POST /schedule/tasks/understand": understand, "POST /schedule/tasks": () => ({ name: FIELDS.name, enabled: false, approval: 41 }) });
    await open();
    await say("every Friday at 17:00, list my open tasks");
    const save = screen.getByRole("button", { name: "Save task" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    const block = await screen.findByRole("region", { name: "Understood as" }, { timeout: 3000 });
    expect(block.textContent).toContain("Fridays at 17:00 UTC");
    expect(block.textContent).toContain("List my open tasks");
    expect(block.textContent).toContain("Today");
    /* What the card will say, before Save is pressed: a run's budget, nothing pre-allowed, and off until its card is approved. */
    expect(block.textContent).toContain("$0.50 per run");
    expect(block.textContent).toContain("Pre-allowed");
    expect(block.textContent).toContain("None");
    expect(block.textContent).toContain("Off, until you approve its card");
    expect(block.textContent).not.toContain("until you switch it on");
    expect(calls("POST", "/schedule/tasks/understand")[0]!.options!.body).toMatchObject({ sentence: "every Friday at 17:00, list my open tasks", tz: expect.any(String) });
    expect(exact("POST", "/schedule/tasks")).toHaveLength(0);          // reading it saved nothing
    fireEvent.click(screen.getByRole("button", { name: "Save task" }));
    await waitFor(() => expect(exact("POST", "/schedule/tasks")).toHaveLength(1));
    const body = exact("POST", "/schedule/tasks")[0]!.options!.body as Record<string, unknown>;
    expect(body).toMatchObject({ ...FIELDS, said: "every Friday at 17:00, list my open tasks" });
    expect(body.made_in).toMatch(/^New task · /);
    expect(body).not.toHaveProperty("enabled");
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/tasks/list_my_open_tasks"));
    expect(await screen.findByText(/One card is waiting for your tap to turn it on/)).toBeTruthy();
  });

  describe("a typed reminder", () => {
    const TASKED = { ...FIELDS, name: "remind_me_to_call_mum", task: "Remind me to call mum", every: "once", on: "2026-11-06", at: "09:00" };
    const REMINDS = { ...TASKED, name: "call_mum", task: "Call mum", kind: "reminder" };
    const reads = (plain: boolean) => () => ({ fields: TASKED, when: "once on 2026-11-06 at 09:00 UTC", title: "Remind me to call mum", budget_usd: 0.5, pre_allows: [],
      reminder: { fields: REMINDS, when: "once on 2026-11-06 at 09:00 UTC", title: "Call mum", plain } });
    const block = () => screen.findByRole("region", { name: "Understood as" }, { timeout: 3000 });

    it("is said as a reminder with no model before it is saved, and saved as one that is on", async () => {
      vi.useRealTimers();
      serve({}, { "POST /schedule/tasks/understand": reads(true), "POST /schedule/tasks": () => ({ name: "call_mum", enabled: true, approval: null }) });
      await open();
      await say("remind me to call mum tomorrow at 9am");
      const text = (await block()).textContent!;
      expect(text).toContain("A reminder. Today shows these words; no model runs, and it costs nothing.");
      expect(text).toContain("Call mum");
      expect(text).toContain("On, as soon as you save it");
      expect(text).not.toMatch(/per run|Pre-allowed|approve its card/);
      fireEvent.click(screen.getByRole("button", { name: "Save reminder" }));
      await waitFor(() => expect(exact("POST", "/schedule/tasks")).toHaveLength(1));
      expect(exact("POST", "/schedule/tasks")[0]!.options!.body).toMatchObject(REMINDS);
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/tasks/call_mum"));
      expect(await screen.findByText("Call mum is saved, and on. Its words show in Today at that time.")).toBeTruthy();
      expect(screen.queryByText(/waiting for your tap/)).toBeNull();
    });

    it("can be made an AI task instead, and back", async () => {
      vi.useRealTimers();
      serve({}, { "POST /schedule/tasks/understand": reads(true), "POST /schedule/tasks": () => ({ name: TASKED.name, enabled: false, approval: 41 }) });
      await open();
      await say("remind me to call mum tomorrow at 9am");
      await block();
      fireEvent.click(screen.getByRole("button", { name: "Make it an AI task instead" }));
      expect((await block()).textContent).toContain("Off, until you approve its card");
      fireEvent.click(screen.getByRole("button", { name: "Make it a reminder instead" }));
      expect((await block()).textContent).toContain("no model runs");
      fireEvent.click(screen.getByRole("button", { name: "Make it an AI task instead" }));
      fireEvent.click(screen.getByRole("button", { name: "Save task" }));
      await waitFor(() => expect(exact("POST", "/schedule/tasks")).toHaveLength(1));
      const body = exact("POST", "/schedule/tasks")[0]!.options!.body as Record<string, unknown>;
      expect(body).toMatchObject(TASKED);
      expect(body).not.toHaveProperty("kind");
    });

    it("stays an AI task when its words may need a model, with the reminder offered", async () => {
      vi.useRealTimers();
      serve({}, { "POST /schedule/tasks/understand": reads(false) });
      await open();
      await say("remind me to check my mail and summarise it tomorrow at 9am");
      expect((await block()).textContent).toContain("Off, until you approve its card");
      expect(screen.getByRole("button", { name: "Make it a reminder instead" })).toBeTruthy();
    });
  });

  it("says what to say instead when it cannot read the sentence, and keeps Save off", async () => {
    vi.useRealTimers();
    serve({}, { "POST /schedule/tasks/understand": understand });
    await open();
    await say("check the backup sometime");
    expect(await screen.findByText(/Say a time of day/, undefined, { timeout: 3000 })).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save task" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole("region", { name: "Understood as" })).toBeNull();
  });

  it("offers a space to put it in only when there are spaces, and sends the one chosen", async () => {
    vi.useRealTimers();
    serve({ spaces: [{ name: "work", title: "Work" }] }, { "POST /schedule/tasks/understand": understand, "POST /schedule/tasks": () => ({ name: FIELDS.name, enabled: false }) });
    await open();
    await say("every Friday at 17:00, list PRs");
    await screen.findByRole("region", { name: "Understood as" }, { timeout: 3000 });
    fireEvent.change(screen.getByLabelText("Space"), { target: { value: "work" } });
    fireEvent.click(screen.getByRole("button", { name: "Save task" }));
    await waitFor(() => expect(exact("POST", "/schedule/tasks")).toHaveLength(1));
    expect(exact("POST", "/schedule/tasks")[0]!.options!.body).toMatchObject({ space: "work" });
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/tasks/list_my_open_tasks"));
  });

  it("says why a save was refused, and stays", async () => {
    vi.useRealTimers();
    serve({}, { "POST /schedule/tasks/understand": understand, "POST /schedule/tasks": () => { throw new Error("you already have a task called 'list_my_open_tasks'"); } });
    await open();
    await say("every Friday at 17:00, list PRs");
    await screen.findByRole("region", { name: "Understood as" }, { timeout: 3000 });
    fireEvent.click(screen.getByRole("button", { name: "Save task" }));
    expect(await screen.findByText(/That was not saved: you already have a task called/)).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/tasks");
  });
});

describe("model", () => {
  const NOON = new Date(2026, 10, 5, 13, 0).getTime();
  const job = (name: string, over: Record<string, unknown> = {}) => ({
    name, ...facts(name), enabled: false, authored: true, box: "console", every: "day", on: "mon", at: "07:00", tz: "UTC", when: "every day at 07:00 UTC", allow_cloud: false, model: "",
    manual_approve: false, instructions: "Tell me what needs a reply.", how: "", will_fire: false, next_ms: null, last_status: null, last_reason: null, last_occurrence: null,
    last_finished_ms: null, recent: [], space: "", deliver: ["today"], said: "", made_in: "", budget_usd: 0.5, ...over,
  });
  const MODELS = { data: [
    { id: "ollama-local/qwen3", kind: "provider", provider: "ollama-local", label: "qwen3", local: true, available: true, typical_ms: 2200 },
    { id: "anthropic/claude-haiku", kind: "provider", provider: "anthropic", label: "claude-haiku", local: false, available: true, typical_ms: 640 },
  ] };
  const NIGHT = { version: 1, readable: true, says: "", waiting: 0, cards: [], recent: [], refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] } };
  let jobs: Record<string, unknown>[];
  const puts: { path: string; body: unknown }[] = [];

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], now: NOON });
    puts.length = 0;
    jobs = [job("morning_brief"), job("curate", { authored: false, how: "Merges facts", budget_usd: undefined })];
    mocks.api.mockImplementation((path: string, options?: { method?: string; body?: unknown }) => {
      if (options?.method === "PUT" && path.endsWith("/model")) {
        const model = (options.body as { model: string }).model;
        puts.push({ path, body: options.body });
        const cloud = model.startsWith("anthropic/");
        jobs = jobs.map((j) => (j.name === "morning_brief" ? { ...j, model, allow_cloud: cloud, model_use: cloud ? "cloud" : "here" } : j));
        return Promise.resolve({ name: "morning_brief", model });
      }
      if (path === "/schedule") return Promise.resolve({ jobs, history: [], upcoming: [], error: null, scheduler: { alive: true } });
      if (path.startsWith("/ledger")) return Promise.resolve({ by_task: [] });
      if (path === "/models") return Promise.resolve(MODELS);
      if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
      if (path === "/parked") return Promise.resolve(NIGHT);
      if (path.startsWith("/spaces")) return Promise.resolve([]);
      if (path === "/approvals" || path === "/plugins") return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });
  afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); unsay(); });

  async function open(name: string) {
    render(<MemoryRouter initialEntries={[`/tasks/${name}`]}><Routes><Route path="/tasks/*" element={<Tasks />} /></Routes></MemoryRouter>);
    await act(async () => {});
  }
  const howItRuns = () => within(screen.getByRole("region", { name: "Settings" }));

  describe("a task's model", () => {
    it("is a row of the task's page with the menu: Auto while none is pinned, and the sentence that a task cannot switch its own", async () => {
      await open("morning_brief");
      const row = howItRuns();
      expect(row.getByText("Model")).toBeTruthy();
      expect(row.getByText("Chosen here. A task can't switch its own model.")).toBeTruthy();
      expect(row.getByRole("combobox", { name: "model" }).textContent).toContain("Auto");
    });

    it("writes a pick at once and the page follows: a cloud model says it may use models that bill you, and the Model cell reads Cloud models", async () => {
      await open("morning_brief");
      fireEvent.click(howItRuns().getByRole("combobox", { name: "model" }));
      expect(await screen.findByText(/First word in about 2 s · private/)).toBeTruthy();         // the model's own measured speed is in the menu
      fireEvent.click(await screen.findByRole("option", { name: /claude-haiku/ }));
      await waitFor(() => expect(puts).toEqual([{ path: "/schedule/tasks/morning_brief/model", body: { model: "anthropic/claude-haiku" } }]));
      await waitFor(() => expect(howItRuns().getByRole("combobox", { name: "model" }).textContent).toContain("claude-haiku"));
      expect(howItRuns().getByText("A cloud model lets this task use models that bill you, up to its budget.")).toBeTruthy();
      expect(within(screen.getByRole("list", { name: "What it touches" })).getByText("Cloud models").closest("li")!.textContent).toBe("ModelCloud models");
    });

    it("says where a local pick runs, and Auto writes the empty model (the chain)", async () => {
      jobs = [job("morning_brief", { model: "ollama-local/qwen3" })];
      await open("morning_brief");
      expect(howItRuns().getByText("Runs on your network, so what it reads stays home.")).toBeTruthy();
      fireEvent.click(howItRuns().getByRole("combobox", { name: "model" }));
      fireEvent.click(await screen.findByRole("option", { name: "Auto" }));
      await waitFor(() => expect(puts).toEqual([{ path: "/schedule/tasks/morning_brief/model", body: { model: "" } }]));
    });

    it("says why a pick was refused and leaves the task as it was", async () => {
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, options?: { method?: string; body?: unknown }) =>
        options?.method === "PUT" ? Promise.reject(new Error("that model is not listed now")) : base(path, options));
      await open("morning_brief");
      fireEvent.click(howItRuns().getByRole("combobox", { name: "model" }));
      fireEvent.click(await screen.findByRole("option", { name: /qwen3/ }));
      expect(await screen.findByText(/model was not changed — .*that model is not listed now/)).toBeTruthy();
      expect(howItRuns().getByRole("combobox", { name: "model" }).textContent).toContain("Auto");
    });

    it("is not on a product job's page", async () => {
      await open("curate");
      await screen.findByRole("heading", { level: 1, name: "Curate" });
      expect(screen.queryByRole("combobox", { name: "model" })).toBeNull();
    });
  });
});

describe("parked", () => {
  const NOON = new Date(2026, 10, 5, 13, 0).getTime();
  const HOUR = 3_600_000;
  const job = (name: string) => ({
    name, ...facts(name), enabled: true, authored: true, box: "console", every: "day", on: "mon", at: "03:10", tz: "America/Los_Angeles", when: "every day at 03:10", allow_cloud: false,
    manual_approve: false, instructions: "Check every guest finished.", will_fire: true, next_ms: NOON + HOUR, last_status: "ok", last_reason: "", last_finished_ms: NOON - 5 * HOUR,
    last_occurrence: 7, recent: ["ok", "ok"], space: "", deliver: ["today"], said: "after the 3am backup, check every guest", made_in: "", budget_usd: 0.5,
  });
  const park = (id: string, task: string, over: Record<string, unknown> = {}) => ({
    id, approval_id: Number(id.replace(/\D/g, "")), task, run_trace: `task-leg:${task}-1`, plugin: "github", tool: "create_issue", wire_tool: "mcp__github__create_issue",
    action: `create_issue: title ${id}`, why: "create_issue files an issue, and this machine asks first", rule: "irreversible-needs-approval", sources: [], read_something: false,
    parked_ms: NOON - 5 * HOUR, expires_ms: NOON + 60 * HOUR, age_ms: 5 * HOUR, state: "waiting", off_now: false, runnable: true, report: null, ...over,
  });
  const night = (cards: unknown[], over: Record<string, unknown> = {}) => ({ version: 1, readable: true, says: "", waiting: cards.length, cards, recent: [],
    refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] }, ...over });

  function serve(read: unknown, history: unknown[] = [], fail = false) {
    mocks.api.mockImplementation((path: string) => {
      if (path === "/schedule") return Promise.resolve({ jobs: [job("nightly_backup_check"), job("receipts_filer")], history, upcoming: [], error: null, scheduler: { alive: true } });
      if (path.startsWith("/ledger")) return Promise.resolve({ by_task: [] });
      if (path === "/parked") return fail ? Promise.reject(new Error("the sentinel's folder is gone")) : Promise.resolve(read);
      if (path === "/approvals" || path === "/plugins" || path.startsWith("/spaces")) return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  }
  async function open(at = "/tasks") {
    render(<MemoryRouter initialEntries={[at]}><Routes><Route path="/tasks/*" element={<Tasks />} /></Routes></MemoryRouter>);
    await act(async () => {});
  }

  beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); });
  afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); });

  describe("Parked overnight", () => {
    const A = park("park-1", "nightly_backup_check"), B1 = park("park-2", "receipts_filer"), B2 = park("park-3", "receipts_filer");

    it("is the heading with a count, the morning cards grouped by task, and the note that says why they wait", async () => {
      serve(night([A, B1, B2]));
      await open();
      const section = screen.getByRole("region", { name: "Parked overnight" });
      expect(within(section).getByRole("heading", { level: 2 }).textContent).toBe("Parked overnight3");
      expect(within(section).getAllByTestId("morning-group").map((g) => g.querySelector("p")!.textContent)).toEqual([
        "Nightly backup check · 1 step parked", "Receipts filer · 2 steps parked"]);
      const cards = within(section).getAllByTestId("morning-card");
      expect(cards).toHaveLength(3);
      for (const card of cards) expect(within(card).getAllByRole("button").map((b) => b.textContent)).toEqual(["Allow once", "Deny"]);
      expect(section.textContent).toContain("A write that needs your yes waits here and on Today.");
      for (const never of ["For this task", "Always", "every run", "Allow all"]) expect(section.textContent).not.toContain(never);
    });

    it("sits above the owner's tasks, and a task's row says how many cards it has waiting", async () => {
      serve(night([B1, B2]));
      await open();
      const section = screen.getByRole("region", { name: "Parked overnight" });
      const yours = screen.getByRole("region", { name: "Your tasks" });
      expect(section.compareDocumentPosition(yours) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      const [backup, receipts] = screen.getAllByTestId("task");
      expect(backup!.textContent).not.toContain("waiting");
      expect(receipts!.textContent).toContain("2 waiting for your OK");
    });

    it("draws nothing for a quiet night, and says a read that failed while the tasks still draw", async () => {
      serve(night([]));
      await open();
      expect(screen.queryByRole("region", { name: "Parked overnight" })).toBeNull();
      expect(screen.getAllByTestId("task")).toHaveLength(2);
      mocks.api.mockReset();
      serve(night([]), [], true);
      document.body.innerHTML = "";
      await open();
      const section = screen.getByRole("region", { name: "Parked overnight" });
      expect(within(section).getByText(/Could not read what your tasks kept for you: the sentinel's folder is gone/)).toBeTruthy();
      expect(within(section).getByRole("button", { name: "Retry" })).toBeTruthy();
      expect(screen.getAllByTestId("task")).toHaveLength(2);
    });

    it("draws thirty of a flood and says how many it is not drawing", async () => {
      const many = Array.from({ length: 45 }, (_, i) => park(`park-${100 + i}`, "receipts_filer"));
      serve(night(many));
      await open();
      expect(within(screen.getByRole("region", { name: "Parked overnight" })).getAllByTestId("morning-card")).toHaveLength(30);
      expect(screen.getByText("Showing the first 30 of 45.")).toBeTruthy();
    });
  });

  describe("Decided today (the page leads with the owner's tasks)", () => {
    const done = (id: number, state: string) => ({ approval_id: id, run_trace: `task-leg:t-${id}`, plugin: "github", tool: "create_issue", state, decided_ms: NOON - HOUR,
      says: state === "denied" ? "" : "Allowed; the agent reported: ok", action: `create_issue ${id}` });
    const eight = Array.from({ length: 8 }, (_, i) => done(10 + i, i % 2 ? "denied" : "allowed"));

    it("draws no decided card on the first screen: 'Your tasks' is first, and one closed row says how many were decided", async () => {
      serve(night([], { recent: eight }));
      await open();
      expect(screen.queryByTestId("morning-card")).toBeNull();
      expect(screen.queryByRole("region", { name: "Parked overnight" })).toBeNull();
      const fold = screen.getByRole("button", { name: /Decided today · 8/ });
      expect(fold.getAttribute("aria-expanded")).toBe("false");
      const yours = screen.getByRole("region", { name: "Your tasks" });
      const decided = screen.getByRole("region", { name: "Decided today" });
      expect(yours.compareDocumentPosition(decided) & Node.DOCUMENT_POSITION_FOLLOWING, "history sits under the tasks").toBeTruthy();
      fireEvent.click(fold);
      expect(fold.getAttribute("aria-expanded")).toBe("true");
      expect(within(decided).getAllByTestId("morning-card")).toHaveLength(8);
    });

    it("leaves waiting cards on top, and the decided ones still folded", async () => {
      serve(night([park("park-1", "nightly_backup_check")], { recent: eight }));
      await open();
      const lead = screen.getByRole("region", { name: "Parked overnight" });
      expect(within(lead).getAllByTestId("morning-card")).toHaveLength(1);
      expect(screen.getAllByTestId("morning-card")).toHaveLength(1);
      expect(screen.getByRole("button", { name: /Decided today · 8/ })).toBeTruthy();
    });
  });

  describe("a run's history", () => {
    const runs = (trace: string) => [{ id: 7, job: "nightly_backup_check", started_ts: NOON - 5 * HOUR, finished_ts: NOON - 5 * HOUR + 40_000, status: "ok", trace_id: trace, reason: null, scheduled_for: NOON - 5 * HOUR, cost_usd: 0.003 }];
    const line = () => screen.getByTestId("run").textContent!;

    it("says a run that finished with a step still waiting parked it for the owner, and marks it amber", async () => {
      const A = park("park-1", "nightly_backup_check");
      serve(night([A]), runs(A.run_trace));
      await open("/tasks/nightly_backup_check");
      expect(line()).toContain("Finished · 1 step parked for you");
      expect(screen.getByTestId("run").querySelector(".bg-signal-solid")).not.toBeNull();
    });

    it("says Finished · 1 card parked once the card was dealt with, and no longer amber", async () => {
      const trace = "task-leg:nightly_backup_check-1";
      serve(night([], { recent: [{ approval_id: 7, run_trace: trace, plugin: "github", tool: "create_issue", state: "allowed", decided_ms: NOON - HOUR, says: "Allowed; the agent reported: ok", action: "x" }] }), runs(trace));
      await open("/tasks/nightly_backup_check");
      expect(line()).toContain("Finished · 1 card parked");
      expect(screen.getByTestId("run").querySelector(".bg-signal-solid")).toBeNull();
    });

    it("does not say the count twice: the record's line stands alone where the run's own sentence is the same fact", async () => {
      const A = park("park-1", "nightly_backup_check");
      serve(night([A]), runs(A.run_trace).map((r) => ({ ...r, reason: "1 step parked for you. It has not run." })));
      await open("/tasks/nightly_backup_check");
      expect(line()).toContain("Finished · 1 step parked for you");
      expect(line()).not.toContain("It has not run");
    });

    it("says plain Finished for a run that parked nothing", async () => {
      serve(night([]), runs("task-leg:other-1"));
      await open("/tasks/nightly_backup_check");
      expect(line()).toContain("Finished");
      expect(line()).not.toContain("parked");
    });
  });
});

describe("run page", () => {
  const NOON = new Date(2026, 10, 15, 13, 0).getTime();
  const NAME = "say_good_morning_in_one_short_sentence";
  const TRACE = "task-leg:abc-1";
  const job = { name: NAME, ...facts(NAME), enabled: true, authored: true, box: "console", every: "day", on: "mon", at: "07:00", tz: "UTC", when: "every weekday at 07:00", allow_cloud: false,
    manual_approve: false, instructions: "Say good morning.", how: "", will_fire: true, next_ms: NOON, last_status: "ok", recent: ["ok"], space: "", deliver: ["today"], said: "", made_in: "" };
  const NIGHT = { version: 1, readable: true, says: "", waiting: 0, cards: [], recent: [], refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] } };

  function serve(run: Record<string, unknown> | Error, occurrence: Record<string, unknown> = { status: "ok", cost_usd: 0.0123 }) {
    mocks.api.mockImplementation((path: string) => {
      if (path === "/schedule") return Promise.resolve({ jobs: [job], upcoming: [], scheduler: { alive: true },
        history: [{ id: 1, job: NAME, trace_id: TRACE, started_ts: NOON - 3600_000, scheduled_for: NOON - 3600_000, ...occurrence }] });
      if (path === "/parked") return Promise.resolve(NIGHT);
      if (path.startsWith("/runs/")) return run instanceof Error ? Promise.reject(run) : Promise.resolve(run);
      if (path.startsWith("/ledger")) return Promise.resolve({ by_task: [] });
      return Promise.resolve([]);
    });
  }
  async function open() {
    render(<MemoryRouter initialEntries={[`/tasks/${NAME}`]}><Routes><Route path="/tasks/*" element={<Tasks />} /></Routes></MemoryRouter>);
    await act(async () => {});
  }

  beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); });
  afterEach(() => { cleanup(); vi.useRealTimers(); mocks.api.mockReset(); });

  describe("a run of a task, opened from History", () => {
    it("links the History row to the run's report, under the task, not to the trace", async () => {
      serve({ trace_id: TRACE, status: "ok", output: "Good morning!" });
      await open();
      const row = within(screen.getByTestId("run")).getByRole("link");
      expect(row.getAttribute("href")).toBe(`/tasks/${NAME}/runs/${encodeURIComponent(TRACE)}`);
    });

    it("opens with the task's name, the answer open first, and the way back to the task", async () => {
      serve({ trace_id: TRACE, status: "ok", output: "Good morning! Have a lovely day." });
      await open();
      await act(async () => { screen.getByTestId("run").querySelector("a")!.click(); });
      await act(async () => {});
      expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Say good morning in one short sentence");
      expect(document.body.textContent).not.toMatch(/say_good_morning|Waterfall|Back to Activity/);
      const answer = screen.getByTestId("run-answer");
      expect(answer.textContent).toContain("Good morning! Have a lovely day.");
      expect(answer.querySelector("button")).toBeNull();
      expect(screen.getByTestId("back-to-task").textContent).toBe("Back to Say good morning in one short sentence");
      expect(screen.getByTestId("back-to-task").getAttribute("href")).toBe(`/tasks/${NAME}`);
      expect(screen.getByTestId("see-the-work").getAttribute("href")).toBe(`/chat/run/${encodeURIComponent(TRACE)}`);
      expect(screen.getByText(/Finished/).textContent).toMatch(/Finished · \$0\.01/);
    });

    it("says why a run that failed failed, and never prints a blank answer", async () => {
      serve({ trace_id: TRACE, status: "error", output: "" }, { status: "failed", reason: "The model could not be reached." });
      await open();
      await act(async () => { screen.getByTestId("run").querySelector("a")!.click(); });
      await act(async () => {});
      expect(screen.getByTestId("run-failed").textContent).toContain("The model could not be reached.");
      expect(screen.getByTestId("run-answer").textContent).toContain("It finished without saying anything.");
    });

    it("says plainly when the run is gone", async () => {
      serve(new Error("not found"));
      await open();
      await act(async () => { screen.getByTestId("run").querySelector("a")!.click(); });
      await act(async () => {});
      expect(screen.queryByTestId("run-answer")).toBeNull();
    });

    it("keeps the Tasks door lit and draws no second crumb above its own", () => {
      expect(parentOf(`/tasks/${NAME}/runs/${encodeURIComponent(TRACE)}`, VIEWS)).toBeNull();
      expect(parentOf(`/tasks/${NAME}`, VIEWS)).toEqual({ to: "/tasks", label: "Tasks" });
      // Drawn in the task's own narrow column, so the report lines up under its title as the task page does.
      expect(narrowColumn(`/tasks/${NAME}/runs/${encodeURIComponent(TRACE)}`)).toBe(true);
      expect(narrowColumn("/tasks/a/runs")).toBe(false);
    });
  });
});

describe("schedule editor", () => {
  const NOON = new Date(2026, 10, 15, 12, 0).getTime();
  const NAME = "morning_brief";
  const BASE = { name: NAME, ...facts(NAME), enabled: true, authored: true, box: "console", every: "day", on: "mon", at: "07:00", tz: "owner", when: "every day at 07:00", allow_cloud: false,
    manual_approve: false, instructions: "Brief me.", how: "", will_fire: true, next_ms: Date.UTC(2026, 10, 16, 22, 0), last_status: null, recent: [], space: "", deliver: ["today"], said: "", made_in: "" };

  let job: Record<string, unknown> = BASE;
  function serve(put: unknown = { name: NAME }) {
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === `/schedule/jobs/${NAME}` && init?.method === "PUT") return put instanceof Error ? Promise.reject(put) : Promise.resolve(put);
      if (path === "/schedule") return Promise.resolve({ jobs: [job], upcoming: [], scheduler: { alive: true }, history: [] });
      if (path === "/settings") return Promise.resolve({ settings: [{ key: "assistant.tz", value: "Asia/Tokyo" }] });
      if (path === "/parked") return Promise.resolve({ version: 1, readable: true, says: "", waiting: 0, cards: [], recent: [], refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] } });
      if (path.startsWith("/ledger")) return Promise.resolve({ by_task: [] });
      return Promise.resolve([]);
    });
  }
  async function open() {
    render(<MemoryRouter initialEntries={[`/tasks/${NAME}`]}><Routes><Route path="/tasks/*" element={<Tasks />} /></Routes></MemoryRouter>);
    await act(async () => {});
  }
  const puts = () => mocks.api.mock.calls.filter(([p, i]) => p === `/schedule/jobs/${NAME}` && i?.method === "PUT");

  beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); });
  afterEach(() => { cleanup(); vi.useRealTimers(); mocks.api.mockReset(); job = BASE; });

  describe("the task schedule editor", () => {
    it("shows the schedule in the owner's zone and the next run", async () => {
      serve();
      await open();
      const row = document.querySelector('[data-spec="task.schedule"]') as HTMLElement;
      await waitFor(() => expect(row.textContent).toContain("Every day at 07:00 AM · Your time zone (Asia/Tokyo)"));
      expect(screen.getByText("Next run")).toBeTruthy();
      /* On the owner's clock, as the row above: 07:00 in Tokyo, whatever zone this browser is in. */
      expect(row.parentElement!.textContent).toMatch(/Next run.*07:00/);
    });

    it("offers every day, weekdays and once a week with a day, and saves the fields the route takes", async () => {
      serve();
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      const form = screen.getByRole("form", { name: "Change when this task runs" });
      const how = within(form).getByRole("combobox", { name: "How often" }) as HTMLSelectElement;
      expect([...how.options].map((o) => o.textContent)).toEqual(["Every day", "Weekdays (Monday to Friday)", "Once a week", "Once, on a date", "Every few minutes or hours"]);
      fireEvent.change(how, { target: { value: "week" } });
      fireEvent.change(within(form).getByRole("combobox", { name: "Day" }), { target: { value: "fri" } });
      fireEvent.change(within(form).getByLabelText("Time"), { target: { value: "17:30" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(puts()[0]![1]).toEqual({ method: "PUT", body: { every: "week", on: "fri", at: "17:30", tz: "owner" } });
      expect((await screen.findByRole("status")).textContent).toContain("Saved");
    });

    it("says the server's refusal as it says it, and keeps the form open", async () => {
      serve(new Error("morning_brief: `at` must be HH:MM, got '25:00'"));
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not saved: morning_brief: `at` must be HH:MM, got '25:00'");
      expect(screen.getByRole("form", { name: "Change when this task runs" })).toBeTruthy();
    });

    it("a cancelled password sheet says what was cancelled, not the act's words bare", async () => {
      serve(Object.assign(new Error("Change when morning_brief runs"), { declined: true }));
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not saved: you cancelled “Change when morning_brief runs”.");
    });

    it.each([
      ["day", "mon", "07:00", "owner"],
      ["weekday", "mon", "08:15", "America/New_York"],
      ["week", "wed", "06:30", "owner"],
      ["once", "2026-12-01", "09:00", "owner"],
    ])("a %s task saved without a change keeps its schedule exactly", async (every, on, at, tz) => {
      job = { ...BASE, every, on, at, tz };
      serve();
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(puts()[0]![1]).toEqual({ method: "PUT", body: { every, on, at, tz } });
    });

    it.each([
      ["30", "30", "minutes"],
      ["120", "2", "hours"],
    ])("an interval task of %s minutes loads as its period and saved without a change stays an interval task", async (on, n, unit) => {
      job = { ...BASE, every: "interval", on, when: "every few minutes" };
      serve();
      await open();
      expect(document.querySelector('[data-spec="task.schedule"]')!.textContent).toContain("Every few minutes");   // no time of day and no zone beside it
      expect(document.querySelector('[data-spec="task.schedule"]')!.textContent).not.toContain("Your time zone");
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      const form = screen.getByRole("form", { name: "Change when this task runs" });
      expect((within(form).getByRole("combobox", { name: "How often" }) as HTMLSelectElement).value).toBe("interval");
      expect((within(form).getByLabelText("Every") as HTMLInputElement).value).toBe(n);
      expect((within(form).getByRole("combobox", { name: "Unit" }) as HTMLSelectElement).value).toBe(unit);
      expect(within(form).queryByLabelText("Time")).toBeNull();          // a grid from the epoch: no time of day and no zone to set
      fireEvent.click(within(form).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(puts()[0]![1]).toEqual({ method: "PUT", body: { every: "interval", on, at: "07:00", tz: "owner" } });
    });

    it("turns a daily task into one every 2 hours, and refuses a period under five minutes without sending it", async () => {
      serve();
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      const form = screen.getByRole("form", { name: "Change when this task runs" });
      fireEvent.change(within(form).getByRole("combobox", { name: "How often" }), { target: { value: "interval" } });
      fireEvent.change(within(form).getByLabelText("Every"), { target: { value: "3" } });
      fireEvent.change(within(form).getByRole("combobox", { name: "Unit" }), { target: { value: "minutes" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toBe("A task runs at most every 5 minutes, in whole minutes or hours.");
      expect(puts()).toHaveLength(0);
      fireEvent.change(within(form).getByLabelText("Every"), { target: { value: "2" } });
      fireEvent.change(within(form).getByRole("combobox", { name: "Unit" }), { target: { value: "hours" } });
      fireEvent.click(within(form).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(puts()).toHaveLength(1));
      expect(puts()[0]![1]).toEqual({ method: "PUT", body: { every: "interval", on: "120", at: "07:00", tz: "owner" } });
    });

    it.each([
      ["owner", Date.UTC(2026, 10, 15, 20, 0), "2026-11-16"],                   // 05:00 in Tokyo, the owner's zone
      ["America/Los_Angeles", Date.UTC(2026, 10, 16, 4, 0), "2026-11-15"],      // 20:00 in Los Angeles
    ])("switched to a one-off, a task on the zone %s starts on today there, not on the UTC date", async (tz, now, today) => {
      vi.setSystemTime(now);
      job = { ...BASE, tz };
      serve();
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      fireEvent.change(screen.getByRole("combobox", { name: "How often" }), { target: { value: "once" } });
      expect((screen.getByLabelText("Date") as HTMLInputElement).value).toBe(today);
    });

    it("a one-off offers its date", async () => {
      job = { ...BASE, every: "once", on: "2026-12-01" };
      serve();
      await open();
      fireEvent.click(screen.getByRole("button", { name: "Change when this task runs" }));
      expect((screen.getByLabelText("Date") as HTMLInputElement).value).toBe("2026-12-01");
    });
  });
});
