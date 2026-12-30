/* How it works (`/security`): the four walls and the legend are the product's fixed words, said in plain language with how each is built one fold behind them; the rooms table, the drawing,
 * the recent blocks and the agents roster (a section at the foot: who works for you) are read live. A read that failed is said on its own section, never drawn as an empty one, and
 * "See an example" appears only when a real turn exists to open. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import HowItWorks from "../src/surfaces/howitworks/HowItWorks";
import AgentsPage from "../src/surfaces/advanced/AgentsPage";

const SSH = (host: string) => ({ host, address: "10.0.0.9", port: 22, scheme: "ssh" });
const PLUGINS = [
  { name: "filesystem", title: "Filesystem", state: "installed", hosts: [] },
  { name: "github", title: "GitHub", state: "installed", hosts: ["api.github.com", "codeload.github.com"] },
  { name: "slack", title: "Slack", state: "disabled", hosts: ["slack.com"] },
  { name: "half", title: "Half-added", state: "needs_accept", hosts: ["half.example"] },
  { name: "homelab-ops", title: "Homelab Ops", state: "installed", hosts: [], lan: [SSH("pve.home.example"), SSH("apps.home.example"), SSH("files.home.example")] },
  { name: "gatus", title: "Gatus", state: "installed", hosts: [], lan: [{ host: "status.home.example", address: "10.0.0.8", port: 443, scheme: "https" }] },
  { name: "sixth", title: "Sixth", state: "installed", hosts: [] },
];
const ROOMS = [{ plugin: "github", room: "r1", up_s: 960, busy: false, runtime: "gvisor" }];
const BLOCK = { ts_ms: Date.UTC(2026, 10, 6, 14, 2), tool: "mcp__github__create_issue", plain: "GitHub asked to post, and you had it on Ask.", rule: "ask" };

const ROSTER = { count: 0, tiers: {}, door: { routes: [], decisions_today: 0, chain: null }, principals: [] };

type Over = Partial<Record<"/plugins" | "/rooms" | "/audit" | "/sessions" | "/providers" | "/agents", () => Promise<unknown>>>;
function serve(over: Over = {}) {
  mocks.api.mockImplementation((path: string) => {
    const key = (["/plugins", "/rooms", "/audit", "/sessions", "/providers", "/agents"] as const).find((k) => path === k || path.startsWith(`${k}?`));
    const given = key && over[key];
    if (given) return given();
    if (key === "/plugins") return Promise.resolve(PLUGINS);
    if (key === "/rooms") return Promise.resolve(ROOMS);
    if (key === "/audit") return Promise.resolve({ lines: [BLOCK] });
    if (key === "/sessions") return Promise.resolve([{ id: "s 1" }]);
    if (key === "/providers") return Promise.resolve({ providers: [{ slug: "anthropic", name: "Anthropic (Claude)", state: "ready" }, { slug: "openai", name: "OpenAI", state: "needs-key" }] });
    if (key === "/agents") return Promise.resolve(ROSTER);
    return Promise.resolve([]);
  });
}
const open = () => render(<MemoryRouter><HowItWorks /></MemoryRouter>);
beforeEach(() => { mocks.api.mockReset(); });

describe("the Recent blocks heading", () => {
  it("holds its own link to Activity's Full record, as the prototype's does", async () => {
    serve();
    open();
    const heading = await screen.findByRole("heading", { level: 2, name: /^Recent blocks/ });
    expect(within(heading).getByRole("link", { name: "Full record" }).getAttribute("href")).toBe("/activity/audit");
  });
});

describe("how each wall is built", () => {
  it("says the walls without the engineering, and keeps the engineering one fold away", async () => {
    serve();
    open();
    const walls = within(await screen.findByRole("list", { name: "the four walls" }));
    for (const line of walls.getAllByRole("listitem")) expect(line.textContent).not.toMatch(/Go process|non-root|read-only|cap_drop|capabilit|hostd|fail-closed/i);
    const drawing = (await screen.findByRole("img", { name: /OpenAssist architecture/ })).textContent ?? "";
    expect(drawing).not.toMatch(/fail-closed|cap_drop|non-root|read-only root|hostd/);
    const fold = screen.getByTestId("walls-built");
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(fold);
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    const built = within(screen.getByRole("list", { name: "how each wall is built", hidden: true })).getAllByRole("listitem", { hidden: true }).map((li) => li.textContent).join(" ");
    expect(built).toMatch(/written in Go/);
    expect(built).toMatch(/fail-closed/);
    expect(built).toMatch(/cap_drop ALL/);
    expect(built).toMatch(/read-only root filesystem/);
  });
});

describe("who works for you", () => {
  it("is a section at the foot, read from the agents roster, which was Advanced's Agents page", async () => {
    serve({ "/agents": () => Promise.resolve({ ...ROSTER, count: 1, principals: [{
      name: "session", title: "Chat", role: "Talks with you.", never: "leave this machine without a card", kind: "turn", tier: "T3", runs_in: "the agent", box: null, job: null, scope: null, lane: null,
      thinks: true, taint: null, state: "idle", last_run: null, tokens_today: null, cost_today: null, route: "chat once", reaches: { network: null, files: null, door: null } }] }) });
    open();
    expect(await screen.findByRole("heading", { level: 2, name: "Who works for you" })).toBeTruthy();
    const card = await screen.findByRole("link", { name: "Chat" }, { timeout: 8000 });
    expect(card.getAttribute("href")).toBe("/advanced/agents/session");
    expect(document.getElementById("agents")?.contains(card)).toBe(true);
    expect(mocks.api.mock.calls.some(([p]) => p === "/agents")).toBe(true);
  });
});

describe("Advanced's Agents page", () => {
  it("is a page of its own with its heading at /advanced/agents, not a jump into How it works", async () => {
    serve();
    render(<MemoryRouter initialEntries={["/advanced/agents"]}><AgentsPage /></MemoryRouter>);
    expect(screen.getByRole("heading", { level: 1, name: "Agents" })).toBeTruthy();
    expect(await screen.findByRole("region", { name: "Agents" })).toBeTruthy();
    expect(mocks.api.mock.calls.some(([p]) => p === "/agents")).toBe(true);
  });
});

describe("the fixed words", () => {
  it("names the four walls and what each drawing colour means", async () => {
    serve();
    open();
    const walls = within(await screen.findByRole("list", { name: "the four walls" }));
    expect(walls.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      expect.stringContaining("The agent holds nothing"), expect.stringContaining("The sentinel decides"),
      expect.stringContaining("Each connector is sealed"), expect.stringContaining("Keys stay in the vault"),
    ]);
    expect(walls.getByText(/If it can’t decide, it refuses\./)).toBeTruthy();
    const legend = within(screen.getByRole("list", { name: "what the drawing says" }));
    for (const words of ["Stays inside your network, a connector's hosts there included", "Leaves: web pages, cloud models, a connector's public hosts", "Blocked"]) {
      expect(legend.getByText(words)).toBeTruthy();
    }
  });

  it("draws the architecture with the rooms that exist and the models that can answer, and no room that is not installed", async () => {
    serve();
    open();
    const drawing = await screen.findByRole("img", { name: /OpenAssist architecture/ });
    // Under the nav width the drawing gives way to its path stacked, one step under the other, with no sideways scroll to find.
    expect(screen.getByRole("region", { name: "Architecture drawing" }).className).toContain("max-nav:hidden");
    const path = screen.getByRole("list", { name: "How a call travels" });
    expect(path.className).toContain("nav:hidden");
    expect(within(path).getAllByRole("listitem").map((li) => li.querySelector("b")?.textContent)).toEqual(["You", "Agent", "Sentinel", "Broker", "A room per connector"]);
    expect(screen.queryByText(/Swipe the drawing/)).toBeNull();
    await waitFor(() => expect(drawing.textContent).toContain("GitHub"));
    expect(drawing.textContent).toContain("Filesystem");
    expect(drawing.textContent).toContain("Anthropic");
    expect(drawing.textContent).not.toContain("OpenAI");
    expect(drawing.textContent).not.toContain("Half-added");
  });

  it("draws every installed connector with what its Access card lists: a host of your own network is never offline", async () => {
    serve();
    open();
    const drawing = await screen.findByRole("img", { name: /OpenAssist architecture/ });
    await waitFor(() => expect(drawing.textContent).toContain("Sixth"));
    expect(drawing.textContent).toContain("pve.home.example");
    expect(drawing.textContent).toContain("and 2 more");
    expect(drawing.textContent).toContain("status.home.example");
    const table = within(screen.getByRole("table"));
    const row = (name: string) => within(table.getByRole("link", { name }).closest("tr")!);
    expect(row("Homelab Ops").queryByText("none · offline")).toBeNull();
    expect(row("Homelab Ops").getByText("files.home.example").textContent).toBe("files.home.example · your network · SSH");
    expect(row("Gatus").getByText("status.home.example").textContent).toBe("status.home.example · your network");
  });
});

describe("rooms right now", () => {
  it("says Running for a room the broker lists, Idle for an installed one it does not, Stopped for a connector that is off, and lists the hosts", async () => {
    serve();
    open();
    const table = within(await screen.findByRole("table"));
    const row = (name: string) => within(table.getByRole("link", { name }).closest("tr")!);
    await waitFor(() => expect(row("GitHub").getByText("Running")).toBeTruthy());
    expect(row("GitHub").getByText("up 16 min")).toBeTruthy();
    expect(row("GitHub").getByText("api.github.com")).toBeTruthy();
    expect(row("GitHub").getByText("codeload.github.com")).toBeTruthy();
    expect(row("Filesystem").getByText("Idle")).toBeTruthy();
    expect(row("Filesystem").getByText("none · offline")).toBeTruthy();
    expect(row("Slack").getByText("Stopped")).toBeTruthy();
    expect(table.queryByText("Half-added")).toBeNull();
    expect(screen.getByText("1 running")).toBeTruthy();
    expect(table.getByRole("link", { name: "GitHub" }).getAttribute("href")).toBe("/plugins/github");
  });

  it("says when the rooms could not be asked, rather than drawing every connector as Idle", async () => {
    serve({ "/rooms": () => Promise.reject(new ApiError(503, "the rooms broker did not answer", "rooms_unreachable")) });
    open();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not ask which rooms run");
    const table = within(await screen.findByRole("table"));
    expect(table.queryByText("Idle")).toBeNull();
    expect(table.queryByText("Running")).toBeNull();
    expect(screen.queryByText(/\d+ running/)).toBeNull();
  });

  it("says plainly when nothing is installed", async () => {
    serve({ "/plugins": () => Promise.resolve([]), "/rooms": () => Promise.resolve([]) });
    open();
    expect(await screen.findByText(/No connector is installed, so no room exists/)).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("says the connectors could not be read, with a way to try again", async () => {
    serve({ "/plugins": () => Promise.reject(new ApiError(500, "the store failed", "boom")) });
    open();
    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.getByText(/Could not read the connectors/)).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("recent blocks", () => {
  it("lists what the sentinel refused, by the tool's own name and the plain reason", async () => {
    serve();
    open();
    const list = within(await screen.findByRole("list", { name: "recent blocks" }));
    expect(list.getByText("create_issue")).toBeTruthy();
    expect(list.getByText("GitHub asked to post, and you had it on Ask.")).toBeTruthy();
    expect(list.getByText("Blocked")).toBeTruthy();
    expect(mocks.api.mock.calls.some(([p]) => p === "/audit?decision=deny&limit=6")).toBe(true);
  });

  it("says nothing was blocked only when the log answered with none, and says the log failed when it did", async () => {
    serve({ "/audit": () => Promise.resolve({ lines: [] }) });
    const first = open();
    expect(await screen.findByText("Nothing has been blocked lately.")).toBeTruthy();
    first.unmount();
    mocks.api.mockReset();
    serve({ "/audit": () => Promise.reject(new ApiError(500, "the log failed", "boom")) });
    open();
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Retry" }).length).toBe(1));
    expect(screen.getByText(/Could not read the audit log/)).toBeTruthy();
    expect(screen.queryByText("Nothing has been blocked lately.")).toBeNull();
  });
});

describe("what a turn looks like", () => {
  it("links See an example to the trace of the most recent real turn", async () => {
    serve();
    open();
    const link = await screen.findByRole("link", { name: "See an example" });
    expect(link.getAttribute("href")).toBe("/chat/s%201/trace");
    expect(mocks.api.mock.calls.some(([p]) => p === "/sessions?spoken_in=true&overhead=false&limit=1")).toBe(true);
  });

  it("offers no example when there is no turn to open", async () => {
    serve({ "/sessions": () => Promise.resolve([]) });
    open();
    await screen.findByText("What a turn looks like");
    await waitFor(() => expect(mocks.api.mock.calls.some(([p]) => String(p).startsWith("/sessions"))).toBe(true));
    expect(screen.queryByRole("link", { name: "See an example" })).toBeNull();
  });
});
