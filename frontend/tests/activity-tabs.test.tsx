/* Activity's frame and its tabs. The frame: a status line whose every figure is a read's own (and absent when its read
 * failed), tabs that are addresses (the four logs, then what you allowed, what it cost and the nightly check), and the old addresses landing on the tab that now holds what they showed. Permissions lists what
 * the gateway holds and Revoke takes it back; Usage is the ledger, with the cap written only on Save; the nightly check reads and files and
 * nothing here acts on a finding; the Full record tells the calls as sentences under the chain's own verdict. */
import { act, fireEvent, render, screen, waitFor, within, cleanup } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CONFIRM_MS } from "../src/kernel/lib/services";
import Activity from "../src/surfaces/activity/Activity";
import { staysHere } from "../src/kernel/lib/hostPlace";
import { parentOf } from "../src/kernel/shell/BackLink";
import { VIEWS } from "../src/surfaces";
import { stamp } from "../src/surfaces/activity/callRows";
import { ApiError } from "../src/kernel/lib/api";
import { cardVerdict, toolTitle, toolVerdict } from "../src/surfaces/activity/words";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const NOON = new Date(2026, 10, 5, 13, 0).getTime();
const MIDNIGHT = new Date(2026, 10, 5).getTime();
type World = Record<string, unknown>;
let world: World;

const FINDINGS = [
  { id: 1, rule: "unknown-principal", what: "A decision came from svc:ghost.", evidence: [], tier: "critical", suggested_action: "Find what presented that identity.", source: "A", page: "sent" },
  { id: 2, rule: "connector-silent", what: "The mail connector has never synced.", evidence: [], tier: "warning", suggested_action: "Press sync.", source: "A", page: null },
  { id: 3, rule: "all-clear", what: "No chain break.", evidence: [], tier: "note", suggested_action: "None.", source: "A", page: null },
  { id: 4, rule: "model", what: "The model thinks the curator drifted.", evidence: [], tier: "warning", suggested_action: "Look.", source: "B", page: null },
];
const run = (extra: Record<string, unknown> = {}) => ({ id: 1, started_ms: NOON - 7_200_000, finished_ms: NOON - 3_600_000, rows_read: {}, pages_sent: 1, error: null, model: null, box_kind: null, phase_b: null, b_kept: 0, b_lowered: 0, ...extra });
const LEDGER = (cost: number, extra: Record<string, unknown> = {}) => ({ cost, runs: 3, cache_efficiency: 0.63, by_model: [], by_task: [], pricebook_stale: false, pricebook_age_days: 2, ...extra });

function defaults(): World {
  return {
    approvals: [], paused: [], plugins: [{ name: "github", title: "GitHub", state: "installed" }], runs: { items: [], total: 0 },
    audit: { lines: [], total: 0, files: [] }, ledger: LEDGER(0.41), settings: { settings: [{ key: "caps.metered_budget_usd_per_day", value: 2 }] },
    grants: { grants: [] }, providers: { providers: [] }, history: { items: [], total: 0, limit: 50, cursor: null }, findings: { state: "none", run: null, findings: [], counts: {}, failure: null, heartbeat_ms: null },
    health: { verify_chain: { checked_ms: NOON - 3_600_000, breaks: [], alert: "unset" } },
    agents: { count: 0, principals: [], tiers: {} }, days: { days: [] },
  };
}

function serve(over: World = {}, down: string[] = []) {
  world = { ...defaults(), ...over };
  mocks.api.mockImplementation((path: string, options?: { method?: string }) => {
    const name = path.startsWith("/approvals/grants") && options?.method === "POST" ? "revoke"
      : path.startsWith("/approvals/grants") ? "grants" : path.startsWith("/approvals?state=history") ? "history"
      : path.startsWith("/approvals?state=paused") ? "paused" : path.startsWith("/approvals") ? "approvals"
      : path.startsWith("/runs") ? "runs" : path.startsWith("/plugins") ? "plugins" : path.startsWith("/audit") ? "audit"
      : path.startsWith("/ledger/days") ? "days" : path.startsWith("/ledger") ? "ledger" : path.startsWith("/settings") ? "settings"
      : path.startsWith("/analyst/run") ? "analystrun" : path.startsWith("/analyst") ? "findings" : path.startsWith("/health") ? "health"
      : path.startsWith("/agents") ? "agents" : path.startsWith("/providers") && options?.method === "DELETE" ? "forget" : path.startsWith("/providers") ? "providers" : "other";
    if (down.includes(name)) return Promise.reject(new Error(`${name} is down`));
    return Promise.resolve(world[name] ?? {});
  });
}
const asked = (prefix: string) => mocks.api.mock.calls.filter(([p]) => String(p).startsWith(prefix));

const Where = () => <output data-testid="where">{useLocation().pathname}</output>;
async function open(at: string) {
  const view = render(
    <MemoryRouter initialEntries={[at]}>
      <Routes><Route path="/activity/*" element={<><Activity /><Where /></>} /></Routes>
    </MemoryRouter>);
  await act(async () => {});
  return view;
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); });
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); });

const status = () => screen.getByRole("status", { name: "status" });
const tabs = () => screen.getByRole("navigation", { name: "activity" });

describe("the frame", () => {
  it("is the head, the status line and the tabs: the four logs first, the Tool calls lit and its readings still the Tool calls", async () => {
    serve();
    await open("/activity");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Activity");
    expect(screen.getByText("What it did for you, and what you allowed.")).toBeTruthy();
    expect(within(tabs()).getAllByRole("link").map((a) => a.textContent)).toEqual(["Tool calls", "Chats and runs", "Full record", "Keys", "Permissions", "Usage", "Nightly check"]);
    expect(within(tabs()).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(
      ["/activity", "/activity/runs", "/activity/audit", "/activity/keys", "/activity/permissions", "/activity/usage", "/activity/analyst"]);
    expect(within(tabs()).getByRole("link", { name: "Tool calls" }).getAttribute("aria-current")).toBe("page");
    expect(within(tabs()).getByRole("link", { name: "Usage" }).getAttribute("href")).toBe("/activity/usage");
  });

  it("says above the status line when a part of the product does not answer, and nothing while all answer", async () => {
    serve({ health: { reachable: { sentinel: true, vault: true, agent: true } } });
    const quiet = await open("/activity");
    expect(screen.queryByTestId("service-banner")).toBeNull();
    quiet.unmount();
    serve({ health: { reachable: { sentinel: true, vault: true, agent: false, runner: false } } });
    await open("/activity");
    // Said once a second read agrees (`services.CONFIRM_MS`): one missed probe is not an outage. A real wait: this file fakes `Date`, which `findBy` times itself by.
    await act(async () => { await new Promise((done) => setTimeout(done, CONFIRM_MS + 500)); });
    const banner = screen.getByTestId("service-banner");
    expect(banner.textContent).toContain("The assistant is not answering");
    expect(banner.compareDocumentPosition(status()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("keeps the Tool calls lit on a reading of it and on one connector's calls, and lights the tab the address names", async () => {
    serve();
    const first = await open("/activity/plugin/github/refused");
    expect(within(tabs()).getByRole("link", { name: "Tool calls" }).getAttribute("aria-current")).toBe("page");
    first.unmount();
    await open("/activity/usage");
    expect(within(tabs()).getByRole("link", { name: "Usage" }).getAttribute("aria-current")).toBe("page");
    expect(within(tabs()).getByRole("link", { name: "Tool calls" }).getAttribute("aria-current")).toBeNull();
  });

  it.each([["/activity/runs", "Chats and runs"], ["/activity/errors", "Chats and runs"], ["/activity/task/analyst", "Chats and runs"], ["/activity/audit", "Full record"], ["/activity/keys", "Keys"]])(
    "lights %s on the tab %s, and on no other", async (at, lit) => {
      serve();
      await open(at);
      const on = within(tabs()).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page").map((a) => a.textContent);
      expect(on).toEqual([lit]);
    });

  it("says Idle with the last run, the owner's figures for the day, and asks the audit since local midnight", async () => {
    const mine = (span: string) => ({ ts_ms: NOON - 60_000, tool: "mcp__github__list_issues", decision: "allow", rule: "allowed", span_id: span, trace_id: `t-${span}`, known: true });
    serve({ approvals: [{ id: 1 }, { id: 2 }], audit: { lines: [mine("a"), mine("b")], total: 2 }, ledger: LEDGER(0.41),
      runs: { items: [{ trace_id: "t", raw_prompt: "Morning triage\nplease", started_ts: NOON - 600_000, status: "ok" }], total: 1 } });
    await open("/activity");
    expect(status().textContent).toContain("Idle");
    expect(status().textContent).toContain("Last: Morning triage at");
    expect(status().textContent).toMatch(/2 waiting on you/);
    expect(status().textContent).toMatch(/2 calls allowed today/);
    expect(within(status()).getByText(/calls allowed today/).closest("span")!.getAttribute("title")).toContain("background reads are not counted");
    expect(status().textContent).toMatch(/0 refused/);
    expect(status().textContent).toMatch(/\$0\.41 spent/);
    expect(asked("/audit?since=").map(([p]) => p)).toContain(`/audit?since=${MIDNIGHT}&decision=allow&limit=1000`);
  });

  it("counts the calls the Tool calls list shows and not the product's own background reads, so '4 calls allowed' is never printed over 'No calls yet'", async () => {
    const line = (tool: string, span: string, over: Record<string, unknown> = {}) => ({ ts_ms: NOON - 60_000, tool, decision: "allow", rule: "allowed", span_id: span, trace_id: `t-${span}`, known: true, ...over });
    const mine = line("mcp__github__list_issues", "m");
    const system = [line("audit_read", "s1"), line("room_start", "s2"), line("system_state", "s3"), line("cve_lookup", "s4")];
    serve({ audit: { lines: [...system, mine], total: 5 } });
    await open("/activity");
    await waitFor(() => expect(status().textContent).toMatch(/(^|\D)1 call allowed today/));
    expect((await screen.findAllByTestId("call")).length).toBe(1);
    expect(screen.getByTestId("system-held").textContent).toBe("4 background reads hidden");
  });

  it("counts only the day's own calls in a chat with no tool call: nothing allowed, however many background reads the gateway let through", async () => {
    const system = (n: number) => ({ ts_ms: NOON - 60_000, tool: "audit_read", decision: "allow", rule: "allowed", span_id: `s${n}`, trace_id: `t${n}`, known: true });
    serve({ audit: { lines: [system(1), system(2), system(3), system(4)], total: 4 } });
    await open("/activity");
    expect(await screen.findByText("No calls yet.")).toBeTruthy();
    await waitFor(() => expect(status().textContent).toMatch(/(^|\D)0 calls allowed today/));
  });

  it("says at least when the day had more allowed calls than one read carries", async () => {
    const mine = (n: number) => ({ ts_ms: NOON - 60_000, tool: "mcp__github__list_issues", decision: "allow", rule: "allowed", span_id: `p${n}`, trace_id: `t${n}`, known: true });
    serve({ audit: { lines: [mine(1), mine(2)], total: 1500 } });
    await open("/activity");
    expect(status().textContent).toMatch(/2\+ calls allowed today/);
  });

  it("counts a refusal as the Log's own 'Refused, off or blocked' reading does: the gateway's, a tool switched off, and a card the owner denied ('0 refused' after a Deny would be wrong)", async () => {
    const line = (over: Record<string, unknown>) => ({ ts_ms: NOON - 60_000, tool: "mcp__filesystem__list_directory", span_id: "s1", trace_id: "t1", ...over });
    const gateway = line({ decision: "deny", rule: "no-secret-paths", span_id: "s1" });
    const off = line({ decision: "deny", rule: "plugin-tool-off", span_id: "s2" });
    const earlier = line({ decision: "deny", rule: "no-secret-paths", span_id: "s3", ts_ms: MIDNIGHT - 3_600_000 });
    const asked = line({ decision: "need_approval", span_id: "s4" });
    serve({ history: { items: [{ id: 9, span_id: "s4", trace_id: "t1", decided_at: NOON - 30_000, decision: "denied", requested_at: NOON - 40_000 }], total: 1, limit: 100, cursor: null } });
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, options?: { method?: string }) => path.startsWith("/audit?limit=")
      ? Promise.resolve({ lines: path.includes("decision=deny") ? [gateway, off, earlier] : [asked], total: 1 }) : base(path, options));
    await open("/activity");
    await waitFor(() => expect(status().textContent).toMatch(/3 refused/));
  });

  it("says Working with what is running, and Nothing has run yet on a fresh stack", async () => {
    serve({ runs: { items: [{ trace_id: "t", job: "analyst", started_ts: NOON, status: "running" }, { trace_id: "u", raw_prompt: "x", status: "running" }], total: 2 } });
    const first = await open("/activity");
    expect(status().textContent).toContain("Working: Analyst");
    expect(status().textContent).toContain("2 running");
    first.unmount();
    serve();
    await open("/activity");
    expect(status().textContent).toContain("Nothing has run yet");
  });

  it("links Watch to the chat of what is running, and to nothing when no run says which chat it is", async () => {
    serve({ runs: { items: [{ trace_id: "t", raw_prompt: "Plan the week", started_ts: NOON, status: "running", conversation_id: "c 1" }], total: 1 } });
    const first = await open("/activity");
    expect(within(status()).getByRole("link", { name: "Watch" }).getAttribute("href")).toBe("/chat/c%201/watch");
    first.unmount();
    serve({ runs: { items: [{ trace_id: "u", job: "analyst", started_ts: NOON, status: "running" }], total: 1 } });
    await open("/activity");
    expect(status().textContent).toContain("Working: Analyst");
    expect(within(status()).queryByRole("link", { name: "Watch" })).toBeNull();
  });

  it("draws no figure from a read that failed, and no count on a tab whose read failed", async () => {
    serve({ approvals: [{ id: 1 }], audit: { lines: [], total: 9 } }, ["ledger", "grants", "findings"]);
    await open("/activity");
    expect(status().textContent).toMatch(/1 waiting on you/);
    expect(status().textContent).not.toMatch(/spent/);
    expect(within(tabs()).getByRole("link", { name: "Permissions" }).textContent).toBe("Permissions");
  });

  it("counts the permissions in force and the findings that call for a look, in amber for the second", async () => {
    serve({ grants: { grants: [{ id: "g1" }, { id: "g2" }] }, findings: { state: "done", run: run(), findings: FINDINGS, counts: {}, failure: null, heartbeat_ms: 1 } });
    await open("/activity");
    // two rule findings call for a look (a critical and a warning); the note and the model's own do not
    expect(within(tabs()).getByRole("link", { name: /Permissions/ }).textContent).toBe("Permissions2");
    const analyst = within(tabs()).getByRole("link", { name: /Nightly check/ });
    expect(analyst.textContent).toBe("Nightly check2");
    expect(analyst.querySelector("span")!.className).toContain("bg-signal-solid");
  });

  it.each([["/activity/spends", "/activity/usage"], ["/activity/spend", "/activity/usage"], ["/activity/usage", "/activity/usage"],
    ["/activity/tasks", "/activity/runs"], ["/activity/decisions", "/activity"], ["/activity/grants", "/activity/permissions"],
    ["/activity/nonsense", "/activity"]])("sends the old address %s to %s, never to the plain Log by mistake", async (from, to) => {
    serve();
    await open(from);
    expect(screen.getByTestId("where").textContent).toBe(to);
  });

  it("keeps the runs reading where a job that failed with no tool call shows, and one task's runs", async () => {
    serve({ runs: { items: [{ trace_id: "t", job: "analyst", started_ts: NOON, status: "failed", task: "analyst" }], total: 1 } });
    const first = await open("/activity/runs");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Activity");
    expect(screen.getByTestId("stream").textContent).toContain("failed");
    first.unmount();
    await open("/activity/task/analyst");
    expect(screen.getByTestId("where").textContent).toBe("/activity/task/analyst");
    expect(screen.getByTestId("stream").textContent).toContain("Analyst");
  });
});

describe("Permissions", () => {
  const GRANT = { id: "g1", what: "Proxmox reads (get_vm_status)", scope: "run", granted_at: NOON - 1000, until: NOON + 3_600_000, given_by: "Plan · Backup", last_used: null };
  const ONCE = { id: 9, decision: "approved", scope: "once", sentence: "Send a mail to Dana", tool: "mcp__mail__send", plugin: "mail", decided_at: NOON - 5000 };

  it("lists what is allowed for a task and offers Revoke on it, and lists nothing that was allowed once (it is spent, and there is nothing to take back)", async () => {
    serve({ grants: { grants: [GRANT] }, history: { items: [ONCE, { ...ONCE, id: 10, decision: "denied" }, { ...ONCE, id: 11, scope: "run" }], total: 3, limit: 50, cursor: null } });
    await open("/activity/permissions");
    expect(screen.getByText("Everything you've allowed, in one place. Revoke any of it.")).toBeTruthy();
    const grant = await screen.findByTestId("grant");
    expect(grant.textContent).toContain("For this task");
    expect(grant.textContent).toContain("Proxmox reads (get_vm_status)");
    expect(grant.textContent).toContain("Plan · Backup");
    expect(grant.textContent).toMatch(/until \d/);
    expect(within(grant).getByRole("button", { name: /Revoke/ })).toBeTruthy();
    expect(screen.queryAllByTestId("once")).toHaveLength(0);
    expect(screen.queryByText("Used")).toBeNull();
    expect(screen.queryByText(/Send a mail to Dana/)).toBeNull();
  });

  describe("a model address the owner allowed", () => {
    const CUSTOM = { slug: "custom", name: "Custom OpenAI-compatible endpoint", group: "custom", base_url: "https://box.example:3001/v1", endpoint_source: "approved", has_key: true, state: "ready" };
    const SHIPPED = { slug: "anthropic", name: "Anthropic", group: "cloud", base_url: "https://api.anthropic.com", endpoint_source: "shipped", has_key: true, state: "ready" };
    const UNSET = { slug: "freellmapi", name: "FreeLLMAPI (free models, one endpoint)", group: "custom", base_url: null, endpoint_source: null, has_key: false, state: "needs-endpoint" };

    it("is listed with the host its questions go to, and a shipped or unset address is not", async () => {
      serve({ providers: { providers: [CUSTOM, SHIPPED, UNSET] } });
      await open("/activity/permissions");
      const row = await screen.findByTestId("endpoint-grant");
      expect(row.textContent).toContain("Model address");
      expect(row.textContent).toContain("Custom OpenAI-compatible endpoint may send your questions to box.example:3001");
      expect(row.textContent).toContain("until you revoke it");
      expect(screen.getAllByTestId("endpoint-grant")).toHaveLength(1);
      expect(screen.queryByText(/Nothing is allowed right now/)).toBeNull();
    });

    it("is revoked through Forget, after saying that it drops the key too, and the list is read again", async () => {
      serve({ providers: { providers: [CUSTOM] } });
      await open("/activity/permissions");
      const row = await screen.findByTestId("endpoint-grant");
      fireEvent.click(within(row).getByRole("button", { name: /^Revoke/ }));
      expect(asked("/providers/custom").filter(([, o]) => (o as { method?: string } | undefined)?.method === "DELETE"), "one tap only asks").toHaveLength(0);
      expect(within(row).getByText("Drops its key and its approved address.")).toBeTruthy();
      fireEvent.click(within(row).getByRole("button", { name: /^Revoke/ }));
      await waitFor(() => expect(asked("/providers/custom").filter(([, o]) => (o as { method?: string } | undefined)?.method === "DELETE")).toHaveLength(1));
      await waitFor(() => expect(asked("/providers").filter(([p]) => p === "/providers").length).toBeGreaterThan(1));
    });

    it("keeps the address when the owner changes their mind", async () => {
      serve({ providers: { providers: [CUSTOM] } });
      await open("/activity/permissions");
      const row = await screen.findByTestId("endpoint-grant");
      fireEvent.click(within(row).getByRole("button", { name: /^Revoke/ }));
      fireEvent.click(within(row).getByRole("button", { name: /^Keep/ }));
      expect(within(row).getByText("until you revoke it")).toBeTruthy();
      expect(asked("/providers/custom").filter(([, o]) => (o as { method?: string } | undefined)?.method === "DELETE")).toHaveLength(0);
    });

    it("says why a revoke did not happen, and names a read of the addresses that failed", async () => {
      serve({ providers: { providers: [CUSTOM] } });
      await open("/activity/permissions");
      const row = await screen.findByTestId("endpoint-grant");
      mocks.api.mockImplementation((path: string, options?: { method?: string }) => options?.method === "DELETE"
        ? Promise.reject(new Error("the vault is not answering")) : Promise.resolve(path === "/providers" ? { providers: [CUSTOM] } : {}));
      fireEvent.click(within(row).getByRole("button", { name: /^Revoke/ }));
      fireEvent.click(within(row).getByRole("button", { name: /^Revoke/ }));
      expect(await screen.findByText("That was not revoked: the vault is not answering")).toBeTruthy();
      expect(screen.getAllByTestId("endpoint-grant")).toHaveLength(1);
    });

    it("names a read of the addresses that failed, and does not say nothing is allowed beside it", async () => {
      serve({}, ["providers"]);
      await open("/activity/permissions");
      expect(await screen.findByText("Could not read your model addresses: providers is down")).toBeTruthy();
      expect(screen.queryByText(/Nothing is allowed right now/)).toBeNull();
    });

    it("does not say nothing is allowed while the addresses are still being read, and says it once both reads answered", async () => {
      serve();
      const answer = mocks.api.getMockImplementation()!;
      let release: (v: unknown) => void = () => {};
      mocks.api.mockImplementation((path: string, options?: { method?: string }) => path === "/providers" ? new Promise((resolve) => { release = resolve; }) : answer(path, options));
      await open("/activity/permissions");
      await act(async () => {});
      expect(asked("/providers")).toHaveLength(1);
      expect(screen.queryByText(/Nothing is allowed right now/)).toBeNull();
      await act(async () => { release({ providers: [] }); });
      expect(await screen.findByText(/Nothing is allowed right now/)).toBeTruthy();
    });
  });

  it("says what a private mark allowed in a chat covers: that chat, until Start clean, at most 7 days, and not a task or once", async () => {
    const MARK = { id: "g2", what: "private data · a name from your notes (People › Sam Lee)", scope: "chat", granted_at: NOON - 1000, until: NOON + 7 * 86_400_000, given_by: "You", last_used: null };
    const TAP = { id: 12, decision: "approved", scope: "mark", sentence: "Search for sam lee", tool: "search", plugin: null, decided_at: NOON - 5000 };
    serve({ grants: { grants: [MARK] }, history: { items: [TAP], total: 1, limit: 50, cursor: null } });
    await open("/activity/permissions");
    const grant = await screen.findByTestId("grant");
    expect(grant.textContent).toContain("This chat");
    expect(grant.textContent).toContain("until Start clean, at most 7 days");
    expect(grant.textContent).not.toMatch(/For this task|until \d/);
    expect(screen.queryAllByTestId("once"), "the tap that gave a mark grant is not a call allowed once").toHaveLength(0);
  });

  it("revokes a grant through the gateway's route and reads the list again", async () => {
    serve({ grants: { grants: [GRANT] } });
    await open("/activity/permissions");
    fireEvent.click(await within(await screen.findByTestId("grant")).findByRole("button", { name: /Revoke/ }));
    await waitFor(() => expect(asked("/approvals/grants/g1/revoke")).toHaveLength(1));
    expect(asked("/approvals/grants/g1/revoke")[0]![1]).toMatchObject({ method: "POST" });
    await waitFor(() => expect(asked("/approvals/grants").filter(([p]) => p === "/approvals/grants").length).toBeGreaterThan(1));
  });

  it("says why a revoke did not happen, and leaves the grant listed", async () => {
    serve({ grants: { grants: [GRANT] } });
    await open("/activity/permissions");
    mocks.api.mockImplementation((path: string, options?: { method?: string }) => options?.method === "POST"
      ? Promise.reject(new Error("the gateway is not answering")) : Promise.resolve(path === "/approvals/grants" ? { grants: [GRANT] } : defaults()[path.startsWith("/approvals?state=history") ? "history" : "approvals"] ?? {}));
    fireEvent.click(await within(await screen.findByTestId("grant")).findByRole("button", { name: /Revoke/ }));
    expect(await screen.findByText("That was not revoked: the gateway is not answering")).toBeTruthy();
    expect(screen.getAllByTestId("grant")).toHaveLength(1);
  });

  it("says nothing is allowed on a fresh stack, names a read that failed, and links the switches and the levers", async () => {
    serve();
    const first = await open("/activity/permissions");
    expect(await screen.findByText(/Nothing is allowed right now/)).toBeTruthy();
    expect(screen.getByRole("link", { name: /Per-tool switches/ }).getAttribute("href")).toBe("/plugins");
    expect(screen.getByRole("link", { name: /When to ask me/ }).getAttribute("href")).toBe("/settings/privacy#levers");
    first.unmount();
    serve({}, ["grants"]);
    await open("/activity/permissions");
    expect(await screen.findByText("Could not read your standing permissions: grants is down")).toBeTruthy();
    expect(screen.queryByText(/Nothing is allowed right now/)).toBeNull();
  });
});

describe("Usage", () => {
  const WEEK = LEDGER(2.36, { by_model: [{ model: "claude-sonnet-5-5", calls: 4, tokens_in: 1, tokens_out: 1, cost: 1.42 }, { model: "llama3.2:3b", calls: 9, tokens_in: 1, tokens_out: 1, cost: 0, price: "unpriced" }],
    by_task: [{ name: "morning_brief", tokens: 10, cost_usd: 0.077, price: "priced" }, { name: "receipts", tokens: 10, cost_usd: 0, price: "local" }, { name: "sweep", tokens: 4, cost_usd: 0.003, price: "priced" }] });
  const DAYS = { days: Array.from({ length: 14 }, (_, i) => ({ start_ms: MIDNIGHT - (13 - i) * 86_400_000, end_ms: MIDNIGHT - (12 - i) * 86_400_000, cost: i === 13 ? 0.41 : i * 0.01 })) };

  function ledgerBy(path: string) { return path.includes("days=7") ? WEEK : LEDGER(0.41); }

  it("draws today against the cap, the week, the cache and the median task, with the product's one cost rule", async () => {
    serve({ days: DAYS });
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.startsWith("/ledger/days") ? DAYS : path.startsWith("/ledger") ? ledgerBy(path) : path.startsWith("/settings") ? world.settings : defaults()[path.startsWith("/approvals") ? "approvals" : "audit"] ?? {}));
    await open("/activity/usage");
    expect(await screen.findByText("today · cap $2.00")).toBeTruthy();
    expect(screen.getAllByText("$0.41")).toHaveLength(2);           // the status line's and the tile's
    expect(screen.getByText("$2.36")).toBeTruthy();
    expect(screen.getByText("last 7 days")).toBeTruthy();
    expect(screen.getByText("63%")).toBeTruthy();
    expect(screen.getByText("$0.04")).toBeTruthy();                  // the median of the two priced tasks, $0.077 and $0.003
    expect(screen.getByText("median per task")).toBeTruthy();
    expect(screen.getByText("not priced")).toBeTruthy();             // a model on an endpoint declared free recorded $0, which is no price
    expect(screen.queryByText("$0.00")).toBeNull();
    expect(screen.getByText("local")).toBeTruthy();
    expect(screen.getByText(/^Priced per call from the price book\. A model on this machine says local\./)).toBeTruthy();
  });

  it("asks the fortnight by the owner's own midnights, fifteen marks naming fourteen days, the last of them today", async () => {
    serve({ days: DAYS });
    await open("/activity/usage");
    await waitFor(() => expect(asked("/ledger/days")).toHaveLength(1));
    const marks = new URL(`http://x${asked("/ledger/days")[0]![0]}`).searchParams.get("bounds")!.split(",").map(Number);
    expect(marks).toHaveLength(15);
    expect(marks[13]).toBe(MIDNIGHT);
    expect(marks[14]).toBe(new Date(2026, 10, 6).getTime());
    expect(await screen.findByRole("img", { name: /^Daily spend, oldest first/ })).toBeTruthy();
  });

  it("writes the cap when the owner stops typing or leaves the field, with no Save button, and 0 is a cap", async () => {
    serve({ days: DAYS });
    await open("/activity/usage");
    const input = (await screen.findByLabelText("Daily cap in dollars")) as HTMLInputElement;
    expect(input.value).toBe("2");
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    const puts = () => asked("/settings").filter(([, o]) => (o as { method?: string } | undefined)?.method === "PUT");
    fireEvent.change(input, { target: { value: "" } });
    fireEvent.blur(input);
    fireEvent.change(input, { target: { value: "-1" } });
    fireEvent.blur(input);
    expect(puts()).toHaveLength(0);                       // CONTROL: half typed, empty and negative figures are never a cap
    fireEvent.change(input, { target: { value: "0" } });
    expect(puts()).toHaveLength(0);                       // not yet: the owner may still be typing
    fireEvent.blur(input);
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(asked("/settings").find(([, o]) => (o as { method?: string } | undefined)?.method === "PUT")![1]).toMatchObject({ body: { values: { "caps.metered_budget_usd_per_day": 0 } } });
    // and the settings are read again once the write is answered, so the cap shown is the one stored
    await waitFor(() => expect(asked("/settings").filter(([, o]) => !(o as { method?: string } | undefined)?.method).length).toBeGreaterThan(1));
  });

  it("says the cap can only lower the vault's own, so a raise here is not read as a higher limit", async () => {
    serve({ days: DAYS });
    await open("/activity/usage");
    const card = (await screen.findByLabelText("Daily cap in dollars")).closest("section")!;
    expect(card.textContent).toContain("It can lower the vault's own daily cap, never raise it.");
  });

  it("writes a figure once: leaving the field while its write is on its way (the password sheet takes the focus) sends nothing more", async () => {
    serve({ days: DAYS });
    await open("/activity/usage");
    const input = (await screen.findByLabelText("Daily cap in dollars")) as HTMLInputElement;
    const puts = () => asked("/settings").filter(([, o]) => (o as { method?: string } | undefined)?.method === "PUT");
    fireEvent.change(input, { target: { value: "7" } });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.blur(input);
    await waitFor(() => expect(puts()).toHaveLength(1));
    await new Promise((done) => setTimeout(done, 900));
    expect(puts()).toHaveLength(1);
  });

  it("says what failed and draws nothing from it, and warns when the price book is old", async () => {
    serve({ ledger: LEDGER(0.41, { pricebook_stale: true, pricebook_age_days: 41 }), days: DAYS }, ["days"]);
    await open("/activity/usage");
    expect(await screen.findByText("Could not read the last 14 days: days is down")).toBeTruthy();
    expect(screen.queryByRole("img", { name: /^Daily spend/ })).toBeNull();
    expect(screen.getByText(/The price book is 41 days old/)).toBeTruthy();
  });
});

describe("Analyst", () => {
  const READ = { state: "done", run: run(), findings: FINDINGS, counts: {}, failure: null, heartbeat_ms: 1 };

  it("lists the findings as ONE flat list, critical first, the model's own last, with no severity heading, each as its sentence with what it suggests", async () => {
    serve({ findings: READ });
    await open("/activity/analyst");
    await screen.findAllByTestId("finding");
    expect(screen.queryAllByRole("region")).toEqual([]);
    expect(screen.queryAllByRole("heading", { level: 2 })).toEqual([]);
    expect(within(screen.getByRole("list", { name: "findings" })).getAllByTestId("finding")).toHaveLength(4);
    expect(screen.getAllByRole("img").map((d) => d.getAttribute("aria-label"))).toEqual(["Critical", "Warning", "Note", "From the model"]);
    const rows = screen.getAllByTestId("finding");
    expect(rows.map((r) => r.getAttribute("data-tier"))).toEqual(["critical", "warning", "note", "warning"]);
    expect(rows[0]!.textContent).toContain("A decision came from svc:ghost.");
    expect(rows[0]!.textContent).toContain("Find what presented that identity.");
    expect(rows[0]!.textContent).toContain("pushed to your phone");
    expect(rows[2]!.textContent).not.toContain("None.");           // a note that suggests nothing says nothing
  });

  it("gives a finding the owner's tap on a page that exists, chosen by the rule that filed it, and a note or the model's own finding none", async () => {
    serve({ findings: READ });
    await open("/activity/analyst");
    const rows = await screen.findAllByTestId("finding");
    const link = (i: number) => within(rows[i]!).queryByRole("link");
    expect(link(0)?.textContent).toBe("See the calls");
    expect(link(0)?.getAttribute("href")).toBe("/activity/audit");
    expect(link(1)?.textContent).toBe("Open Connectors");
    expect(link(1)?.getAttribute("href")).toBe("/plugins");
    expect(link(2)).toBeNull();                         // all-clear is a summary
    expect(link(3)).toBeNull();                         // the model's own words never pick a destination
    expect(within(rows[0]!).queryByRole("button")).toBeNull();
  });

  it("acts on nothing: the one control is Run now, which asks the scheduler and reads again", async () => {
    serve({ findings: READ });
    await open("/activity/analyst");
    await screen.findAllByTestId("finding");
    expect(screen.queryAllByRole("button").map((b) => b.textContent).filter((t) => /apply|keep|dismiss|cap|block/i.test(t ?? ""))).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: /Run now/ }));
    await waitFor(() => expect(asked("/analyst/run")).toHaveLength(1));
    expect(asked("/analyst/run")[0]![1]).toMatchObject({ method: "POST" });
    await waitFor(() => expect(asked("/analyst/findings").length).toBeGreaterThan(2));   // read again once the scheduler has answered
  });

  it("says the analyst has not run, that a run failed and what it last said, and that a read failed", async () => {
    serve();
    const a = await open("/activity/analyst");
    expect(await screen.findByText(/The analyst has not run yet/)).toBeTruthy();
    a.unmount();
    serve({ findings: { ...READ, state: "failed", failure: "the model was not reachable" } });
    const b = await open("/activity/analyst");
    expect(await screen.findByText(/The last run failed: the model was not reachable/)).toBeTruthy();
    expect(screen.getAllByTestId("finding").length).toBe(4);
    b.unmount();
    serve({}, ["findings"]);
    await open("/activity/analyst");
    expect(await screen.findByText("Could not read the analyst's findings: findings is down")).toBeTruthy();
  });
});

describe("Audit", () => {
  const T = NOON - 60_000;
  const LINES = [
    { ts_ms: T + 3, trace_id: "t1", tool: "mcp__github__create_issue", decision: "need_approval", rule: "plugin-ask", span_id: "a", known: true },
    { ts_ms: T + 2, trace_id: "t2", tool: "mcp__github__list_issues", decision: "allow", rule: "allowed", span_id: "b", known: true },
    { ts_ms: T + 1, trace_id: "t3", tool: "audit_read", decision: "allow", rule: "allowed", span_id: "c", ns: "memory", known: true },
    { ts_ms: T, trace_id: "t4", tool: "mcp__github__merge", decision: "deny", rule: "plugin-tool-off", span_id: "d", known: true },
  ];
  const RUNS = { items: [{ trace_id: "t1", raw_prompt: "Morning triage", conversation_id: "s1" }, { trace_id: "t2", job: "brief" }], total: 2 };

  it("tells each call as who did it, what it was and what decided it, system reads included", async () => {
    serve({ audit: { lines: LINES, total: 4 }, runs: RUNS });
    await open("/activity/audit");
    const rows = await screen.findAllByTestId("audit-row");
    expect(rows).toHaveLength(4);
    expect(rows[0]!.textContent).toContain("The chat agent called create_issue");
    expect(rows[0]!.textContent).toContain("It asked you: its switch is set to Ask");
    expect(rows[1]!.textContent).toContain("The task brief called list_issues");
    expect(rows[2]!.textContent).toContain("The product called audit_read");
    expect(rows[3]!.textContent).toMatch(/was not offered|called merge/);
    expect(rows[3]!.textContent).toContain("The tool is Off");
    expect(rows[3]!.textContent).not.toMatch(/by posture|posture off/);
  });

  it("narrows by who and by verdict, and the connector goes to the server", async () => {
    serve({ audit: { lines: LINES, total: 4 }, runs: RUNS });
    await open("/activity/audit");
    await screen.findAllByTestId("audit-row");
    fireEvent.change(screen.getByLabelText("Who"), { target: { value: "task" } });
    expect(screen.getAllByTestId("audit-row")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Who"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Verdict"), { target: { value: "Asked" } });
    expect(screen.getAllByTestId("audit-row")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Verdict"), { target: { value: "Approved" } });
    expect(await screen.findByText("Nothing matches.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Verdict"), { target: { value: "all" } });
    fireEvent.change(screen.getByLabelText("Connector"), { target: { value: "github" } });
    await waitFor(() => expect(asked("/audit?limit=500&plugin=github")).toHaveLength(1));
  });

  it("links Export CSV to the server's file, under the connector and the refusals it can filter by", async () => {
    serve({ audit: { lines: LINES, total: 4 }, runs: RUNS });
    await open("/activity/audit");
    await screen.findAllByTestId("audit-row");
    const exp = () => screen.getByRole("link", { name: "Export CSV" });
    expect(exp().getAttribute("href")).toBe("/api/v1/audit/export.csv");
    expect(exp().hasAttribute("download")).toBe(true);
    fireEvent.change(screen.getByLabelText("Connector"), { target: { value: "github" } });
    fireEvent.change(screen.getByLabelText("Verdict"), { target: { value: "Refused" } });
    expect(exp().getAttribute("href")).toBe("/api/v1/audit/export.csv?plugin=github&decision=deny");
  });

  it("shows the chain's own verdict: verified, never checked, or broken in red with where", async () => {
    serve({ audit: { lines: [], total: 0 } });
    const a = await open("/activity/audit");
    const chain = await screen.findByTestId("chain");
    expect(chain.textContent).toContain("Record checked, nothing altered");
    expect(chain.textContent).toMatch(/Last checked .*\d+[smhd].* ago\. It runs once a day\./);
    a.unmount();
    serve({ health: { verify_chain: null }, audit: { lines: [], total: 0 } });
    const b = await open("/activity/audit");
    expect((await screen.findByTestId("chain")).textContent).toContain("Record not checked yet");
    b.unmount();
    serve({ health: { verify_chain: { checked_ms: T, breaks: ["audit-chain:line:7", "vault-chain:line:2"], alert: "sent" } }, audit: { lines: [], total: 0 } });
    await open("/activity/audit");
    const broken = await screen.findByTestId("chain");
    expect(broken.textContent).toContain("Record altered: 2 places no longer match");
    expect(broken.textContent).toContain("audit-chain:line:7");
    expect(broken.querySelector("b")!.className).toContain("text-stop");
  });

  it("says nothing was recorded on an empty log, and that a read failed", async () => {
    serve({ audit: { lines: [], total: 0 } });
    const a = await open("/activity/audit");
    expect(await screen.findByText("Nothing has been recorded yet.")).toBeTruthy();
    a.unmount();
    serve({}, ["health"]);
    await open("/activity/audit");
    expect(await screen.findByText("Could not read the audit chain: health is down")).toBeTruthy();
  });
});

describe("the Full record and the Keys are tabs of Activity, and the agents are not", () => {
  it("draws the Full record under Activity's own head and tabs, with the status line above it", async () => {
    serve();
    await open("/activity/audit");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Activity");
    expect(within(tabs()).getByRole("link", { name: "Full record" }).getAttribute("aria-current")).toBe("page");
    expect(status()).toBeTruthy();
  });

  it("sends the old Agents address under Activity to How it works", async () => {
    serve();
    render(<MemoryRouter initialEntries={["/activity/agents"]}>
      <Routes><Route path="/activity/*" element={<Activity />} /><Route path="*" element={<Where />} /></Routes>
    </MemoryRouter>);
    await act(async () => {});
    expect(screen.getByTestId("where").textContent).toBe("/security");
  });
});

describe("calls", () => {
  const T = Date.UTC(2026, 10, 5, 9, 0, 0);
  const gmail = (tool: string) => `mcp__google-workspace__${tool}`;
  const line = (over: Record<string, unknown>) => ({ ts_ms: T, trace_id: "t1", known: true, rule: "allowed", ...over });

  const LINES = [
    line({ ts_ms: T + 9, tool: gmail("draft_gmail_message"), span_id: "a", decision: "need_approval", rule: "plugin-ask", input_digest: "draft to dana", host: "gmail.googleapis.com" }),
    line({ ts_ms: T + 8, tool: gmail("send_gmail_message"), span_id: "b", decision: "need_approval", rule: "plugin-ask", host: "gmail.googleapis.com" }),
    line({ ts_ms: T + 7, tool: gmail("send_gmail_message"), span_id: "b", decision: "allow", rule: "approved-by-owner", approval_id: "5", scope: "once", host: "gmail.googleapis.com" }),
    line({ ts_ms: T + 6, tool: gmail("send_gmail_message"), span_id: "b", decision: "executed", rule: "broker-dispatch" }),
    line({ ts_ms: T + 5, tool: "mcp__proxmox__start_vm", span_id: "c", decision: "need_approval", rule: "plugin-ask", host: "node1.home.arpa" }),
    line({ ts_ms: T + 4, tool: "mcp__discord__send_message", span_id: "d", decision: "deny", rule: "plugin-tool-off", plain: "That connector tool is switched off." }),
    line({ ts_ms: T + 3, tool: "mcp__github__merge_pull_request", span_id: "e", decision: "deny", rule: "plugin-argument-missing", plain: "It left something out." }),
    line({ ts_ms: T + 2, tool: "mcp__proxmox__list_tasks", span_id: "f", decision: "allow", host: "node1.home.arpa" }),
    line({ ts_ms: T + 1, tool: "read_note", span_id: "g", decision: "allow" }),
  ];
  const CARDS = [
    { id: 1, span_id: "a", trace_id: "t1", decided_at: null, decision: null, tool: gmail("draft_gmail_message") },
    { id: 2, span_id: "b", trace_id: "t1", decided_at: T + 7, decision: "approved", scope: "once", tool: gmail("send_gmail_message") },
    { id: 3, span_id: "c", trace_id: "t1", decided_at: T + 6, decision: "denied", tool: "mcp__proxmox__start_vm" },
  ];

  type Serving = { plugins?: unknown[]; truncated?: boolean; historyTotal?: number; down?: "cards" | "runs" };

  function serve(lines: unknown[] = LINES, { plugins = [], truncated = false, historyTotal = 2, down }: Serving = {}) {
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/approvals?state=history")) {
        return down === "cards" ? Promise.reject(new Error("the approvals store is not readable"))
          : Promise.resolve({ items: CARDS.filter((c) => c.decided_at), total: historyTotal, limit: 100, cursor: null });
      }
      if (path.startsWith("/approvals")) return Promise.resolve(CARDS.filter((c) => !c.decided_at));
      if (path.startsWith("/runs")) {
        return down === "runs" ? Promise.reject(new Error("the runs are not readable"))
          : Promise.resolve({ items: [{ trace_id: "t1", raw_prompt: "Morning triage", conversation_id: "s1" }], total: 1 });
      }
      if (path.startsWith("/plugin-changes")) return Promise.resolve({ items: [], next: null });
      if (path.startsWith("/plugins")) return Promise.resolve(plugins);
      if (path.startsWith("/audit")) {
        const decision = new URLSearchParams(path.split("?")[1]).get("decision");
        const got = lines.filter((l) => !decision || (l as { decision: string }).decision === decision);
        return Promise.resolve({ lines: got, total: got.length, truncated });
      }
      if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });   // the console's own refusals: none
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  }

  const Where = () => <output data-testid="where">{useLocation().pathname}</output>;
  function open(at: string) {
    return render(
      <MemoryRouter initialEntries={[at]}>
        <Routes><Route path="/activity/*" element={<><Activity /><Where /></>} /></Routes>
      </MemoryRouter>);
  }
  const rows = async () => within(await screen.findByRole("list", { name: "calls" })).getAllByTestId("call");
  const tools = async () => (await rows()).map((r) => r.querySelector("p span")!.textContent);
  const tag = (row: HTMLElement) => row.querySelector(".badge")!;

  beforeEach(() => { mocks.api.mockReset(); });

  describe("/activity", () => {
    it("is one row per call: a held call and its paid-for allow are one, and the outcome rows are not calls", async () => {
      serve();
      open("/activity");
      expect(await tools()).toEqual(["draft_gmail_message", "send_gmail_message", "start_vm", "send_message", "merge_pull_request", "list_tasks", "read_note"]);
      expect(mocks.api).toHaveBeenCalledWith("/audit?limit=200");
    });

    it("does not list the sentinel's note that a parked card was closed as a refusal, whichever way the owner decided it", async () => {
      serve([
        line({ ts_ms: T + 3, tool: "mcp__filesystem__write_file", span_id: "p", decision: "deny", rule: "park-closed", plain: "A call a task asked you about overnight was closed." }),
        line({ ts_ms: T + 2, tool: "mcp__discord__send_message", span_id: "d", decision: "deny", rule: "plugin-tool-off", plain: "That connector tool is switched off." }),
      ]);
      open("/activity/refused");
      expect(await tools()).toEqual(["send_message"]);
    });

    it("wears amber only on the card that waits, red on the refusals and the denial, and no hue on what ran", async () => {
      serve();
      open("/activity");
      const [draft, send, start, off, refused, list, note] = await rows();
      expect(tag(draft!).className).toContain("badge-signal");
      expect(tag(draft!).textContent).toBe("Asked");
      expect(tag(send!).className).toBe("badge badge-solid");
      expect(tag(send!).textContent).toBe("Approved");
      expect(tag(start!).className).toContain("badge-stop");
      expect(tag(start!).textContent).toBe("Denied");
      expect(tag(off!).textContent).toBe("Off");
      expect(tag(off!).className).toContain("badge-stop");
      expect(tag(refused!).textContent).toBe("Refused");
      for (const row of [list!, note!]) {
        expect(tag(row).textContent).toBe("Allowed");
        expect(tag(row).className).toBe("badge badge-solid");
      }
    });

    it("names the connector and the turn, the card's action, and the rule's sentence", async () => {
      serve(LINES, { plugins: [{ name: "google-workspace", title: "Google Workspace", state: "installed" }] });
      open("/activity");
      const [draft, , , off] = await rows();
      // The plugin is named once, on the call's own line; the line under it is what the call was about.
      expect(draft!.textContent).toContain("Morning triage · draft to dana");
      expect(draft!.textContent!.split("Google Workspace")).toHaveLength(2);
      expect(off!.textContent).toContain("That connector tool is switched off.");
    });

    it("says a call that never ran only would have gone to its host, and one that ran that it stayed or left", async () => {
      serve();
      open("/activity");
      const [draft, send, start, , , list] = await rows();
      const chip = (row: HTMLElement) => row.querySelector('[data-testid="host-chip"]')!;
      expect(chip(draft!).getAttribute("title")).toBe("did not run; it would have gone to a host off this machine's network");
      expect(chip(start!).getAttribute("title")).toBe("did not run; it would have gone to a host on this machine's network");
      expect(chip(send!).getAttribute("title")).toBe("left this machine");
      expect(chip(list!).getAttribute("title")).toBe("stayed on this machine's network");
      for (const row of [draft!, start!]) expect(chip(row).getAttribute("data-ran")).toBe("false");
      for (const row of [send!, list!]) expect(chip(row).getAttribute("data-ran")).toBe("true");
    });

    it("claims neither that it ran nor that it did not on a held call whose card was not read", async () => {
      serve([line({ ts_ms: T, tool: gmail("send_gmail_message"), span_id: "z", decision: "need_approval", host: "gmail.googleapis.com" })]);
      open("/activity/asked");
      const [row] = await rows();
      const chip = row!.querySelector('[data-testid="host-chip"]')!;
      expect(chip.getAttribute("data-ran")).toBe("unknown");
      expect(chip.getAttribute("title")).toBe("whether it ran is not in what was read; its host is off this machine's network");
      expect(chip.getAttribute("title")).not.toMatch(/did not run|left this machine|stayed/);
      expect(tag(row!).textContent).toBe("Asked");
    });

    it("says the same of every decided call on a reading whose cards could not be read, and still says a waiting card did not run", async () => {
      serve(LINES, { down: "cards" });
      open("/activity/asked");
      const [draft, send, start] = await rows();
      const ran = (row: HTMLElement) => row.querySelector('[data-testid="host-chip"]')!.getAttribute("data-ran");
      expect([draft, send, start].map((row) => ran(row!))).toEqual(["false", "unknown", "unknown"]);
    });

    it("draws the host chip only where the line names a host, green on this network and purple where it left", async () => {
      serve();
      open("/activity");
      const [draft, , start, off, , list, note] = await rows();
      const chip = (row: HTMLElement) => row.querySelector('[data-testid="host-chip"]');
      expect(chip(draft!)!.getAttribute("data-where")).toBe("sent");
      expect(chip(draft!)!.firstElementChild!.className).toContain("text-sent");
      expect(chip(start!)!.getAttribute("data-where")).toBe("here");
      expect(chip(start!)!.firstElementChild!.className).toContain("text-here");
      expect(chip(list!)!.textContent).toContain("node1.home.arpa");
      expect(chip(off!)).toBeNull();
      expect(chip(note!)).toBeNull();
    });

    it("opens a call's sheet on a tap, and the sheet is the way on to the turn's trace, or the thread itself for a card still waiting", async () => {
      serve();
      open("/activity");
      const [draft, send] = await rows();
      // a row is no longer a link: it opens what the call was, and the turn is one tap further
      expect(within(draft!).queryByRole("link")).toBeNull();
      fireEvent.click(within(draft!).getByRole("button"));
      const sheet = await screen.findByRole("dialog");
      expect(within(sheet).getByRole("link", { name: "Open turn trace" }).getAttribute("href")).toBe("/chat/s1");
      expect(within(sheet).getByRole("link", { name: "Connector switches" }).getAttribute("href")).toBe("/plugins/google-workspace");
      fireEvent.keyDown(sheet, { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      fireEvent.click(within(send!).getByRole("button"));
      expect(within(await screen.findByRole("dialog")).getByRole("link", { name: "Open turn trace" }).getAttribute("href")).toBe("/chat/s1/trace");
    });

    it("says in the sheet what decided the call, whole, and where it went", async () => {
      serve([line({ ts_ms: T, tool: gmail("send_gmail_message"), span_id: "b", decision: "allow", rule: "approved-by-owner", approval_id: "5", scope: "once",
        host: "gmail.googleapis.com", plain: "You already approved this exact action.", prev: "a".repeat(64) })]);
      open("/activity");
      fireEvent.click(within((await rows())[0]!).getByRole("button"));
      const sheet = await screen.findByRole("dialog");
      expect(sheet.textContent).toContain("You already approved this exact action.");
      expect(sheet.textContent).toContain("You allowed it once");
      expect(sheet.textContent).toContain("gmail.googleapis.com");
      expect(sheet.textContent).toContain("off this machine's network");
      expect(sheet.textContent).toContain("previous entry aaaaaaaa…aaaa");
      expect(within(sheet).getByText("Approved")).toBeTruthy();
    });

    it("tells a card that closed unanswered by its own word, never as the owner's denial", async () => {
      const lines = [line({ ts_ms: T + 3, tool: gmail("send_gmail_message"), span_id: "x", decision: "need_approval", rule: "plugin-ask" }),
        line({ ts_ms: T + 2, tool: gmail("draft_gmail_message"), span_id: "y", decision: "need_approval", rule: "plugin-ask" }),
        line({ ts_ms: T + 1, tool: gmail("delete_event"), span_id: "z", decision: "need_approval", rule: "plugin-ask" })];
      mocks.api.mockImplementation((path: string) => {
        if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [
          { id: 1, span_id: "x", trace_id: "t1", decided_at: T + 5, decision: "expired", decided_via: "expired", tool: gmail("send_gmail_message") },
          { id: 2, span_id: "y", trace_id: "t1", decided_at: T + 5, decision: "denied", decided_via: "stopped", tool: gmail("draft_gmail_message") },
          { id: 3, span_id: "z", trace_id: "t1", decided_at: T + 5, decision: "denied", tool: gmail("delete_event") }], total: 3, limit: 100, cursor: null });
        if (path.startsWith("/approvals")) return Promise.resolve([]);
        if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
        if (path.startsWith("/plugins")) return Promise.resolve([]);
        if (path.startsWith("/audit")) return Promise.resolve({ lines, total: 3 });
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });
      open("/activity");
      const [expired, stopped, denied] = await rows();
      expect(tag(expired!).textContent).toBe("Expired");
      expect(tag(stopped!).textContent).toBe("Stopped");
      expect(tag(denied!).textContent).toBe("Denied");
      expect(expired!.textContent).not.toContain("You said no");
      expect(denied!.textContent).toContain("You said no");
    });

    it("names the rule under each row in a few words", async () => {
      serve();
      open("/activity");
      const [draft, send, start, off, , list] = await rows();
      expect(draft!.textContent).toContain("Asked first · draft gmail message");
      expect(send!.textContent).toContain("You allowed it once");
      expect(start!.textContent).toContain("You said no");
      expect(off!.textContent).toContain("Switched off · send message");
      expect(list!.textContent).toContain("Allowed · listed tasks");
      for (const row of [draft, send, start, off, list]) expect(row!.textContent).not.toMatch(/posture|you · /);
    });

    it("keeps the product's own reads off the owner's Log, says how many it holds back, and shows them on Show background reads", async () => {
      serve([line({ ts_ms: T + 3, tool: "mcp__proxmox__list_tasks", span_id: "m", decision: "allow" }),
        line({ ts_ms: T + 2, tool: "audit_read", ns: "memory", span_id: "n", decision: "allow" }),
        line({ ts_ms: T + 1, tool: "room_start", ns: "memory", span_id: "o", decision: "allow" })]);
      open("/activity");
      expect(await tools()).toEqual(["list_tasks"]);
      expect(screen.getByTestId("system-held").textContent).toBe("2 background reads hidden");
      fireEvent.click(screen.getByRole("checkbox", { name: "Show background reads" }));
      expect(await tools()).toEqual(["list_tasks", "audit_read", "room_start"]);
      expect(screen.queryByTestId("system-held")).toBeNull();
    });
  });

  describe("/activity/asked", () => {
    it("lists only the calls that asked, whatever was then decided", async () => {
      serve();
      open("/activity/asked");
      expect(await tools()).toEqual(["draft_gmail_message", "send_gmail_message", "start_vm"]);
      expect(mocks.api).toHaveBeenCalledWith("/audit?limit=200&decision=need_approval");
      expect(screen.getByRole("button", { name: "Asked you" }).getAttribute("aria-pressed")).toBe("true");
      for (const row of await rows()) expect(row.getAttribute("data-kind")).toBe("asked");
    });

    it("says calmly that nothing has asked, and the All segment is the way back to every call (the prototype draws no clear-the-filter button)", async () => {
      serve([line({ tool: "read_note", span_id: "g", decision: "allow" })]);
      open("/activity/asked");
      expect(await screen.findByText("Nothing has asked you yet.")).toBeTruthy();
      expect(screen.queryByRole("button", { name: "clear the filter" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "All" }));
      expect(screen.getByTestId("where").textContent).toBe("/activity");
    });
  });

  describe("/activity/refused", () => {
    it("lists the refusals, the tools switched off and the cards denied, and nothing that ran or still waits", async () => {
      serve();
      open("/activity/refused");
      expect(await tools()).toEqual(["start_vm", "send_message", "merge_pull_request"]);
      expect(mocks.api).toHaveBeenCalledWith("/audit?limit=200&decision=deny");
      expect(mocks.api).toHaveBeenCalledWith("/audit?limit=200&decision=need_approval");
    });
  });

  describe("what was not read", () => {
    it("says so under the rows when the gateway's window was cut, and names the cards' window when decided cards were left out", async () => {
      serve(LINES, { truncated: true, historyTotal: 250 });
      open("/activity");
      await rows();
      const note = screen.getByTestId("window-note").textContent!;
      expect(note).toContain("Showing the latest 200");
      expect(note).not.toContain("of each kind");
      expect(note).toContain("Showing the latest 2 of 250 decisions");
      expect(note).not.toContain("may be missing");
    });

    it("says a denied call may be missing only on the reading that would drop it", async () => {
      serve(LINES, { historyTotal: 250 });
      open("/activity/refused");
      await rows();
      expect(screen.getByTestId("window-note").textContent).toContain("one you denied may be missing here");
    });

    it("says so on an empty reading too, where it would otherwise read as nothing refused", async () => {
      serve([line({ tool: "read_note", span_id: "g", decision: "allow" })], { truncated: true, historyTotal: 250 });
      open("/activity/refused");
      expect(await screen.findByText("Nothing has been refused.")).toBeTruthy();
      const note = screen.getByTestId("window-note").textContent!;
      expect(note).toContain("Showing the latest 200 of each kind");
      expect(note).toContain("of 250 decisions");
    });

    it("says nothing when every line and every decided card was read", async () => {
      serve();
      open("/activity");
      await rows();
      expect(screen.queryByTestId("window-note")).toBeNull();
    });

    it.each([["cards", "its cards: the approvals store is not readable"], ["runs", "its turns: the runs are not readable"]] as const)(
      "names a failed read of %s above the rows, which still draw", async (down, said) => {
        serve(LINES, { down });
        open("/activity");
        expect((await rows()).length).toBe(7);
        expect(screen.getByRole("alert").textContent).toContain(said);
      });
  });

  describe("the back link", () => {
    it("goes up to Advanced from the Log, and is not drawn on the readings, which are the page's own, so the heading stays put between them", () => {
      expect(parentOf("/activity", VIEWS)).toEqual({ to: "/advanced", label: "Advanced" });
      for (const path of ["/activity/asked", "/activity/refused"]) expect(parentOf(path, VIEWS), path).toBeNull();
    });

    it("is not drawn on a connector's calls: they are the Log filtered, as the prototype's `activity?p=` is, and the connector select names which", () => {
      expect(parentOf("/activity/plugin/proxmox", VIEWS)).toBeNull();
      expect(parentOf("/activity/plugin/proxmox/refused", VIEWS)).toBeNull();
    });
  });

  describe("the segments", () => {
    it("move the address, and a reload lands on the same reading", async () => {
      serve();
      open("/activity");
      await rows();
      fireEvent.click(screen.getByRole("button", { name: "Asked you" }));
      expect(screen.getByTestId("where").textContent).toBe("/activity/asked");
      fireEvent.click(screen.getByRole("button", { name: "Refused, off or blocked" }));
      expect(screen.getByTestId("where").textContent).toBe("/activity/refused");
      fireEvent.click(screen.getByRole("button", { name: "All" }));
      expect(screen.getByTestId("where").textContent).toBe("/activity");
    });

    it("send the old decisions address to the calls", async () => {
      serve();
      open("/activity/decisions");
      await rows();
      expect(screen.getByTestId("where").textContent).toBe("/activity");
    });

    it("have a calm first-run empty state", async () => {
      serve([]);
      open("/activity");
      expect(await screen.findByText("No calls yet.")).toBeTruthy();
    });
  });

  describe("the words under a row", () => {
    it("stamps the clock today, Yesterday the day before, and the date after", () => {
      const now = new Date(2026, 10, 5, 12, 0).getTime();
      expect(stamp(new Date(2026, 10, 5, 9, 48).getTime(), now)).toMatch(/9:48|09:48/);
      expect(stamp(new Date(2026, 10, 4, 23, 59).getTime(), now)).toBe("Yesterday");
      expect(stamp(new Date(2026, 10, 3, 9, 0).getTime(), now)).toMatch(/Nov/);
    });

    it("reads a host as having stayed only when it is on the allowlist", () => {
      for (const host of ["node1.home.arpa", "printer.local", "localhost", "127.0.0.1", "10.0.0.2", "10.123.0.5", "172.16.0.1", "172.31.255.255",
        "[::1]:8080", "host.docker.internal", "grafana.home.arpa:3000", "NODE1.HOME.ARPA."]) {
        expect(staysHere(host), host).toBe(true);
      }
      for (const host of ["gmail.googleapis.com", "api.github.com", "8.8.8.8", "172.32.0.1", "172.15.0.1", "192.169.1.1", "11.0.0.1", "example.com:443", "",
        // spellings a URL parser reads as a public address, and names the allowlist does not name
        "134744072", "0x08080808", "010.0.0.1", "127.1", "nas", "home.arpa", "evil.local.example.com",
        // shared, link-local, ULA and the other private-looking suffixes are not green
        "100.64.0.9", "100.100.100.100", "169.254.169.254", "fd00::1", "metadata.google.internal", "grafana.lan:3000"]) {
        expect(staysHere(host), host).toBe(false);
      }
    });
  });
});

describe("changes", () => {
  const T = Date.UTC(2026, 10, 14, 9, 0, 0);
  const CALLS = [
    { ts_ms: T + 30, tool: "mcp__github__list_issues", trace_id: "t1", known: true, span_id: "a", decision: "allow", rule: "allowed" },
    { ts_ms: T + 10, tool: "mcp__proxmox__list_vms", trace_id: "t1", known: true, span_id: "b", decision: "allow", rule: "allowed" },
  ];
  const CHANGES = [
    { id: 3, plugin: "github", at: T + 20, says: "Raised the tier to high" },
    { id: 2, plugin: "proxmox", at: T + 5, says: "Allowed 10.123.0.10 on your network for this connector's room alone" },
  ];

  function serve(changes: unknown = { items: CHANGES, next: null }, truncated = false) {
    mocks.api.mockImplementation((path: string) => {
      /* A READ OVER A REAL WIRE TAKES A MOMENT: the answer comes after a macrotask, so a test that reads the rows the instant the calls are drawn sees what a slow machine sees. */
      if (path.startsWith("/plugin-changes")) return new Promise((resolve, reject) => setTimeout(() => (changes instanceof Error ? reject(changes) : resolve(changes)), 30));
      if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 100, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve([]);
      if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
      if (path.startsWith("/plugins")) return Promise.resolve([{ name: "github", title: "GitHub", state: "installed" }, { name: "proxmox", title: "Proxmox", state: "installed" }]);
      if (path.startsWith("/audit")) return Promise.resolve({ lines: CALLS, total: CALLS.length, truncated });
      if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });   // the console's own refusals: none
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  }
  function open(at: string) {
    return render(<MemoryRouter initialEntries={[at]}><Routes><Route path="/activity/*" element={<Activity />} /></Routes></MemoryRouter>);
  }
  /* THE LOG SETTLES IN TWO STAGES: the calls draw first, and the changes are read for the stretch those calls cover (`since`), so they land a render later. `list` waits for the
   * second stage: reading the rows the instant the calls appear only worked while the changes' answer beat a 1 ms timer in Testing Library's own drain, which a loaded machine loses. */
  const list = async (changes = CHANGES.length) => {
    const calls = within(await screen.findByRole("list", { name: "calls" }));
    await waitFor(() => expect(calls.getAllByRole("listitem").filter((r) => r.getAttribute("data-testid") === "change")).toHaveLength(changes));
    return calls.getAllByRole("listitem");
  };

  beforeEach(() => { mocks.api.mockReset(); });

  describe("an owner's change in the Log", () => {
    it("stands among the calls in time order, naming the connector and what was changed", async () => {
      serve();
      open("/activity");
      const rows = await list();
      expect(rows.map((r) => r.getAttribute("data-testid"))).toEqual(["call", "change", "call", "change"]);
      expect(rows[1]!.textContent).toContain("GitHub");
      expect(rows[1]!.textContent).toContain("Raised the tier to high");
      expect(rows[3]!.textContent).toContain("Proxmox");
    });

    it("asks for one connector's lines on that connector's address, and for none under Asked or Refused", async () => {
      serve({ items: [CHANGES[0]], next: null });
      open("/activity/plugin/github");
      await list(1);
      expect(mocks.api).toHaveBeenCalledWith("/plugin-changes?limit=200&plugin=github");
      mocks.api.mockClear();
      serve();
      open("/activity/refused");
      await screen.findByRole("list", { name: "calls" });
      expect(mocks.api.mock.calls.map((c) => String(c[0])).filter((p) => p.startsWith("/plugin-changes"))).toEqual([]);
    });

    it("reads the changes for the stretch the calls cover: from the oldest call listed when the log was cut short, from the start when it was not", async () => {
      serve({ items: CHANGES, next: null }, true);
      open("/activity");
      await list();
      expect(mocks.api).toHaveBeenCalledWith(`/plugin-changes?limit=200&since=${T + 10}`);
      cleanup();
      mocks.api.mockClear();
      serve();
      open("/activity");
      await list();
      expect(mocks.api).toHaveBeenCalledWith("/plugin-changes?limit=200");
    });

    it("says when there are more changes in the stretch than a page reads", async () => {
      serve({ items: CHANGES, next: 2 });
      open("/activity");
      await list();
      expect(await screen.findByTestId("window-note")).toHaveProperty("textContent", expect.stringContaining("of your changes"));
    });

    it("leaves the calls as they were, and says so, when the changes could not be read", async () => {
      serve(new Error("the changes are not readable"));
      open("/activity");
      expect(await screen.findByRole("alert")).toHaveProperty("textContent", expect.stringContaining("its changes"));
      expect((await list(0)).map((r) => r.getAttribute("data-testid"))).toEqual(["call", "call"]);
    });
  });
});

describe("composite error status", () => {
  const RATE_LIMITED_RUN = {
    trace_id: "t-rl", status: "error:rate_limited", model: "m",
    adapter: "x", started_ts: 1_000,
  };

  function respond() {
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/approvals?state=history"))
        return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve([]);
      if (path.startsWith("/runs"))
        return Promise.resolve({ items: [RATE_LIMITED_RUN], total: 1 });
      if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });
      if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
      if (path.startsWith("/audit")) return Promise.resolve({ lines: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  }

  function draw() {
    render(
      <MemoryRouter initialEntries={["/activity/runs"]}>
        <Routes>
          <Route path="/activity/*" element={<Activity />} />
        </Routes>
      </MemoryRouter>,
    );
  }

  describe("Activity's run row classifies composite error statuses", () => {
    it("renders error:rate_limited as an error, not answered", async () => {
      respond();
      draw();
      const table = await screen.findByTestId("stream");
      expect(table.textContent).toContain("rate limited");
      expect(table.textContent).not.toContain("answered");
    });
  });
});

describe("composite refused status", () => {
  const RATE_LIMITED_RUN = {
    trace_id: "t-rl", status: "refused:rate_limited", model: "m",
    adapter: "x", started_ts: 1_000,
  };

  function respond() {
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/approvals?state=history"))
        return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve([]);
      if (path.startsWith("/runs"))
        return Promise.resolve({ items: [RATE_LIMITED_RUN], total: 1 });
      if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });
      if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
      if (path.startsWith("/audit")) return Promise.resolve({ lines: [], total: 0 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  }

  function draw() {
    render(
      <MemoryRouter initialEntries={["/activity/runs"]}>
        <Routes>
          <Route path="/activity/*" element={<Activity />} />
        </Routes>
      </MemoryRouter>,
    );
  }

  describe("Activity's run row classifies composite refused statuses", () => {
    it("renders refused:rate_limited as refused, not answered", async () => {
      respond();
      draw();
      const table = await screen.findByTestId("stream");
      expect(table.textContent).toContain("refused");
      expect(table.textContent).not.toContain("answered");
    });
  });
});

describe("decision plain", () => {
  const DENY_ROW = {
    ts_ms: 1_000, trace_id: "t1", tool: "bash", decision: "deny",
    rule: "shell-network-has-a-tool",
    reason: `Denied by policy [shell-network-has-a-tool]: it named curl; call "web_fetch" instead`,
    plain: "It tried to reach the network with curl, wget, nc, telnet, ftp or ssh, which this "
          + "machine refuses by name; call web_fetch to read a page instead.",
    known: true,
  };

  function respond() {
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/approvals?state=history"))
        return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve([]);
      if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
      if (path.startsWith("/plugins")) return Promise.resolve([]);
      if (path.startsWith("/audit")) return Promise.resolve({ lines: [DENY_ROW], total: 1 });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  }

  function draw() {
    render(
      <MemoryRouter initialEntries={["/activity"]}>
        <Routes>
          <Route path="/activity/*" element={<Activity />} />
        </Routes>
      </MemoryRouter>,
    );
  }

  describe("Activity's refused row says why", () => {
    it("renders the plain sentence for a policy deny, and the bare rule when there is none", async () => {
      respond();
      draw();
      const table = await screen.findByRole("list", { name: "calls" });
      expect(table.textContent).toContain("call web_fetch to read a page instead");
      expect(table.textContent).not.toContain("shell-network-has-a-tool");
      expect(within(table).getByText("Refused")).toBeTruthy();
    });

    it("draws no rule or sentence for an allow", async () => {
      mocks.api.mockImplementation((path: string) => {
        if (path.startsWith("/approvals?state=history"))
          return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
        if (path.startsWith("/approvals")) return Promise.resolve([]);
        if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
        if (path.startsWith("/plugins")) return Promise.resolve([]);
        if (path.startsWith("/audit"))
          return Promise.resolve({
            lines: [{ ts_ms: 2_000, trace_id: "t2", tool: "bash", decision: "allow",
                      rule: "allowed", known: true }],
            total: 1,
          });
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });
      draw();
      const table = await screen.findByRole("list", { name: "calls" });
      expect(table.textContent).not.toContain("allowed —");
      expect(table.textContent).not.toContain("shell-network-has-a-tool");
    });
  });

  /* A BACKGROUND TASK'S CARD SAYS WHOSE IT IS here too, as it does in the thread: the owner reads
   * this list to see what they were asked and what they decided, and a task's question is about work
   * they left running, not about what they just asked. `run_title` is the model's, so a text node. */
  describe("Activity's asked rows name a background task's", () => {
    it("prefixes a task's pending and decided cards with its title, and a turn's with nothing",
       async () => {
      const held = (span: string, trace: string, tool: string) =>
        ({ ts_ms: 1_000, trace_id: trace, span_id: span, tool, decision: "need_approval", rule: "web-search-asks", known: true });
      const card = { tool: "web_search", ns: "work", rule: "web-search-asks" };
      mocks.api.mockImplementation((path: string) => {
        if (path.startsWith("/approvals?state=history"))
          return Promise.resolve({ items: [
            { ...card, id: 2, trace_id: "t-kid-2", span_id: "s2", requested_at: 1_500, decided_at: 1_600,
              decision: "approved", run_title: "bike price", parent_trace_id: "t-parent" },
          ], total: 1, limit: 100, cursor: null });
        if (path.startsWith("/approvals")) return Promise.resolve([
          { ...card, id: 1, trace_id: "t-kid", span_id: "s1", requested_at: 1_000, run_title: "bike name",
            parent_trace_id: "t-parent" },
          { ...card, id: 3, trace_id: "t-turn", span_id: "s3", requested_at: 1_700, tool: "bash",
            run_title: null, parent_trace_id: null },
        ]);
        if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
        if (path.startsWith("/plugins")) return Promise.resolve([]);
        if (path.startsWith("/audit")) return Promise.resolve({ lines: [
          held("s1", "t-kid", "web_search"), held("s2", "t-kid-2", "web_search"), held("s3", "t-turn", "bash")], total: 3 });
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });
      draw();
      const table = await screen.findByRole("list", { name: "calls" });
      expect(table.textContent).toContain("Background · bike name");
      expect(table.textContent).toContain("Background · bike price");
      expect(table.textContent).not.toContain("Background · a background task");
      const bash = within(table).getAllByTestId("call").find((row) => row.textContent?.includes("bash"))!;
      expect(bash.textContent).not.toContain("Background");
    });
  });
});

describe("footer copy", () => {
  describe("Activity's calls footer", () => {
    it("offers the turn only where core recorded one, and sends the runs reading on from the footer and the tab", async () => {
      mocks.api.mockImplementation((path: string) => {
        if (path.startsWith("/approvals?state=history"))
          return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
        if (path.startsWith("/approvals")) return Promise.resolve([]);
        if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
        if (path.startsWith("/plugins")) return Promise.resolve([]);
        if (path.startsWith("/audit"))
          return Promise.resolve({
            lines: [{ ts_ms: 2_000, trace_id: "t1", tool: "bash", decision: "allow", rule: "allowed", known: true },
                    { ts_ms: 1_000, trace_id: "t2", tool: "ls", decision: "allow", rule: "allowed", known: false }],
            total: 2,
          });
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });
      render(
        <MemoryRouter initialEntries={["/activity"]}>
          <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
        </MemoryRouter>,
      );
      const rows = await screen.findAllByTestId("call");
      fireEvent.click(within(rows[0]!).getByRole("button"));
      expect(within(await screen.findByRole("dialog")).getByRole("link", { name: "Open turn trace" }).getAttribute("href")).toBe("/chat/run/t1");
      fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      fireEvent.click(within(rows[1]!).getByRole("button"));
      expect(within(await screen.findByRole("dialog")).queryByRole("link", { name: "Open turn trace" })).toBeNull();
      fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(screen.getByText(/Tap one for where it ran and the log entry/)).toBeTruthy();
      const runs = screen.getAllByRole("link", { name: "Chats and runs" });
      expect(runs.map((a) => a.getAttribute("href"))).toEqual(["/activity/runs", "/activity/runs"]);
      expect(screen.getByText(/Every chat and task that ran, failures included, is under/)).toBeTruthy();
    });
  });
});

describe("connector filter", () => {
  const wire = (plugin: string, tool: string) => `mcp__${plugin}__${tool}`;
  const DAY = Date.UTC(2026, 9, 30, 14, 0, 0);
  const line = (plugin: string, tool: string, over: Record<string, unknown> = {}) =>
    ({ ts_ms: DAY, trace_id: "t1", tool: wire(plugin, tool), decision: "allow", rule: "allowed", known: true, ...over });

  const FILES = [line("filesystem", "write_file", { ts_ms: DAY + 2000, decision: "deny", rule: "plugin-tool-off", plain: "That tool is switched off." }),
    line("filesystem", "read_text_file", { ts_ms: DAY + 1000 })];
  const MAIL = [line("google-workspace", "send_gmail_message", { ts_ms: DAY + 3000, trace_id: "t3" })];
  const EVERYTHING = [...MAIL, ...FILES, { ts_ms: DAY, trace_id: "t0", tool: "bash", decision: "allow", rule: "allowed", known: true }];
  const PLUGINS = [{ name: "filesystem", title: "Filesystem", state: "installed" }, { name: "google-workspace", title: "Google Workspace", state: "installed" }];

  /** The server's own filters: a plugin's query narrows `lines` to that plugin's wire names, a decision's to that decision. */
  const audit = (query: string) => {
    const params = new URLSearchParams(query.split("?")[1]);
    const plugin = params.get("plugin");
    const decision = params.get("decision");
    const lines = EVERYTHING.filter((l) => (!plugin || l.tool.startsWith(`mcp__${plugin}__`)) && (!decision || l.decision === decision));
    return { lines, total: lines.length };
  };

  function serve(over: Partial<Record<"plugins" | "audit", (path: string) => unknown>> = {}) {
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve([]);
      if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
      /* An answer that throws is a rejected read, as the API's own failure is. */
      if (path.startsWith("/plugins")) return Promise.resolve().then(() => (over.plugins ? over.plugins(path) : PLUGINS));
      if (path.startsWith("/audit")) return Promise.resolve().then(() => (over.audit ? over.audit(path) : audit(path)));
      if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });   // the console's own refusals: none
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  }

  const Where = () => <output data-testid="where">{useLocation().pathname}</output>;

  function open(at: string) {
    return render(
      <MemoryRouter initialEntries={[at]}>
        <Routes><Route path="/activity/*" element={<><Activity /><Where /></>} /></Routes>
      </MemoryRouter>);
  }

  const picker = () => screen.findByRole("combobox", { name: "Connector" }) as Promise<HTMLSelectElement>;
  const choices = (select: HTMLElement) => within(select).getAllByRole("option").map((o) => o.textContent);
  const pick = async (name: string) => fireEvent.change(await picker(), { target: { value: name } });
  const rows = async () => within(await screen.findByRole("list", { name: "calls" })).getAllByTestId("call");
  const reads = () => mocks.api.mock.calls.map(([path]) => String(path)).filter((p) => p.startsWith("/audit?"));

  beforeEach(() => {
    mocks.api.mockReset();
  });

  describe("the select", () => {
    it("lists the installed connectors by title beneath an all-plugins choice, and is on that choice with no filter", async () => {
      serve();
      open("/activity");
      const select = await picker();
      await waitFor(() => expect(choices(select)).toEqual(["All connectors", "Filesystem", "Google Workspace"]));
      expect(select.value).toBe("");
      expect(mocks.api).toHaveBeenCalledWith("/plugins");
      expect((await rows()).length).toBe(4);
    });

    it("moves the address to the connector it names and draws only that connector's calls", async () => {
      serve();
      open("/activity");
      await waitFor(async () => expect(choices(await picker())).toContain("Filesystem"));
      await pick("filesystem");
      expect(screen.getByTestId("where").textContent).toBe("/activity/plugin/filesystem");
      await waitFor(async () => expect((await rows()).length).toBe(2));
      const list = within(screen.getByRole("list", { name: "calls" }));
      expect(list.getByText("That tool is switched off.", { exact: false })).toBeTruthy();
      expect(list.queryByText(/google-workspace|bash/)).toBeNull();
      expect(mocks.api).toHaveBeenCalledWith("/audit?limit=200&plugin=filesystem");
    });

    it("lifts the filter on the all-plugins choice, back to the unfiltered calls", async () => {
      serve();
      open("/activity/plugin/filesystem");
      await waitFor(async () => expect(choices(await picker())).toContain("Filesystem"));
      await pick("");
      expect(screen.getByTestId("where").textContent).toBe("/activity");
    });

    it("keeps the outcome reading when the connector changes, and the connector when the reading does", async () => {
      serve();
      open("/activity/asked");
      await waitFor(async () => expect(choices(await picker())).toContain("Filesystem"));
      await pick("filesystem");
      expect(screen.getByTestId("where").textContent).toBe("/activity/plugin/filesystem/asked");
      fireEvent.click(await screen.findByRole("button", { name: "Refused, off or blocked" }));
      expect(screen.getByTestId("where").textContent).toBe("/activity/plugin/filesystem/refused");
    });
  });

  describe("the address is the filter", () => {
    it("opens on the connector the address names, as a refresh or a link would, with its choice on", async () => {
      serve();
      open("/activity/plugin/google-workspace");
      const list = await rows();
      expect(list.length).toBe(1);
      expect(list[0]!.textContent).toContain("send_gmail_message");
      await waitFor(async () => expect((await picker()).value).toBe("google-workspace"));
      expect(choices(await picker())).toContain("Google Workspace");
    });

    it("lists a connector that was removed when the address names it, since its calls stay in Activity", async () => {
      serve({ plugins: () => [PLUGINS[0]], audit: () => ({ lines: MAIL, total: 1 }) });
      open("/activity/plugin/google-workspace");
      const select = await picker();
      await waitFor(() => expect(choices(select)).toEqual(["All connectors", "Filesystem", "google-workspace"]));
      expect(select.value).toBe("google-workspace");
      expect((await rows()).length).toBe(1);
    });

    it("never shows the last connector's rows under the next one while they are read", async () => {
      let release: (v: unknown) => void = () => {};
      serve({ audit: (path) => (path.includes("plugin=google-workspace") ? new Promise((r) => { release = r; }) : audit(path)) });
      open("/activity/plugin/filesystem");
      await waitFor(async () => expect((await rows()).length).toBe(2));
      await waitFor(async () => expect(choices(await picker())).toContain("Google Workspace"));
      await pick("google-workspace");
      await waitFor(() => expect(screen.queryByRole("list", { name: "calls" })).toBeNull());
      release(audit("/audit?limit=200&plugin=google-workspace"));
      expect((await rows()).length).toBe(1);
      expect(screen.queryByText(/write_file/)).toBeNull();
    });
  });

  describe("no calls, and calls that cannot be read", () => {
    it("says the connector has no calls, as the filter's doing, and the connector select is the way back to the unfiltered calls (no clear-the-filter button)", async () => {
      serve({ audit: () => ({ lines: [], total: 0 }) });
      open("/activity/plugin/filesystem");
      expect(await screen.findByText("No calls from Filesystem yet.")).toBeTruthy();
      expect(screen.queryByRole("list", { name: "calls" })).toBeNull();
      expect(screen.queryByRole("button", { name: "clear the filter" })).toBeNull();
      fireEvent.change(screen.getByLabelText("Connector"), { target: { value: "" } });
      expect(screen.getByTestId("where").textContent).toBe("/activity");
    });

    it("says why its calls could not be read, beside a Retry that reads again, and the select stands", async () => {
      let down = true;
      serve({ audit: (path) => { if (down) throw new ApiError(500, "the audit log is not readable"); return audit(path); } });
      open("/activity/plugin/filesystem");
      expect(await screen.findByText("Could not read its calls: the audit log is not readable")).toBeTruthy();
      expect((await picker()).value).toBe("filesystem");
      down = false;
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect((await rows()).length).toBe(2);
      expect(reads().length).toBeGreaterThan(1);
    });

    it("says the connector list did not load, and the filter still works on the address", async () => {
      serve({ plugins: () => { throw new ApiError(500, "no connector store"); } });
      open("/activity/plugin/filesystem");
      expect(await screen.findByText(/its connectors: no connector store/)).toBeTruthy();
      expect((await rows()).length).toBe(2);
    });
  });
});

describe("runs words", () => {
  const WIRE = "mcp__filesystem__write_file";
  const PAUSED = { outcome: "refused", id: 1, trace_id: "t-1", span_id: "s-1", ts: 3_000, kind: "tool", tool: WIRE, allowed: 0, status: "denied", input_summary: "/mnt/docs/local.txt" };
  const REFUSED = { outcome: "refused", id: 2, trace_id: "t-2", span_id: "s-2", ts: 2_000, kind: "tool", tool: "shell", allowed: 0, status: "denied", input_summary: "rm -rf x" };
  const CARD = { id: 9, trace_id: "t-1", span_id: "s-1", tool: WIRE, plugin: "filesystem", requested_at: 2_900, decided_at: 3_100, decision: "denied", input_digest: "write_file /mnt/docs/local.txt" };

  function serve(events: unknown[], cards: unknown[]) {
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: cards, total: cards.length, limit: 100, cursor: null });
      if (path.startsWith("/approvals")) return Promise.resolve([]);
      if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
      if (path.startsWith("/events")) return Promise.resolve({ events, total: events.length });
      if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
      if (path.startsWith("/plugins")) return Promise.resolve([{ name: "filesystem", title: "Filesystem" }, { name: "google-workspace", title: "Google Workspace" }]);
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
    return render(<MemoryRouter initialEntries={["/activity/runs"]}><Routes><Route path="/activity/*" element={<Activity />} /></Routes></MemoryRouter>);
  }

  describe("the words", () => {
    it("name a tool by its connector and what it does, never by its wire name", () => {
      expect(toolTitle(WIRE, [{ name: "filesystem", title: "Filesystem" }])).toBe("Filesystem · write file");
      expect(toolTitle("mcp__google-workspace__draft_gmail_message", [])).toBe("Google Workspace · draft gmail message");
      expect(toolTitle("web_fetch", [])).toBe("web fetch");
    });
    it("say a refusal, a failure and a card's story apart", () => {
      expect(toolVerdict({ outcome: "refused", allowed: 0 })).toBe("refused");
      expect(toolVerdict({ outcome: "failed", allowed: 1, status: "error" })).toBe("failed");
      expect(toolVerdict({ outcome: "ran", allowed: 1, status: "ok" })).toBe("ran");
      expect(toolVerdict({ outcome: "loaded", allowed: null, status: "loaded" })).toBe("loaded, not run");
      expect(cardVerdict({ decided_at: null })).toBe("waiting on you");
      expect(cardVerdict({ decided_at: 1, decision: "approved" })).toBe("you allowed it");
      expect(cardVerdict({ decided_at: 1, decision: "denied" })).toBe("you denied it");
      expect(cardVerdict({ decided_at: 1, decision: "denied", rule: "PLUGIN:install" })).toBe("you cancelled it");
    });
  });

  describe("the Runs page", () => {
    it("shows no wire name, and a call that paused for a card is one row, 'you denied it', never 'refused by the gate'", async () => {
      serve([PAUSED, REFUSED], [CARD]);
      const table = await screen.findByTestId("stream");
      expect(table.textContent).not.toMatch(/mcp__/);
      expect(table.textContent).not.toContain("refused by the gate");
      const rows = within(table).getAllByRole("row").slice(1).filter((r) => !r.hasAttribute("data-testid"));
      expect(rows).toHaveLength(2);
      const paused = rows.find((r) => r.textContent!.includes("Filesystem · write file"))!;
      expect(paused.textContent).toContain("you denied it");
      expect(paused.textContent).not.toContain("refused");
      const refused = rows.find((r) => r.textContent!.includes("shell"))!;
      expect(refused.textContent).toContain("refused");
    });

    it("says a tool the assistant only loaded was loaded and not run, not 'not recorded'", async () => {
      const loaded = { outcome: "loaded", id: 3, trace_id: "t-3", span_id: "s-3", ts: 4_000, kind: "tool", tool: WIRE, allowed: null, status: "loaded", input_summary: "/mnt/docs/local.txt" };
      serve([loaded], []);
      const table = await screen.findByTestId("stream");
      const row = within(table).getAllByRole("row").slice(1).find((r) => r.textContent!.includes("Filesystem · write file"))!;
      expect(row.textContent).toContain("loaded, not run");
      expect(table.textContent).not.toContain("not recorded");
    });

    it("names an install or a task's card by what it asks, never by the JSON or the one-word column it is kept in", async () => {
      const install = { id: 11, trace_id: "plugin-install:abc", tool: "plugin", kind: "plugin_install", rule: "PLUGIN:install", plugin: "google-workspace", requested_at: 2_000, decided_at: null,
        input_digest: '{"job":"4d9cd211234b4558b15630ea15e3d947","connector":{"name":"google-workspace"}}' };
      const turnOn = { id: 12, trace_id: "task-create:list_prs", tool: "task", kind: "task_create", rule: "TASK:create", task: "list_prs", requested_at: 2_500, decided_at: 2_600, decision: "approved",
        input_digest: "Turn on the standing task 'list_prs'? Its instructions, verbatim: List PRs" };
      serve([], [install, turnOn]);
      const table = await screen.findByTestId("stream");
      expect(table.textContent).toContain("Install Google Workspace");
      expect(table.textContent).toContain("Turn on the task “List prs”");
      expect(table.textContent).not.toMatch(/\{"job"|connector · |task · Turn on the standing/);
    });

    it("names a task's run by the task's name in words, not its slug", async () => {
      mocks.api.mockImplementation((path: string) => {
        if (path.startsWith("/runs")) return Promise.resolve({ items: [{ trace_id: "t-9", job: "use_the_filesystem_write_file_tool", started_ts: 3_000, status: "ok", model: "qwen" },
          { trace_id: "t-8", job: "verify-chain", started_ts: 2_000, status: "ok" }], total: 2 });
        if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });
        if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
        if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 100, cursor: null });
        if (path.startsWith("/approvals")) return Promise.resolve([]);
        if (path.startsWith("/plugins")) return Promise.resolve([]);
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });
      render(<MemoryRouter initialEntries={["/activity/runs"]}><Routes><Route path="/activity/*" element={<Activity />} /></Routes></MemoryRouter>);
      const table = await screen.findByTestId("stream");
      await waitFor(() => expect(table.textContent).toContain("Use the filesystem write file tool"));
      expect(table.textContent).toContain("Verify chain");
      expect(table.textContent).not.toMatch(/use_the_filesystem|verify-chain/);
    });

    it("keeps the raw names one tap behind Details", async () => {
      serve([PAUSED], [CARD]);
      const table = await screen.findByTestId("stream");
      expect(within(table).queryByTestId("run-details")).toBeNull();
      fireEvent.click(within(table).getByRole("button", { name: "Details" }));
      const raw = within(table).getByTestId("run-details");
      expect(raw.textContent).toContain(WIRE);
      expect(raw.textContent).toContain("t-1");
      fireEvent.click(within(table).getByRole("button", { name: "Details" }));
      expect(within(table).queryByTestId("run-details")).toBeNull();
    });

    it("names its tiles for what they count, not for what a screen showed", async () => {
      serve([], []);
      await screen.findByText(/Nothing here yet/);
      const tiles = screen.getByTestId("honesty").textContent!;
      expect(tiles).not.toMatch(/the honest number|shown, never checked|what the room started|nothing verified/);
      expect(tiles).toContain("chats and tasks your assistant started");
    });
  });
});

describe("tool status", () => {
  const EVENT = {
    id: 7, trace_id: "t-1", ts: 2_000, kind: "tool", tool: "shell", outcome: "failed", allowed: 1, status: "error",
  };

  describe("Activity's tool row honours the call's status", () => {
    it("lists an allowed-but-errored call as failed under errors", async () => {
      mocks.api.mockImplementation((path: string) => {
        if (path.startsWith("/approvals?state=history"))
          return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
        if (path.startsWith("/approvals")) return Promise.resolve([]);
        if (path.startsWith("/runs")) return Promise.resolve({ items: [], total: 0 });
        if (path.startsWith("/events")) return Promise.resolve({ events: [EVENT], total: 1 });
        if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
        if (path.startsWith("/audit")) return Promise.resolve({ lines: [], total: 0 });
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });
      render(
        <MemoryRouter initialEntries={["/activity/errors"]}>
          <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
        </MemoryRouter>,
      );
      const table = await screen.findByTestId("stream");
      expect(table.textContent).toContain("failed");
      expect(table.textContent).not.toContain("allowed");
    });
  });
});

describe("unfinished run", () => {
  const RUNS = [
    { trace_id: "t-bad", status: "ok", job: "write_the_receipts", model: "m", adapter: "x", started_ts: 2_000, occurrence: "unfinished" },
    { trace_id: "t-good", status: "ok", job: "morning_brief", model: "m", adapter: "x", started_ts: 1_000 },
  ];

  describe("Activity's run row for a task that did not do its work", () => {
    it("says it did not finish, in amber, and leaves the one that did as ran", async () => {
      mocks.api.mockImplementation((path: string) => {
        if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 0, cursor: null });
        if (path.startsWith("/approvals")) return Promise.resolve([]);
        if (path.startsWith("/runs")) return Promise.resolve({ items: RUNS, total: 2 });
        if (path.startsWith("/events")) return Promise.resolve({ events: [], total: 0 });
        if (path.startsWith("/ledger")) return Promise.resolve({ cost: 0, runs: 0 });
        if (path.startsWith("/audit")) return Promise.resolve({ lines: [], total: 0 });
        return Promise.reject(new Error(`unexpected call: ${path}`));
      });
      render(
        <MemoryRouter initialEntries={["/activity/runs"]}>
          <Routes><Route path="/activity/*" element={<Activity />} /></Routes>
        </MemoryRouter>,
      );
      const table = await screen.findByTestId("stream");
      const rows = [...table.querySelectorAll("li, tr")].filter((row) => /receipts|brief/i.test(row.textContent ?? ""));
      const bad = rows.find((row) => /receipts/i.test(row.textContent ?? ""))!;
      const good = rows.find((row) => /brief/i.test(row.textContent ?? ""))!;
      expect(bad.textContent).toContain("didn't finish");
      expect(bad.textContent).not.toContain("ran");
      expect(bad.innerHTML).toContain("text-signal");
      expect(good.textContent).toContain("ran");
      expect(good.textContent).not.toContain("didn't finish");
    });
  });
});
