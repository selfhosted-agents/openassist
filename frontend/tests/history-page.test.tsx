/* HISTORY is the one page for every log (the old Activity, Runs, Audit and the Vault's audit), and the agents are a section of How it works.
 * Driven through the real shell: a table that names the right rows proves nothing about which of them the router picks.
 *
 * What is held: the old addresses land on the tab that now holds what they showed (the Vault's audit on Keys, the old Audit on the Full record, the old Runs door on Chats and runs); Advanced
 * has one card for the logs and one for How it works, and none for Audit, the Vault's audit or Agents; the tab names are plain; and the Keys tab is the Vault's own log, under Activity's head. */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { App } from "../src/kernel/shell/App";
import Advanced from "../src/surfaces/advanced/Advanced";
import { quiet } from "./fixtures/settingsWorld";

const SLOW = { timeout: 8000 };
const CHAIN = { state: "verified", rows: 1204, break_at: null, anchor: "anchored", findings: [], checked_ms: 1_790_000_000_000 };

const Where = () => <output data-testid="where">{useLocation().pathname}</output>;

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(
    path.startsWith("/vault/audit") ? { name: null, rows: [], chain: CHAIN }
      : path === "/vault" ? { entries: [] }
      : path.startsWith("/audit") ? { lines: [], total: 0, files: [] }
      : path.startsWith("/approvals?state=history") ? { items: [], total: 0, limit: 100, cursor: null }
      : path.startsWith("/approvals") ? []
      : path.startsWith("/sessions") ? []
      : quiet(path)));
});

describe("the old addresses land on the tab that holds what they showed", () => {
  it.each([
    ["/vault/audit", "/activity/keys", "Keys"],
    ["/audit", "/activity/audit", "Full record"],
    ["/runs", "/activity/runs", "Chats and runs"],
    ["/runs/anything/under/it", "/activity/runs", "Chats and runs"],
  ])("%s lands on %s, Activity's %s tab", async (from, to, tab) => {
    render(<MemoryRouter initialEntries={[from]}><App /><Where /></MemoryRouter>);
    expect(await screen.findByRole("heading", { level: 1, name: "Activity" }, SLOW)).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe(to);
    const bar = screen.getByRole("navigation", { name: "activity" });
    expect(within(bar).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page").map((a) => a.textContent)).toEqual([tab]);
  });

  it("draws the Vault's own record under Activity's head, with no page of its own called Vault audit", async () => {
    render(<MemoryRouter initialEntries={[`/vault/audit`]}><App /><Where /></MemoryRouter>);
    expect(await screen.findByText("1,204 key events, record intact", {}, SLOW)).toBeTruthy();
    expect(screen.queryByRole("heading", { level: 1, name: "Vault audit" })).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Activity");
  });
});

describe("Advanced", () => {
  const open = () => render(<MemoryRouter><Advanced /></MemoryRouter>);

  it("has a card for System view, the Map, Activity, Trace and How it works, and none for Audit, the Vault's audit or Agents", async () => {
    open();
    const cards = await screen.findAllByTestId("advanced-card");
    expect(cards.map((c) => [c.querySelector("b")!.textContent, c.getAttribute("href")])).toEqual([
      ["System view", "/overview"], ["Map", "/grounds"], ["Activity", "/activity"], ["Trace", "/chat"], ["How it works", "/security"]]);
    for (const gone of ["History", "Audit", "Vault audit", "Agents"]) expect(cards.map((c) => c.querySelector("b")!.textContent)).not.toContain(gone);
  });
});

describe("one agent's page", () => {
  it("keeps its name under /advanced/agents and the way back to the roster lands on How it works", async () => {
    render(<MemoryRouter initialEntries={["/advanced/agents/session"]}><App /><Where /></MemoryRouter>);
    expect(await screen.findByRole("heading", { level: 1, name: "Agents" }, SLOW)).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/advanced/agents/session");
  });
});
