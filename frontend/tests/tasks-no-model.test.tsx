/* A task no model can run is not switched on (#217). The New task sheet asks for the model, any configured one on this machine or not; a task the server says no model can run
 * has its switch off with the reason in one line and a way to Models, in the list and on its page; a task that is on can always be switched off. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Tasks from "../src/surfaces/tasks/Tasks";
import { unsay } from "../src/kernel/lib/said";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));

const WHY = "No model is set up yet, so nothing can run it.";
const job = (name: string, over: Record<string, unknown> = {}) => ({
  name, title: name[0]!.toUpperCase() + name.slice(1).replace(/_/g, " "), summary: "Tell me what needs a reply", group: "", icon: "spark", trigger: "schedule",
  touches: { reads: "As allowed per run", writes: "Waits for your OK", sends: [] }, asks_model: true, model_use: "here", enabled: false, authored: true, box: "console", every: "day", on: "mon", at: "07:00", tz: "UTC", when: "every day at 07:00 UTC", allow_cloud: false, model: "", no_model: "",
  manual_approve: false, instructions: "Tell me what needs a reply.", how: "", will_fire: false, next_ms: null, last_status: null, last_reason: null, last_occurrence: null,
  last_finished_ms: null, recent: [], space: "", deliver: ["today"], said: "", made_in: "", budget_usd: 0.5, ...over,
});
const MODELS = { data: [
  { id: "ollama-local/qwen3", kind: "provider", provider: "ollama-local", label: "qwen3", local: true, available: true },
  { id: "anthropic/claude-haiku", kind: "provider", provider: "anthropic", label: "claude-haiku", local: false, available: true },
] };
const QUIET = { version: 1, readable: true, says: "", waiting: 0, cards: [], recent: [], refused: { since_ms: 0, bounds: 0, private: 0, other: 0, count: 0, items: [] } };
const FIELDS = { name: "list_my_open_tasks", task: "List my open tasks", every: "week", on: "fri", at: "17:00", tz: "UTC", said: "every Friday at 17:00, list my open tasks", deliver: ["today"] };

let jobs: Record<string, unknown>[];
let understood: Record<string, unknown>;
const sent: { path: string; method: string; body?: unknown }[] = [];

beforeEach(() => {
  jobs = [];
  understood = { fields: FIELDS, when: "Fridays at 17:00 UTC", budget_usd: 0.5, pre_allows: [], no_model: "" };
  sent.length = 0;
  mocks.api.mockImplementation((path: string, options?: { method?: string; body?: unknown }) => {
    const method = options?.method ?? "GET";
    sent.push({ path, method, body: options?.body });
    if (path === "/schedule") return Promise.resolve({ jobs, history: [], upcoming: [], error: null, scheduler: { alive: true } });
    if (path === "/schedule/tasks/understand") return Promise.resolve(understood);
    if (path === "/schedule/tasks") return Promise.resolve({ name: FIELDS.name, enabled: false, approval: 41 });
    if (path.endsWith("/enabled")) return Promise.resolve({ enabled: true });
    if (path === "/models") return Promise.resolve(MODELS);
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
    if (path.startsWith("/ledger")) return Promise.resolve({ by_task: [] });
    if (path === "/parked") return Promise.resolve(QUIET);
    if (path.startsWith("/spaces") || path === "/approvals" || path === "/plugins") return Promise.resolve([]);
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});
afterEach(() => { cleanup(); mocks.api.mockReset(); unsay(); });

async function open(at = "/tasks") {
  render(<MemoryRouter initialEntries={[at]}><Routes><Route path="/tasks/*" element={<Tasks />} /></Routes></MemoryRouter>);
  await act(async () => {});
}
const enables = () => sent.filter((s) => s.path.endsWith("/enabled"));
const created = () => sent.filter((s) => s.path === "/schedule/tasks" && s.method === "POST");

async function sayIt() {
  fireEvent.click(screen.getByRole("button", { name: /New task/ }));
  fireEvent.change(await screen.findByLabelText("What and when"), { target: { value: "every Friday at 17:00, list my open tasks" } });
  return screen.findByRole("region", { name: "Understood as" }, { timeout: 3000 });
}
const menu = () => screen.getByRole("combobox", { name: "Model" });

describe("the New task sheet asks for the model", () => {
  it("lists every model that is set up, on this machine or not, and sends the one picked", async () => {
    await open();
    await sayIt();
    expect(menu().textContent).toContain("Auto");
    fireEvent.click(menu());
    const local = await screen.findByRole("option", { name: /qwen3/ });
    const cloud = screen.getByRole("option", { name: /claude-haiku/ });
    expect(within(local.closest("[role=group]") as HTMLElement).getByRole("heading").textContent).toBe("Local");
    expect(within(cloud.closest("[role=group]") as HTMLElement).getByRole("heading").textContent).not.toBe("Local");
    fireEvent.click(cloud);
    expect(menu().textContent).toContain("claude-haiku");
    fireEvent.click(screen.getByRole("button", { name: "Save task" }));
    await waitFor(() => expect(created()).toHaveLength(1));
    expect(created()[0]!.body).toMatchObject({ ...FIELDS, model: "anthropic/claude-haiku" });
  });

  it("sends no model when Auto is left, so the task runs on the chat chain", async () => {
    await open();
    await sayIt();
    fireEvent.click(screen.getByRole("button", { name: "Save task" }));
    await waitFor(() => expect(created()).toHaveLength(1));
    expect(created()[0]!.body).not.toHaveProperty("model");
  });

  it("keeps Save off and says why while no model could run it, and lets go once one is picked", async () => {
    understood = { ...understood, no_model: WHY };
    await open();
    await sayIt();
    const save = screen.getByRole("button", { name: "Save task" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(menu().textContent).toContain("Choose a model");
    expect(screen.getByText(WHY)).toBeTruthy();
    fireEvent.click(menu());
    await screen.findByRole("option", { name: /qwen3/ });
    expect(screen.queryByRole("option", { name: "Auto" })).toBeNull();          // the chain cannot run it, so it is not offered
    fireEvent.click(screen.getByRole("option", { name: /qwen3/ }));
    expect(save.disabled).toBe(false);
    expect(screen.queryByText(WHY)).toBeNull();
    fireEvent.click(save);
    await waitFor(() => expect(created()).toHaveLength(1));
    expect(created()[0]!.body).toMatchObject({ model: "ollama-local/qwen3" });
  });

  it("says in the open, under Model, what a cloud pick sends and may spend, and says nothing for Auto or a model on this machine", async () => {
    await open();
    const sheet = await sayIt();
    const spend = /A cloud model: what it reads is sent to anthropic, and it may bill you, up to \$0\.50 a run\./;
    expect(within(sheet).queryByText(spend)).toBeNull();
    fireEvent.click(menu());
    fireEvent.click(await screen.findByRole("option", { name: /claude-haiku/ }));
    expect(within(sheet).getByText(spend).getAttribute("title"), "a line on the page, not a tooltip").toBeNull();
    fireEvent.click(menu());
    fireEvent.click(await screen.findByRole("option", { name: /qwen3/ }));
    expect(within(sheet).queryByText(spend)).toBeNull();
  });

  it("asks for no model of a reminder, which runs none", async () => {
    understood = { ...understood, no_model: WHY, reminder: { fields: { ...FIELDS, kind: "reminder" }, when: "Fridays at 17:00 UTC", plain: true } };
    await open();
    await sayIt();
    expect(screen.queryByRole("combobox", { name: "Model" })).toBeNull();
    expect((screen.getByRole("button", { name: "Save reminder" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("a switch that cannot be turned on", () => {
  it("is off in the list with the reason in one line and a link to Models, and a press sends nothing", async () => {
    jobs = [job("morning_brief", { no_model: WHY }), job("evening_note")];
    await open();
    const row = (name: string) => screen.getAllByTestId("task").find((r) => r.getAttribute("data-task") === name)!;
    const stuck = within(row("morning_brief"));
    const toggle = stuck.getByRole("switch", { name: "Morning brief" }) as HTMLButtonElement;
    expect(toggle.disabled).toBe(true);
    expect(stuck.getByText(WHY)).toBeTruthy();
    expect(stuck.getByRole("link", { name: "Models" }).getAttribute("href")).toBe("/models");
    fireEvent.click(toggle);
    expect(enables()).toHaveLength(0);
    const fine = within(row("evening_note"));
    expect((fine.getByRole("switch") as HTMLButtonElement).disabled).toBe(false);
    expect(fine.queryByRole("link", { name: "Models" })).toBeNull();
  });

  it("can still be switched off when it is on", async () => {
    jobs = [job("morning_brief", { enabled: true, no_model: WHY })];
    await open();
    const toggle = within(screen.getByTestId("task")).getByRole("switch") as HTMLButtonElement;
    expect(toggle.disabled).toBe(false);
    expect(within(screen.getByTestId("task")).getByText(WHY)).toBeTruthy();
    fireEvent.click(toggle);
    await waitFor(() => expect(enables()).toHaveLength(1));
    expect(enables()[0]!.body).toEqual({ enabled: false });
  });

  it("is the same on the task's page: the switch is off and the line links to Models", async () => {
    jobs = [job("morning_brief", { no_model: WHY })];
    await open("/tasks/morning_brief");
    const toggle = screen.getByRole("switch") as HTMLButtonElement;
    expect(toggle.disabled).toBe(true);
    expect(screen.getByText(WHY)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Models" }).getAttribute("href")).toBe("/models");
    fireEvent.click(toggle);
    expect(enables()).toHaveLength(0);
  });

  it("says nothing about a model when one can run the task", async () => {
    jobs = [job("morning_brief")];
    await open("/tasks/morning_brief");
    expect((screen.getByRole("switch") as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByRole("link", { name: "Models" })).toBeNull();
  });
});
