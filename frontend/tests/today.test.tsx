/* Today is composed from reads that already exist, and says nothing a read does not back.
 *
 * THE CONTROLS: with every read empty the page draws its calm states; with one read failing, that
 * section says so and the others still draw. The ask box is the one control: a send carries its words
 * to a new chat in router state, and an empty box sends nothing. THE WALL beside them, in
 * `today-census.test.ts`: no literal on the page outside its words. The fixtures are the reads' real
 * shapes (`/approvals`, `/plugins`, `/audit`, `/ledger`, `/settings`, `/memory/changes`, `/analyst/findings`, `/models/chain`).
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), revision: "" }));

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => mocks.revision,
}));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
}));

import { ApiError } from "../src/kernel/lib/api";
import { dropHolds, holdDecide } from "../src/kernel/lib/decidehold";
import Today from "../src/surfaces/today/Today";
import { midnight, sinceMidnight } from "../src/kernel/ui/clock";

const NOON = new Date(2026, 10, 5, 13, 4).getTime();
/** The night "While you slept" covers at NOON: the owner's local 22:00 to 07:00 that has begun (`GET /today/slept`). */
const NIGHT = { from_ms: new Date(2026, 10, 4, 22).getTime(), to_ms: new Date(2026, 10, 5, 7).getTime() };
const card = (id: number, over: Record<string, unknown> = {}) => ({
  id, trace_id: `t${id}`, tool: "mcp__google-workspace__draft_gmail_message", plugin: "google-workspace",
  kind: "plugin_tool", rule: "plugin-tool-asks", requested_at: NOON - id * 60_000, decided_at: null,
  sentence: `Save a draft ${id} in Gmail`, ...over,
});
const plugin = (name: string, state: string) => ({ name, title: name, state });

type Reads = Record<string, unknown>;
const CAP = { settings: [{ key: "caps.metered_budget_usd_per_day", value: 5 }, { key: "assistant.name", value: "Assistant" }] };
/* Something is connected (one plugin is installed), so the quiet line draws; `NOTHING` is the stack with neither a plugin nor a space. */
const FILES = { name: "filesystem", title: "Filesystem", state: "installed" };
const EMPTY: Reads = {
  approvals: [], paused: [], plugins: [FILES], spaces: [], schedule: { jobs: [] }, runs: { items: [] }, summary: [], slept: { ...NIGHT, runs: [] }, ran: { total: 0 }, ledger: { cost: 0 }, levers: CAP,
  changes: { since: 0, changes: 0 }, digest: { night: NIGHT, lines: [], more: 0, held: 0, agreement: null }, chain: { chain: [], answers_now: null }, models: { data: [] },
  analyst: { state: "none", run: null, findings: [] }, strip: { items: [] }, account: {},
};

/** Answers each path from `reads`; `fail` names reads that reject. */
function serve(over: Reads = {}, fail: string[] = []) {
  const reads = { ...EMPTY, ...over };
  mocks.api.mockImplementation((path: string) => {
    const name = path === "/models" ? "models" : path.startsWith("/today/slept") ? "slept" : path.startsWith("/today/digest") ? "digest" : path.startsWith("/approvals?state=paused") ? "paused" : path.startsWith("/approvals") ? "approvals" : path.startsWith("/plugins") ? "plugins"
      : path.startsWith("/audit") ? "ran" : path.startsWith("/ledger") ? "ledger" : path.startsWith("/settings") ? "levers"
      : path.startsWith("/memory/changes") ? "changes" : path.startsWith("/spaces/summary") ? "summary" : path.startsWith("/spaces") ? "spaces"
      : path.startsWith("/account") ? "account" : path.startsWith("/today/strip") ? "strip" : path.startsWith("/analyst") ? "analyst" : path.startsWith("/schedule") ? "schedule" : path.startsWith("/runs") ? "runs" : "chain";
    return fail.includes(name) ? Promise.reject(new Error(`${name} is down`)) : Promise.resolve(reads[name]);
  });
}

function Seen() {
  const at = useLocation();
  return <p data-testid="chat-screen">{JSON.stringify(at.state)}</p>;
}

async function open() {
  const view = render(
    <MemoryRouter initialEntries={["/today"]}>
      <Routes>
        <Route path="/today" element={<Today />} />
        <Route path="/chat" element={<Seen />} />
        <Route path="*" element={<p>elsewhere</p>} />
      </Routes>
    </MemoryRouter>);
  await act(async () => {});
  return view;
}

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); mocks.revision = ""; });
afterEach(() => { vi.useRealTimers(); mocks.api.mockReset(); });

describe("a part of the product that does not answer", () => {
  it("is said above the ask box, in plain words, and not at all while everything answers", async () => {
    serve();
    const reads = mocks.api.getMockImplementation()!;
    const ALL = { sentinel: true, vault: true, agent: true, runner: true, rooms: true };
    mocks.api.mockImplementation((path: string) => (path === "/health" ? Promise.resolve({ status: "ok", ready: true, reachable: ALL }) : reads(path)));
    await open();
    expect(screen.queryByTestId("service-banner")).toBeNull();
    cleanup();
    mocks.api.mockImplementation((path: string) => (path === "/health"
      ? Promise.resolve({ status: "degraded", ready: true, reachable: { ...ALL, agent: false, runner: false } }) : reads(path)));
    await open();
    // Said once a second read agrees (`services.CONFIRM_MS`): one missed probe is not an outage.
    const banner = await screen.findByTestId("service-banner", undefined, { timeout: 5000 });
    expect(banner.textContent).toContain("The assistant is not answering");
    expect(banner.compareDocumentPosition(screen.getByRole("textbox")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("the strip of goals and ideas", () => {
  const CARDS = { items: [
    { kind: "goal", id: "g1", title: "Fix backup retention", chats: 2, worked_ms: NOON - 3 * 3_600_000, href: "/chat/s1" },
    { kind: "idea", id: "i1", title: "Weekly homelab report", why: "You ask about backups most days", href: "/tasks", made_ms: NOON },
  ] };
  const strip = () => screen.getByRole("list", { name: "Goals and ideas" });

  it("is one card for each goal and idea, each the way to somewhere, and a goal draws no progress it does not know", async () => {
    serve({ strip: CARDS });
    await open();
    const cards = within(strip()).getAllByTestId("strip-card");
    expect(cards.map((c) => [c.getAttribute("href"), c.textContent])).toEqual([
      ["/chat/s1", "GoalFix backup retention2 chats · worked on 3h ago"],
      ["/tasks", "IdeaWeekly homelab reportYou ask about backups most days"]]);
    expect(strip().querySelector("[role=progressbar], .prog")).toBeNull();
  });

  it("wraps onto the next line instead of running off the right edge with its last card cut", async () => {
    serve({ strip: { items: [CARDS.items[0], { ...CARDS.items[0], id: "g2", href: "/chat/s2" }, { ...CARDS.items[0], id: "g3", href: "/chat/s3" }, CARDS.items[1]] } });
    await open();
    expect(strip().className).toMatch(/\bgrid\b/);
    expect(strip().className).not.toMatch(/overflow-x-(auto|scroll)/);
    expect(within(strip()).getAllByTestId("strip-card")).toHaveLength(4);
  });

  it("says one chat in the singular and just now for a goal worked on this minute", async () => {
    serve({ strip: { items: [{ ...CARDS.items[0], chats: 1, worked_ms: NOON - 60_000 }] } });
    await open();
    expect(within(strip()).getByTestId("strip-card").textContent).toContain("1 chat · worked on just now");
  });

  it("says a goal taken from a chat that opened on a tool and a path in words, without the tool's name or the path, and leaves a title in words as it is written", async () => {
    serve({ strip: { items: [
      { ...CARDS.items[0], id: "g2", title: "Use read_text_file to read /mnt/docs/notes.md and tell me what it says", href: "/chat/s2" },
      { ...CARDS.items[0], id: "g3", title: "Use mcp__filesystem__write_file to save the numbers", href: "/chat/s3" },
      CARDS.items[0]] } });
    await open();
    expect(within(strip()).getAllByTestId("strip-card").map((c) => [c.getAttribute("href"), c.textContent!.split("2 chats")[0]])).toEqual([
      ["/chat/s2", "GoalUse read text file to read notes.md and tell me what it says"], ["/chat/s3", "GoalUse write file to save the numbers"], ["/chat/s1", "GoalFix backup retention"]]);
    expect(strip().textContent).not.toContain("A chat's request");
    expect(strip().textContent).not.toMatch(/read_text_file|\/mnt\/|mcp__/);
  });

  it("draws nothing when there is nothing on it", async () => {
    serve();
    await open();
    expect(screen.queryByRole("list", { name: "Goals and ideas" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Goals and ideas" })).toBeNull();
  });

  it("says a strip that could not be read, and the rest of the page still draws", async () => {
    serve({}, ["strip"]);
    await open();
    expect(await screen.findByText(/Could not read your goals and ideas/)).toBeTruthy();
    expect(screen.getByRole("region", { name: "Needs you" })).toBeTruthy();
  });

  it("is not drawn on the clean start, where there is nothing to be working toward", async () => {
    serve({ strip: CARDS, plugins: [], spaces: [] });
    await open();
    expect(screen.queryByRole("list", { name: "Goals and ideas" })).toBeNull();
  });
});

const SPACE = (name: string, title: string, over: Record<string, unknown> = {}) => ({ name, title, icon: "folder", plugins: ["files"], chats: 0, ...over });
const needs = () => screen.getByRole("region", { name: "Needs you" });

describe("Today with nothing connected", () => {
  const NOTHING: Reads = { plugins: [], spaces: [] };

  it("is the prototype's clean start: what works with no connector, as chips, and the two ways to connect something", async () => {
    serve(NOTHING);
    await open();
    expect(screen.getByText("A clean start. Ask anything below.")).toBeTruthy();
    const card = screen.getByRole("region", { name: "Nothing is connected, and that's fine" });
    expect(card.textContent).toContain("These work right now, with no connectors:");
    expect(within(card).getAllByRole("button").map((b) => b.textContent)).toEqual(["Remember that I sign emails “Sam”", "Plan a weekend away",
      "Explain how compound interest works", "Search the web for the latest Python release notes"]);
    expect(within(card).getByRole("link", { name: /Make a space/ }).getAttribute("href")).toBe("/spaces/new");
    expect(within(card).getByRole("link", { name: /Browse connectors/ }).getAttribute("href")).toBe("/plugins/marketplace");
    // nothing else of the page: no Needs you, no quiet line, no spaces
    expect(screen.queryByRole("region", { name: "Needs you" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Activity" })).toBeNull();
    expect(screen.queryByText("Nothing needs you.")).toBeNull();
  });

  it("starts a real chat with the words of the chip the owner taps, and sends nothing before the tap", async () => {
    serve(NOTHING);
    await open();
    expect(screen.queryByTestId("chat-screen")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Plan a weekend away" }));
    expect((await screen.findByTestId("chat-screen")).textContent).toBe(JSON.stringify({ send: "Plan a weekend away" }));
  });

  describe("with something waiting", () => {
    const finding = { id: 1, rule: "unknown-principal", tier: "critical", source: "A", page: "sent", suggested_action: "Find what presented that identity.", what: "2 decisions came from svc:ghost." };
    const ran = new Date(2026, 10, 5, 2, 31).getTime();
    const WAITING: Reads = { ...NOTHING, approvals: [card(1)], analyst: { state: "done", run: { started_ms: ran - 60_000, finished_ms: ran }, findings: [finding] } };
    const narrow = (on: boolean) => {
      vi.stubGlobal("innerWidth", on ? 390 : 1440);
      vi.stubGlobal("matchMedia", (q: string) => ({ matches: on && q.includes("47.5rem"), media: q, addEventListener: () => {}, removeEventListener: () => {} }));
    };
    afterEach(() => { vi.unstubAllGlobals(); });

    it.each([["desktop", false], ["phone", true]])("draws Needs you and While you slept in the spec's order, and the lede counts what waits, at %s width", async (_name, phone) => {
      narrow(phone);
      serve(WAITING);
      await open();
      expect(screen.getByText("One thing needs you.")).toBeTruthy();
      expect(screen.queryByText("A clean start. Ask anything below.")).toBeNull();
      const waiting = needs();
      expect(within(waiting).getAllByRole("listitem")).toHaveLength(1);
      expect(within(waiting).getByText("Save a draft 1 in Gmail")).toBeTruthy();
      const slept = screen.getByRole("region", { name: "While you slept" });
      const clean = screen.getByRole("region", { name: "Nothing is connected, and that's fine" });
      const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
      expect(before(waiting, slept), "Needs you, then While you slept").toBe(true);
      expect(before(slept, clean), "then the clean start's invitation").toBe(true);
      expect(slept.querySelector(".max-nav\\:grid-cols-1"), "one column on a phone").toBeTruthy();
      // the quiet line and the strip are still the busy page's
      expect(screen.queryByRole("link", { name: "Activity" })).toBeNull();
    });

    it.each([["still being read", () => new Promise<never>(() => {})], ["failed", () => Promise.reject(new Error("parked is down"))]])(
      "draws a pending card it has loaded while the night's parked read is %s", async (_state, parked) => {
        serve(WAITING);
        const reads = mocks.api.getMockImplementation()!;
        mocks.api.mockImplementation((path: string) => (path === "/parked" ? parked() : reads(path)));
        await open();
        const waiting = within(needs()).getAllByRole("listitem");
        expect(waiting).toHaveLength(1);
        expect(waiting[0]!.textContent).toContain("Save a draft 1 in Gmail");
        expect(screen.getByRole("region", { name: "Nothing is connected, and that's fine" })).toBeTruthy();
      });

    it("says a waiting read that failed in Needs you's place, and keeps the clean start", async () => {
      serve(NOTHING, ["approvals"]);
      await open();
      expect(within(needs()).getByText(/Could not read what is waiting on you/)).toBeTruthy();
      expect(screen.getByRole("region", { name: "Nothing is connected, and that's fine" })).toBeTruthy();
    });
  });

  it("is the ordinary page once a connector is installed", async () => {
    serve({ plugins: [FILES], spaces: [] });
    await open();
    expect(screen.queryByRole("region", { name: "Nothing is connected, and that's fine" })).toBeNull();
    expect(screen.getByRole("region", { name: "Needs you" })).toBeTruthy();
  });
});

describe("the greeting", () => {
  it("says the name the account signs in with, as Welcome does (it said 'Good afternoon.' to nobody)", async () => {
    serve({ account: { username: "robin" } });
    await open();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Good afternoon, robin.");
  });

  it("says no name when the account read fails, and the page still draws", async () => {
    serve({}, ["account"]);
    await open();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Good afternoon.");
    expect(screen.getByRole("region", { name: "Needs you" })).toBeTruthy();
  });
});

describe("Today with every read empty", () => {
  it("greets by the hour, says nothing needs you, and keeps the ask box and the quiet line", async () => {
    serve();
    await open();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Good afternoon.");
    expect(screen.getByText("Thursday, November 5")).toBeTruthy();
    // the lede says it, and the section says what its two reads found
    expect(screen.getByText("Nothing needs you.")).toBeTruthy();
    expect(within(needs()).getByText("No card is waiting and no connector is missing a token.")).toBeTruthy();
    expect(within(needs()).queryByRole("list")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Message" })).toBeTruthy();
    expect(screen.getByText("$0.00 spent")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/tool calls?\b/);
    expect(screen.getByRole("link", { name: "Activity" }).getAttribute("href")).toBe("/activity");
    expect(screen.getByRole("link", { name: "No memory changes" }).getAttribute("href")).toBe("/memory/changes");
  });

  it("draws no quiet line when nothing is connected, and draws it once a connector or a space is", async () => {
    serve({ plugins: [], spaces: [] });
    const first = await open();
    expect(screen.queryByRole("link", { name: "Activity" })).toBeNull();
    expect(screen.queryByText(/spent/)).toBeNull();
    first.unmount();
    serve({ plugins: [], spaces: [SPACE("work", "Work")] });
    const second = await open();
    expect(screen.getByRole("link", { name: "Activity" })).toBeTruthy();
    second.unmount();
    serve({ plugins: [FILES], spaces: [] });
    await open();
    expect(screen.getByRole("link", { name: "Activity" })).toBeTruthy();
  });

  it("does not take an unread connector list or space list for an empty stack", async () => {
    serve({ plugins: [], spaces: [] }, ["spaces"]);
    const first = await open();
    expect(screen.getByRole("link", { name: "Activity" })).toBeTruthy();
    first.unmount();
    serve({ plugins: [], spaces: [] }, ["plugins"]);
    await open();
    expect(screen.getByRole("link", { name: "Activity" })).toBeTruthy();
  });

  it("draws nothing of the blocks the end state does not have", async () => {
    serve();
    await open();
    for (const gone of [/Running now/, /While you were away/, /Memory changes/, /^Spend$/, /Ask about this/, /Mail digest/]) {
      expect(screen.queryByText(gone)).toBeNull();
    }
  });
});

describe("Needs you", () => {
  /* The allowed card's post is on its way until the test lets it answer. */
  let answer: () => void = () => {};
  afterEach(() => { dropHolds(); answer(); });

  it("leaves a card this tab allowed out of its rows, its count and the lede, while the approvals read still names it", async () => {
    serve({ approvals: [card(1), card(2)] });
    const held = holdDecide({ id: 2, words: "allowing once", what: "Save a draft 2 in Gmail", at: NOON, post: () => new Promise<void>((resolve) => { answer = resolve; }), back: () => {} });
    expect(held).not.toBeNull();
    await open();
    expect(screen.getByText("One thing needs you.")).toBeTruthy();
    const rows = within(within(needs()).getByRole("list", { name: "Needs you" })).getAllByRole("listitem");
    expect(rows).toHaveLength(1);
    expect(rows[0]!.textContent).toContain("Save a draft 1 in Gmail");
    expect(within(needs()).queryByText(/Save a draft 2 in Gmail/)).toBeNull();
    expect(within(needs()).getByRole("heading", { name: /Needs you/ }).textContent, "the section's own count agrees with the lede").toContain("1");
  });

  it("lists a waiting card and a connector that needs its token, and counts both", async () => {
    serve({
      approvals: [card(1), card(2, { rule: "PLUGIN:install", plugin: "github", sentence: "Install GitHub" })],
      plugins: [plugin("home-assistant", "needs_secret"), plugin("filesystem", "installed"),
        { name: "google-workspace", title: "Google Workspace", state: "installed" }],
    });
    await open();
    expect(screen.getByText("Three things need you.")).toBeTruthy();
    const list = within(needs()).getByRole("list", { name: "Needs you" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    // newest card first, each saying it waits; an install card opens its own page
    expect(rows[0]!.textContent).toContain("Save a draft 1 in Gmail");
    expect(rows[0]!.textContent).toContain("Google Workspace · 1m ago");
    expect(rows[0]!.textContent).toMatch(/^G/);
    expect(within(rows[0]!).getByText("Waiting")).toBeTruthy();
    expect(within(rows[0]!).getByRole("link").getAttribute("href")).toBe("/approvals");
    expect(within(rows[1]!).getByRole("link").getAttribute("href")).toBe("/plugins/install/2");
    // a card whose plugin the list does not name keeps the slug it carries
    expect(rows[1]!.textContent).toContain("github · 2m ago");
    // the plugin missing its token is a row of its own, and the one that is installed is not
    expect(rows[2]!.textContent).toContain("home-assistant needs its token");
    expect(within(rows[2]!).getByText("Needs token")).toBeTruthy();
    expect(within(rows[2]!).getByRole("link").getAttribute("href")).toBe("/plugins/home-assistant");
    expect(within(needs()).queryByText(/filesystem/)).toBeNull();
    expect(within(needs()).getByText("3")).toBeTruthy();
  });

  it("shows three cards and sends the rest to Approvals, which counts them", async () => {
    serve({ approvals: [1, 2, 3, 4, 5].map((id) => card(id)) });
    await open();
    expect(within(needs()).getAllByRole("listitem")).toHaveLength(4);
    expect(within(needs()).getByRole("link", { name: /2 more in Approvals/ }).getAttribute("href")).toBe("/approvals");
    expect(screen.getByText("Five things need you.")).toBeTruthy();
  });

  it("draws a card's words as text a reader can trust, not as markup", async () => {
    serve({ approvals: [card(1, { sentence: "Send <b>this</b>‮" })] });
    await open();
    expect(needs().querySelector("b")).toBeNull();
    expect(needs().textContent).toContain("\\u202e");
  });
});

describe("a read that fails", () => {
  it.each([
    ["approvals", "Could not read what is waiting on you: approvals is down"],
    ["plugins", "Could not read your connectors: plugins is down"],
    ["ran", "Could not read today's tool calls: ran is down"],
    ["ledger", "Could not read today's spend: ledger is down"],
    ["levers", "Could not read the day's cap: levers is down"],
    ["changes", "Could not read today's memory changes: changes is down"],
    ["analyst", "Could not read the analyst's findings: analyst is down"],
  ])("%s says so, with a Retry, and does not claim that nothing needs you", async (name, said) => {
    serve({}, [name]);
    await open();
    expect(screen.getByText(said)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
    if (["approvals", "plugins"].includes(name)) expect(screen.queryByText("Nothing needs you.")).toBeNull();
    // the other sections still draw
    expect(screen.getByRole("textbox", { name: "Message" })).toBeTruthy();
  });

  it("keeps the rows of the read that worked beside the one that did not", async () => {
    serve({ approvals: [card(1)] }, ["plugins"]);
    await open();
    expect(within(needs()).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByText(/Could not read your connectors/)).toBeTruthy();
  });
});

describe("While you slept", () => {
  const RAN = new Date(2026, 10, 5, 2, 31).getTime();
  const finding = (id: number, over: Record<string, unknown> = {}) => ({
    id, rule: "unknown-principal", tier: "critical", source: "A", page: "sent", suggested_action: "Find what presented that identity.",
    what: "2 decision(s) were made for a principal no policy or schedule names: svc:ghost.", ...over,
  });
  const read = (findings: unknown[], finished = RAN) => ({ state: "done", run: { started_ms: finished - 60_000, finished_ms: finished }, findings });
  const slept = () => screen.queryByRole("region", { name: "While you slept" });

  it("draws the critical finding as a card: its title, when it ran and that it was pushed, its sentence, and the way to read it", async () => {
    serve({ analyst: read([finding(1)]) });
    await open();
    const card = within(slept()!).getByRole("article", { name: "Analyst: a decision came from an unknown source" });
    expect(card.textContent).toContain("2 decision(s) were made for a principal no policy or schedule names");
    expect(card.textContent).toMatch(/2:31.*pushed to your phone/);
    const see = within(card).getByRole("link", { name: "See finding" });
    expect(see.getAttribute("href")).toBe("/advanced/agents/analyst");
    expect(within(slept()!).getByRole("link", { name: "Tasks" }).getAttribute("href")).toBe("/tasks");
    expect(within(slept()!).getByRole("link", { name: "Tasks" }).className, "a 44px box on a phone, margins pulled in so the heading keeps its height").toMatch(/max-nav:min-h-11.*max-nav:-my-3/);
    expect(mocks.api).toHaveBeenCalledWith("/analyst/findings");
  });

  it("draws nothing when the night has no critical: warnings, notes and the model's own are read on the analyst's page", async () => {
    serve({ analyst: read([finding(1, { tier: "warning" }), finding(2, { tier: "note" }), finding(3, { source: "B" })]) });
    await open();
    expect(slept()).toBeNull();
    expect(screen.queryByText(/Analyst:/)).toBeNull();
  });

  it("draws nothing before the analyst has run, and nothing from a run that began before last night", async () => {
    serve({ analyst: { state: "none", run: null, findings: [] } });
    const first = await open();
    expect(slept()).toBeNull();
    first.unmount();
    serve({ analyst: read([finding(1)], NIGHT.from_ms - 60_000) });
    await open();
    expect(slept()).toBeNull();
  });

  it("says the older day on a run from yesterday evening, and how a push that did not go out ended", async () => {
    serve({ analyst: read([finding(1, { page: "unset" })], new Date(2026, 10, 4, 23, 30).getTime()) });
    const first = await open();
    expect(within(slept()!).getByRole("article").textContent).toMatch(/Yesterday.*not pushed, no phone address is set/);
    first.unmount();
    serve({ analyst: read([finding(1, { page: "failed: ntfy refused" })]) });
    await open();
    expect(within(slept()!).getByRole("article").textContent).toContain("the push failed");
  });

  it("claims no push for a page that was capped or a repeat, and leaves the time alone", async () => {
    serve({ analyst: read([finding(1, { page: "capped" })]) });
    await open();
    expect(within(slept()!).getByRole("article").textContent).not.toMatch(/push/);
  });

  it("shows the first critical, counts the rest, and an unknown rule still reads as a critical finding", async () => {
    serve({ analyst: read([finding(1, { rule: "something-new", what: "A new thing." }), finding(2), finding(3)]) });
    await open();
    const card = within(slept()!).getByRole("article", { name: "Analyst: a critical finding" });
    expect(card.textContent).toContain("A new thing.");
    expect(card.textContent).toContain("2 more");
    expect(within(card).getByRole("link", { name: "See findings" })).toBeTruthy();
  });

  it("draws a finding's words as text a reader can trust, not as markup, and a rule id that names an object property is no title", async () => {
    serve({ analyst: read([finding(1, { rule: "constructor", what: "A <b>box</b>\u202e crossed." })]) });
    await open();
    const card = within(slept()!).getByRole("article", { name: "Analyst: a critical finding" });
    expect(card.querySelector("p b")).toBeNull();
    expect(card.textContent).toContain("\\u202e");
  });
});

describe("what the night left: a task's words", () => {
  const JOB = (name: string, over: Record<string, unknown> = {}) => ({ name, authored: true, enabled: true, deliver: ["today"], ...over });
  const RUN = (trace: string, over: Record<string, unknown> = {}) => ({ trace_id: trace, status: "ok", started_ts: NOON - 3_600_000, ended_ts: NOON - 3_540_000,
    output: "3 replies to write, 1 clash tomorrow.", cost: 0.011, ...over });
  const brief = () => screen.queryByRole("article", { name: "Morning brief" });

  /** `outside` names the tasks whose run the server did not call the night's (made by hand, or outside the hours): the runs read still has it. */
  function serveJobs(jobs: unknown[], runs: Record<string, unknown>, outside: string[] = []) {
    const made = Object.entries(runs).filter(([job]) => !outside.includes(job)).map(([job, run]) => ({ job, trace_id: (run as { trace_id: string }).trace_id }));
    serve({ schedule: { jobs }, slept: { ...NIGHT, runs: made } });
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => path.startsWith("/runs?job=")
      ? Promise.resolve({ items: [runs[decodeURIComponent(new URL(`http://x${path}`).searchParams.get("job")!)]].filter(Boolean) }) : base(path));
  }

  it("draws the newest run of a task that delivers to Today as a card: its name, when it ran and what it cost, how it ended, what it said", async () => {
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("tr1") });
    await open();
    const card = brief()!;
    expect(card).toBeTruthy();
    expect(card.textContent).toContain("Task · ");
    expect(card.textContent).toContain("$0.01");
    expect(within(card).getByText("Finished")).toBeTruthy();
    expect(card.textContent).toContain("3 replies to write, 1 clash tomorrow.");
    expect(within(card).getByRole("link", { name: "Open" }).getAttribute("href")).toBe("/chat/run/tr1");
    expect(within(card).getByRole("link", { name: "Task" }).getAttribute("href")).toBe("/tasks/morning_brief");
    expect(mocks.api).toHaveBeenCalledWith("/runs?job=morning_brief&limit=50");
    expect(mocks.api.mock.calls.some(([path]) => String(path).startsWith("/today/slept?tz="))).toBe(true);
    expect(within(screen.getByRole("region", { name: "While you slept" })).getByRole("link", { name: "Tasks" }).getAttribute("href")).toBe("/tasks");
  });

  it("reads the night's run by its own trace when the task's newest runs have moved past it, so a busy task keeps its night card", async () => {
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("night") });
    const base = mocks.api.getMockImplementation()!;
    const busy = Array.from({ length: 50 }, (_, i) => RUN(`later-${i}`));
    mocks.api.mockImplementation((path: string) => path === "/runs/night"
      ? Promise.resolve({ trace_id: "night", status: "ok", started_ts: NOON - 3_600_000, ended_ts: NOON - 3_540_000, output: "Read from the run itself.", totals: { cost: 0.02 }, parked: { open: 0 } })
      : path.startsWith("/runs?job=") ? Promise.resolve({ items: busy }) : base(path));
    await open();
    const found = brief()!;
    expect(found, "the run is not among the 50 newest, and the card is still drawn").toBeTruthy();
    expect(found.textContent).toContain("Read from the run itself.");
    expect(found.textContent).toContain("$0.02");
    expect(within(found).getByRole("link", { name: "Open" }).getAttribute("href")).toBe("/chat/run/night");
  });

  it("leaves a task with no card when its night run is gone, and does not darken the night for the others", async () => {
    serveJobs([JOB("morning_brief"), JOB("later")], { morning_brief: RUN("gone"), later: RUN("b") });
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => path === "/runs/gone" ? Promise.reject(new ApiError(404, "no such run"))
      : path.startsWith("/runs?job=morning_brief") ? Promise.resolve({ items: [] }) : base(path));
    await open();
    expect(brief()).toBeNull();
    expect(screen.getByRole("article", { name: "Later" })).toBeTruthy();
  });

  it("fails that task's card alone when its run cannot be read for a reason that is not its being gone, and the others keep theirs", async () => {
    serveJobs([JOB("morning_brief"), JOB("later")], { morning_brief: RUN("night"), later: RUN("b") });
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => path === "/runs/night" ? Promise.reject(new ApiError(500, "boom")) : path.startsWith("/runs?job=morning_brief") ? Promise.resolve({ items: [] }) : base(path));
    await open();
    expect(brief()).toBeNull();
    const night = within(screen.getByRole("region", { name: "While you slept" }));
    expect(night.getByText(/could not read the latest run of morning_brief: boom/i), "the card that failed says so").toBeTruthy();
    expect(night.queryByText(/what your tasks said/i), "the section's own read did not fail").toBeNull();
    expect(screen.getByRole("article", { name: "Later" })).toBeTruthy();
  });

  it("leaves out a task that is off, one that delivers nowhere, a shipped job, one that has not run, and one whose run the server did not call the night's", async () => {
    serveJobs([JOB("morning_brief", { enabled: false }), JOB("quiet", { deliver: [] }), JOB("curate", { authored: false }), JOB("never"), JOB("by_hand")],
      { morning_brief: RUN("a"), quiet: RUN("b"), curate: RUN("c"), by_hand: RUN("d") }, ["by_hand"]);
    await open();
    expect(screen.queryByRole("region", { name: "While you slept" })).toBeNull();
  });

  it("a daytime run or a Run now is a result too: the section is Since you last looked, and While you slept only when every run was the night's", async () => {
    serve({ schedule: { jobs: [JOB("fun_fact"), JOB("morning_brief")] },
            slept: { ...NIGHT, runs: [{ job: "fun_fact", trace_id: "day", overnight: false }, { job: "morning_brief", trace_id: "night", overnight: true }] } });
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => path.startsWith("/runs?job=fun_fact") ? Promise.resolve({ items: [RUN("day")] })
      : path.startsWith("/runs?job=morning_brief") ? Promise.resolve({ items: [RUN("night")] }) : base(path));
    const first = await open();
    const since = within(screen.getByRole("region", { name: "Since you last looked" }));
    expect(since.getByRole("article", { name: "Fun fact" })).toBeTruthy();
    expect(since.getByRole("article", { name: "Morning brief" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "While you slept" })).toBeNull();
    first.unmount();
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("night") });
    await open();
    expect(screen.getByRole("region", { name: "While you slept" })).toBeTruthy();
  });

  it("says how a run ended: failed in the stop tag with what it said, waiting in amber", async () => {
    serveJobs([JOB("morning_brief"), JOB("later")], { morning_brief: RUN("a", { status: "failed", output: "site-backup unreachable" }), later: RUN("b", { status: "needs_approval" }) });
    await open();
    const failed = brief()!;
    expect(within(failed).getByText("Failed").className).toContain("text-stop");
    expect(failed.textContent).toContain("site-backup unreachable");
    expect(within(screen.getByRole("article", { name: "Later" })).getByText("Waiting for you").className).toContain("text-signal");
  });

  it("says a refused task in its lead sentence and offers the connector's tools, never the account with its settings", async () => {
    const said = "GitHub's tools fill this model's window, so nothing was sent.\n\nqwen2.5:7b-instruct holds 16,384 tokens. Tools offered take about 17,367, and GitHub is the biggest.\n\nqwen2.5:7b-instruct's window here is 16,384 tokens, and the tools offered this turn (about 17,367) with the 2,048 kept back for its answer already fill it, so no message could fit. Nothing was sent. Turn some of a connector's tools Off on its page, or raise `agent.local_window_tokens` (now 16,384) together with Ollama's own `OLLAMA_CONTEXT_LENGTH`, which has to be at least as large.";
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("task-leg:a", { status: "refused", output: said,
      refusal: { reason: "tools_fill_window", plugin: "github", model: "qwen2.5:7b-instruct", window: 16384, tools: 17367 } }) });
    await open();
    const card = brief()!;
    expect(within(card).getByText("Failed").className).toContain("text-stop");
    expect(within(card).getByText("GitHub's tools fill this model's window, so nothing was sent.")).toBeTruthy();
    expect(card.textContent).not.toMatch(/agent\.local_window_tokens|OLLAMA|17,367|`/);
    expect(within(card).getByRole("link", { name: "Open GitHub’s tools" }).getAttribute("href")).toBe("/plugins/github");
    expect(within(card).getByRole("link", { name: "See why" }).getAttribute("href")).toBe("/chat/run/task-leg%3Aa");
    expect(within(card).queryByRole("link", { name: "Open" })).toBeNull();
  });

  it("says all of a task held to this machine's guidance on its card, the way out in the second sentence too", async () => {
    const guide = "This task may only use a model on this machine. Pick one for it in Tasks, or let it use cloud models.";
    serveJobs([JOB("morning_brief", { last_status: "refused", last_code: "not_on_this_machine", last_reason: guide, last_trace_id: "task-leg:a" })], { morning_brief: RUN("task-leg:a", { status: "refused", output: guide }) });
    await open();
    expect(within(brief()!).getByText(guide)).toBeTruthy();
  });

  it("offers a refused task the chat's way out: the connector's write and send tools Off and the task run again, in one tap", async () => {
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("task-leg:a", { status: "refused", output: "GitHub's tools fill this model's window, so nothing was sent.",
      refusal: { reason: "tools_fill_window", plugin: "github", model: "qwen2.5:7b-instruct", window: 16384, tools: 17367 } }) });
    const base = mocks.api.getMockImplementation()!;
    const tools = [{ name: "get_me", direction: "read", posture: "allow" }, { name: "create_issue", direction: "write", posture: "ask" },
      { name: "add_comment", direction: "send", posture: "ask" }];
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: { direction?: string } }) => {
      if (path === "/plugins/github" && !init) return Promise.resolve({ name: "github", tools });
      if (init?.method === "PUT" && path === "/plugins/github/tools") {
        const moved = tools.filter((t) => t.direction === init.body?.direction);
        return Promise.resolve({ direction: init.body?.direction, tools: Object.fromEntries(moved.map((t) => [t.name, "off"])) });
      }
      if (init?.method === "POST") return Promise.resolve({ started: true });
      return base(path);
    });
    await open();

    fireEvent.click(await within(brief()!).findByRole("button", { name: /Turn off GitHub.s write and send tools/ }));

    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/schedule/jobs/morning_brief/run", { method: "POST" }));
    const puts = mocks.api.mock.calls.filter(([, init]) => init?.method === "PUT").map(([path, init]) => [path, init.body]);
    expect(puts).toEqual([["/plugins/github/tools", { direction: "write", posture: "off" }], ["/plugins/github/tools", { direction: "send", posture: "off" }]]);
    expect((await screen.findByTestId("task-ways-toast")).textContent).toMatch(/GitHub.s write and send tools are off.*Undo/);
  });

  it("says an old refusal that wrote no facts as the lead the guard writes now, with the way to its page and no connector link", async () => {
    const old = "qwen2.5:7b-instruct's window here is 16,384 tokens, and the tools offered this turn (about 17,095) with the 2,048 kept back for its answer already fill it, so no message could fit. Nothing was sent. Turn some of a connector's tools Off on its page, or raise `agent.local_window_tokens` (now 16,384) together with Ollama's own `OLLAMA_CONTEXT_LENGTH`, which has to be at least as large.";
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("task-leg:b", { status: "refused", output: old }) });
    await open();
    const card = brief()!;
    expect(card.textContent).toContain("The tools offered this turn fill this model's window, so nothing was sent.");
    expect(card.textContent).not.toMatch(/16,384|17,095|…/);
    expect(card.textContent).not.toMatch(/Turn some of a connector|agent\.local_window_tokens/);
    expect(within(card).queryByRole("link", { name: /tools$/ })).toBeNull();
    expect(within(card).getByRole("link", { name: "See why" })).toBeTruthy();
  });

  it("names a task that took a number the way the Tasks page does, as a second one and not as a word of its name", async () => {
    serveJobs([JOB("use_the_filesystem_write_2"), JOB("remind_me_in_2024")], { use_the_filesystem_write_2: RUN("a"), remind_me_in_2024: RUN("b") });
    await open();
    expect(screen.getByRole("article", { name: "Use the filesystem write (2)" })).toBeTruthy();
    expect(screen.getByRole("article", { name: "Remind me in 2024" })).toBeTruthy();
  });

  it("says that a run that said nothing said nothing, and cuts a long one at a word", async () => {
    serveJobs([JOB("morning_brief"), JOB("longone")], { morning_brief: RUN("a", { output: "" }), longone: RUN("b", { output: `${"word ".repeat(100)}end` }) });
    await open();
    expect(brief()!.textContent).toContain("It ran and said nothing.");
    const long = screen.getByRole("article", { name: "Longone" }).textContent!;
    expect(long).toContain("…");
    expect(long.length).toBeLessThan(420);
  });

  it("reads a task whose step is parked for the owner as waiting on the owner, not as running and having said nothing", async () => {
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("a", { status: "running", output: "1 step parked for you. It has not run.", parked_open: 1 }) });
    await open();
    const card = brief()!;
    expect(within(card).getByText("Waiting for you").className).toContain("text-signal");
    expect(card.textContent).toContain("1 step parked for you. It has not run.");
    expect(card.textContent).not.toMatch(/Running|ran and said nothing/);
  });

  it("still reads a running task with nothing parked as running", async () => {
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("a", { status: "running", output: "", parked_open: 0 }) });
    await open();
    expect(within(brief()!).getByText("Running")).toBeTruthy();
  });

  it("says a task's answer in plain words: its Markdown marks go, every line's words stay", async () => {
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("a", { output: "## Today\n\n- **Wren** lands at *9:40*\n- Reply to `Robin`" }) });
    await open();
    expect(brief()!.textContent).toContain("Today Wren lands at 9:40 Reply to Robin");
  });

  it("draws a task's words as text a reader can trust, not as markup", async () => {
    serveJobs([JOB("morning_brief")], { morning_brief: RUN("a", { output: "Send <b>this</b>‮ now" }) });
    await open();
    expect(brief()!.querySelector("p b")).toBeNull();
    expect(brief()!.textContent).toContain("\\u202e");
  });

  it("says that the read failed in the section's place, and draws nothing from the stale answer", async () => {
    serve({}, ["schedule"]);
    await open();
    expect(screen.getByText("Could not read what your tasks said: schedule is down")).toBeTruthy();
  });
});

describe("a run left paused by a Deny that could not carry it on", () => {
  const STUCK = { id: 74, trace_id: "t74", tool: "mcp__filesystem__write_file", kind: "plugin_tool", plugin: "filesystem", rule: "plugin-ask", requested_at: NOON - 3_600_000,
    decided_at: NOON - 3_000_000, decision: "denied", input_digest: "/mnt/docs/long.txt", session_id: "s1", sentence: "Writes /mnt/docs/long.txt — can't be undone." };

  it("is counted in the lede and the title, drawn as a Paused row that opens Approvals, as the badge counts it", async () => {
    serve({ paused: [STUCK] });
    await open();
    expect(screen.getByText("One thing needs you.")).toBeTruthy();
    const needs = screen.getByRole("region", { name: "Needs you" });
    const row = within(needs).getByRole("link", { name: /Paused/ });
    expect(row.getAttribute("href")).toBe("/approvals");
    expect(row.textContent).toContain("You denied this. The run is still paused until a second Deny closes it.");
    expect(within(needs).getByRole("heading", { level: 2 }).textContent).toContain("1");
  });

  it("adds to the cards that wait, and a read that failed counts none rather than breaking Today (CONTROL)", async () => {
    serve({ approvals: [card(1)], paused: [STUCK] });
    await open();
    expect(screen.getByText("Two things need you.")).toBeTruthy();
    cleanup();
    serve({ approvals: [card(1)], paused: [STUCK] }, ["paused"]);
    await open();
    expect(screen.getByText("One thing needs you.")).toBeTruthy();
  });
});

describe("spaces", () => {
  it("lists each installed space with what is in it and a link, and no tag while nothing in it needs a look", async () => {
    /* HOMELAB NAMES TWO PLUGINS AND HAS ONE: Grafana is on its list and not installed, and a plugin that is only named is not counted ("3 plugins" with two installed would be wrong). */
    serve({ plugins: [FILES, plugin("proxmox", "installed"), plugin("github", "installed")],
            spaces: [SPACE("homelab", "Homelab", { plugins: ["checked:proxmox", "checked:grafana"], chats: 3 }), SPACE("work", "Work", { plugins: ["checked:github"], chats: 1 })] });
    await open();
    const section = screen.getByRole("region", { name: "Spaces" });
    const rows = within(section).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]!.textContent).toContain("Homelab");
    expect(rows[0]!.textContent).toContain("1 connector · 3 chats");
    expect(rows[0]!.textContent).not.toContain("2 connectors");
    expect(rows[1]!.textContent).toContain("1 connector · 1 chat");
    expect(within(rows[0]!).getByRole("link").getAttribute("href")).toBe("/spaces/homelab");
    expect(within(section).getByRole("link", { name: "All spaces" }).getAttribute("href")).toBe("/spaces");
    expect(within(section).getByRole("link", { name: "All spaces" }).className).toMatch(/max-nav:min-h-11.*max-nav:-my-3/);
    expect(within(section).queryByText(/alert/)).toBeNull();
  });

  it("tags a space whose widgets could not be refreshed, and puts no tag on one whose blocks could not be read", async () => {
    serve({ spaces: [SPACE("homelab", "Homelab"), SPACE("work", "Work")],
            summary: [{ name: "homelab", summary: { widgets: 4, states: { ready: 1, stale: 1, failed: 1, off: 1 }, alerts: 2, says: null, unfed: [] } }, { name: "work", summary: null }] });
    await open();
    const [home, work] = within(screen.getByRole("region", { name: "Spaces" })).getAllByRole("listitem");
    expect(home!.textContent).toContain("2 alerts");
    expect(work!.textContent).not.toMatch(/alert/);
  });

  it("puts no tag on any space when the numbers could not be read at all: an unread space is not a quiet one", async () => {
    serve({ spaces: [SPACE("homelab", "Homelab")] }, ["summary"]);
    await open();
    const [home] = within(screen.getByRole("region", { name: "Spaces" })).getAllByRole("listitem");
    expect(home!.textContent).toContain("Homelab");
    expect(home!.textContent).not.toMatch(/alert/);
  });

  it("gives each space ONE status line: what its newest good read said in words (the server's), else its counts", async () => {
    const counted = { widgets: 1, states: { ready: 1 }, alerts: 0, unfed: [] };
    serve({ plugins: [FILES, plugin("github", "installed"), plugin("fs", "installed")],
            spaces: [SPACE("homelab", "Homelab", { plugins: ["checked:proxmox"], chats: 3 }), SPACE("work", "Work", { plugins: ["checked:github"], chats: 1 }), SPACE("mac", "Mac", { plugins: ["checked:fs"], chats: 2 })],
            summary: [{ name: "homelab", summary: { ...counted, says: "site-backup 94% full" } }, { name: "work", summary: { ...counted, says: null } }] });
    await open();
    const [home, work, mac] = within(screen.getByRole("region", { name: "Spaces" })).getAllByRole("listitem");
    expect(home!.textContent).toContain("site-backup 94% full");
    expect(home!.textContent).not.toMatch(/3 chats/);
    expect(work!.textContent).toContain("1 connector · 1 chat");              // an answer in fields has no sentence to quote
    expect(mac!.textContent).toContain("1 connector · 2 chats");
  });

  it("draws no section on a stack with a connector and no space, and says a failed read", async () => {
    serve();
    const first = await open();
    expect(screen.queryByRole("region", { name: "Spaces" })).toBeNull();
    first.unmount();
    serve({}, ["spaces"]);
    await open();
    expect(screen.getByText("Could not read your spaces: spaces is down")).toBeTruthy();
  });
});

describe("the quiet line", () => {
  const line = () => screen.getByRole("link", { name: "Activity" }).parentElement as HTMLElement;
  const MIDNIGHT = midnight(NOON);

  it("reads the gateway's audit since the owner's midnight and says no total of calls: that count held the product's own background reads, and sat beside a chat's 'Stayed here'", async () => {
    serve({ ran: { total: 1234, lines: [{ host: "api.github.com" }] } });
    await open();
    expect(screen.getByText("1 call went out today to api.github.com")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/1,234|tool calls?\b|your network/);
    expect(mocks.api).toHaveBeenCalledWith(`/audit?since=${MIDNIGHT}&decision=allow&limit=1000`);
    expect(screen.getByRole("link", { name: "Activity" }).getAttribute("href")).toBe("/activity");
  });

  it("says nothing of calls on a day that sent nothing off the machine, and the gateway's own note when it keeps no log", async () => {
    serve({ ran: { total: 526, lines: [{ host: "localhost" }] } });
    const first = await open();
    expect(line().textContent).toMatch(/^\$0\.00 spentActivity/);
    first.unmount();
    serve({ ran: { total: 0, note: "no gateway audit log on this instance" } });
    await open();
    expect(screen.getByText(/no gateway audit log on this instance/)).toBeTruthy();
    expect(line().textContent).not.toMatch(/went out/);
  });

  it("says how many of the calls reached a host off the network, by the rule Activity's host chip uses", async () => {
    const lines = [{ host: "api.github.com" }, { host: "www.googleapis.com:443" }, { host: "10.123.0.5" },
      { host: "ha.home.arpa" }, { host: "localhost" }, { host: " " }, { host: null }, {}, { host: "example.org" }];
    serve({ ran: { total: 58, lines, truncated: false } });
    await open();
    expect(screen.getByText("3 calls went out today (3 sites)")).toBeTruthy();
    // the sentence says what it cannot see: a call whose destination was not recorded is not counted
    expect(screen.getByText("3 calls went out today (3 sites)").getAttribute("title")).toMatch(/did not record is not counted/);
    expect(line().textContent).toMatch(/^3 calls went out today \(3 sites\) · \$0\.00 spent/);
  });

  it("says at least when the day had more calls than the route sent, and nothing when none counted left", async () => {
    serve({ ran: { total: 1500, lines: [{ host: "api.github.com" }], truncated: true } });
    const first = await open();
    expect(screen.getByText("1+ call went out today to api.github.com")).toBeTruthy();
    first.unmount();
    // none counted is not a claim that none left: the gateway records a host for a network tool only
    serve({ ran: { total: 9, lines: [{ host: "localhost" }, {}] } });
    await open();
    expect(line().textContent).toMatch(/^\$0\.00 spentActivity/);
    expect(screen.queryByText(/went out today/)).toBeNull();
  });

  it("reads as one sentence with no stray stop when a day with no calls has a spend", async () => {
    serve({ ran: { total: 0 }, ledger: { cost: 0.4 } });
    await open();
    expect(line().textContent).toMatch(/^\$0\.40 spentActivity/);
    expect(line().textContent).not.toMatch(/\.\s·/);
  });

  it("draws what today's calls cost with the product's one cost rule, from the log since midnight, and keeps the day's cap for the figure's hover", async () => {
    serve({ ledger: { cost: 0.0213 }, levers: { settings: [{ key: "caps.metered_budget_usd_per_day", value: 12.5 }] } });
    await open();
    expect(screen.getByText("$0.02 spent").getAttribute("title")).toBe("The day's limit is $12.50.");
    expect(mocks.api).toHaveBeenCalledWith(`/ledger?days=${sinceMidnight(NOON)}`);
    expect(sinceMidnight(NOON)).toBe("0.544444");
    expect(mocks.api).toHaveBeenCalledWith("/settings");
  });

  it("gives the spend alone when the cap is not among the settings, and when the settings read failed it names the cap, not the spend", async () => {
    serve({ ledger: { cost: 2 }, levers: { settings: [{ key: "assistant.name", value: "Assistant" }] } });
    const first = await open();
    expect(screen.getByText("$2.00 spent").getAttribute("title")).toBeNull();
    first.unmount();
    serve({ ledger: { cost: 2 } }, ["levers"]);
    await open();
    expect(screen.getByText("$2.00 spent")).toBeTruthy();
    expect(screen.getByText("Could not read the day's cap: levers is down")).toBeTruthy();
    expect(screen.queryByText(/today's spend/)).toBeNull();
  });

  it("counts the changes the feed lists since midnight, by whoever made them, by the database, and links to them", async () => {
    serve({ changes: { since: MIDNIGHT, changes: 4 } });
    await open();
    expect(screen.getByRole("link", { name: "4 memory changes" }).getAttribute("href")).toBe("/memory/changes");
    expect(screen.getByRole("link", { name: "4 memory changes" }).className).toMatch(/max-nav:min-h-11.*max-nav:-my-3/);
    expect(mocks.api).toHaveBeenCalledWith(`/memory/changes/summary?since=${MIDNIGHT}`);
  });

  it("says one change in the singular", async () => {
    serve({ changes: { since: MIDNIGHT, changes: 1 } });
    await open();
    expect(screen.getByRole("link", { name: "1 memory change" })).toBeTruthy();
  });

  it("keeps the way to the memory changes when their read failed, without a count", async () => {
    serve({}, ["changes"]);
    await open();
    expect(screen.getByRole("link", { name: "Memory changes" }).getAttribute("href")).toBe("/memory/changes");
    // the other figures still draw
    expect(line().textContent).toMatch(/\$0\.00 spent/);
  });

  it("does not leave the last answer on the line, looking current, when a later read of it fails", async () => {
    serve({ ran: { total: 58, lines: [{ host: "api.github.com" }] }, ledger: { cost: 0.4 }, changes: { since: MIDNIGHT, changes: 4 } });
    const view = await open();
    expect(line().textContent).toContain("1 call went out today to api.github.com · $0.40 spent");
    expect(screen.getByRole("link", { name: "4 memory changes" })).toBeTruthy();
    // the stream moves, and every one of the three reads is asked again and fails
    serve({}, ["ran", "ledger", "changes"]);
    mocks.revision = "2";
    view.rerender(
      <MemoryRouter initialEntries={["/today"]}>
        <Routes><Route path="/today" element={<Today />} /></Routes>
      </MemoryRouter>);
    await act(async () => {});
    expect(screen.getByText("Could not read today's tool calls: ran is down")).toBeTruthy();
    expect(screen.getByText("Could not read today's spend: ledger is down")).toBeTruthy();
    expect(screen.getByText("Could not read today's memory changes: changes is down")).toBeTruthy();
    const said = document.body.textContent ?? "";
    expect(said).not.toContain("1 thing left this machine");
    expect(said).not.toContain("$0.40");
    expect(screen.queryByRole("link", { name: "4 memory changes" })).toBeNull();
    expect(screen.getByRole("link", { name: "Memory changes" })).toBeTruthy();
  });
});

describe("the ask box", () => {
  const box = () => screen.getByRole("textbox", { name: "Message" });
  const send = () => screen.getByRole("button", { name: "Send" }) as HTMLButtonElement;

  it("sends nothing while it is empty or only spaces", async () => {
    serve();
    await open();
    expect(send().disabled).toBe(true);
    fireEvent.change(box(), { target: { value: "   " } });
    fireEvent.keyDown(box(), { key: "Enter" });
    expect(screen.queryByTestId("chat-screen")).toBeNull();
  });

  it("opens a new chat carrying the words when Enter is pressed, and clears the box", async () => {
    serve();
    await open();
    fireEvent.change(box(), { target: { value: "  what is on my plate?  " } });
    expect(send().disabled).toBe(false);
    fireEvent.keyDown(box(), { key: "Enter" });
    expect((await screen.findByTestId("chat-screen")).textContent).toBe(JSON.stringify({ send: "what is on my plate?" }));
  });

  it("keeps a new line on Shift+Enter, and sends on the Send button", async () => {
    serve();
    await open();
    fireEvent.change(box(), { target: { value: "one" } });
    fireEvent.keyDown(box(), { key: "Enter", shiftKey: true });
    expect(screen.queryByTestId("chat-screen")).toBeNull();
    fireEvent.click(send());
    expect((await screen.findByTestId("chat-screen")).textContent).toBe(JSON.stringify({ send: "one" }));
  });

  it("names the model that answers beside Send, and only Auto when the chain is not read", async () => {
    serve({ chain: { chain: [{ model: "custom/stub-large", available: true, answers_now: true, last_ok_ms: 1_760_000_000_000 }], answers_now: "custom/stub-large" } });
    const first = await open();
    expect(screen.getByRole("combobox", { name: "model" }).textContent).toBe("Auto · stub-large");
    first.unmount();
    serve({}, ["chain"]);
    await open();
    expect(screen.getByRole("combobox", { name: "model" }).textContent).toBe("Auto");
  });

  it("opens the model menu beside Send, and carries the model picked to the new chat with the words (Auto carries none)", async () => {
    serve({ models: { data: [{ id: "custom/stub-large", kind: "provider", provider: "custom", tags: [], available: true }] }, chain: { chain: [], answers_now: "custom/stub-large" } });
    await open();
    fireEvent.change(box(), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("combobox", { name: "model" }));
    expect((await screen.findByRole("link", { name: "Manage models…" })).getAttribute("href")).toBe("/models");
    fireEvent.click(screen.getByRole("option", { name: "custom/stub-large" }));
    fireEvent.click(send());
    expect((await screen.findByTestId("chat-screen")).textContent).toBe(JSON.stringify({ send: "hello", model: "custom/stub-large" }));
  });
});
