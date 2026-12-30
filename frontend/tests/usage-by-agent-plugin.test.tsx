/* Activity's Usage tab: who spent it (by agent) and which plugin put tokens back in front of the model (by plugin), as the ledger read serves them. */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import Usage from "../src/surfaces/activity/Usage";

const ledger = {
  window_start_ms: 0, window_end_ms: 1, window_days: 7, runs: 3, model_calls: 4, tool_calls: 5, tokens_in: 1, tokens_out: 1, cache_read: 0, cache_write: 0, cost: 0.4,
  local_runs: 0, overhead_calls: 0, overhead_cost: 0, overhead_share: null, total_input: 1, cache_efficiency: 0.5,
  by_model: [{ model: "gemini-2.5-flash", calls: 2, tokens_in: 1, tokens_out: 1, cost: 0 }], by_task: [], narrative: "", pricebook_age_days: 1, pricebook_stale: false,
  tasks_yesterday: { count: 0, cost_usd: 0, since_ms: 0, until_ms: 0, human: { count: 0, cost_usd: 0 }, automation: { count: 0, cost_usd: 0 } },
  by_agent: [
    { agent: "chat", label: "Chat", calls: 3, tokens: 900, cost: 0.3, price: "priced", cache_efficiency: 0.8 },
    { agent: "job:morning_brief", label: "Morning brief", calls: 1, tokens: 100, cost: 0, price: "local", cache_efficiency: null },
  ],
  by_plugin: [{ plugin: "github", calls: 4, failed: 1, refused: 1, tokens_back: 1100 }],
};

describe("Usage by agent and by connector", () => {
  it("names who spent it with spend or local, and each connector's calls, failures and tokens back", async () => {
    mocks.api.mockImplementation((path: string) => path.startsWith("/ledger/days") ? Promise.resolve({ days: [] }) : path.startsWith("/ledger") ? Promise.resolve(ledger) : Promise.resolve({ settings: [] }));
    render(<MemoryRouter><Usage /></MemoryRouter>);
    const agents = within(await screen.findByRole("region", { name: "Who spent it, this week" }));
    expect(agents.getByText("Chat")).toBeTruthy();
    expect(agents.getByText("Morning brief")).toBeTruthy();
    expect(agents.getByText("local")).toBeTruthy();
    // a bare "80%" beside a share of spend read as the share; it is how much of the prompt came from cache.
    expect(agents.getByText("80% cached")).toBeTruthy();
    const plugins = within(await screen.findByRole("region", { name: "By connector, this week" }));
    expect(plugins.getByText("github")).toBeTruthy();
    expect(plugins.getByText("2")).toBeTruthy();
    expect(plugins.getByText("about 1,100")).toBeTruthy();
  });
});
