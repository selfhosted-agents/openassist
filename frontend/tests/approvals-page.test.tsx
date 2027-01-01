/* The Approvals page (`/approvals`): every card waiting on the owner from any source, cards with no conversation included, as a list
 * beside the card in front of you, with today's decisions below it. It draws the one approval card the thread draws, so a tap, a key and
 * the `always` confirm are the card's own; what this file holds is what the page adds: the list, J K and the card's Y T N (and the switch that turns them
 * off), the address's filters, and Decided today.
 *
 * The card's values are the agent container's to rewrite, so every one is drawn as text and a character that acts is written out. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
/** The `approvals` revision the page reads again on: a test moves it and renders again, the way the stream does. */
const rev = vi.hoisted(() => ({ n: 0 }));

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => String(rev.n),
}));

import { ApiError } from "../src/kernel/lib/api";
import { NeedsYouProvider } from "../src/kernel/lib/needsyou";
import { setSingleKeys } from "../src/kernel/lib/singlekeys";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import Approvals from "../src/surfaces/approvals/Approvals";
import { MISSING, PAGE, READ_MS, waitedAgo, waitingLine } from "../src/surfaces/approvals/words";

type Init = { method?: string; body?: Record<string, unknown> };
type Row = Record<string, unknown> & { id: number };

let next = 100;
/** A pending card in the shape `GET /approvals` serves it. Each call is a new id and trace: the card keeps what it was told in module state. */
function row(over: Record<string, unknown> = {}): Row {
  const id = next++;
  const tool = (over.tool as string | undefined) ?? "mcp__widgets__get_me";
  return {
    id, trace_id: `t-${id}`, span_id: `call-${id}`, ns: "work", tool, rule: "plugin-ask", reason: "an Ask tool holds for you",
    requested_at: 1_700_000_000_000 - id * 1000, input_digest: `call ${tool}`,
    preview: { kind: "tool_call", tool, action: `${tool}(login)\nlogin: octocat` }, risk: "contained", actionable: true,
    decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
    kind: "plugin_tool", plugin: "widgets", session_id: "s-chat", scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null,
    ...over,
  };
}
/** A decision taken a moment ago (today), in the shape `GET /approvals?state=history` serves it. */
const DONE = (id: number, over: Record<string, unknown> = {}) => ({
  ...row(), id, decided_at: Date.now() - (1000 - (id % 1000)) * 10, decision: "approved", decided_by: "token:owner", scope: "once", decided_via: "single", ...over,
});

type World = {
  pending: Row[];
  history: Row[];
  /** Cards the owner denied whose run is still paused (`GET /approvals?state=paused`). */
  paused: Row[];
  /** The cursor the next history page was asked with, and what each call asked. */
  asked: URLSearchParams[];
  failing: string | null;
  /** Only the decisions cannot be read. */
  failingHistory: string | null;
  answer: (id: number, body: Record<string, unknown>) => unknown;
  /** What `GET /plugins` serves: the connectors, for their titles and for the ones that wait on a token or a folder. */
  plugins: Record<string, unknown>[];
  decisions: { id: number; body: Record<string, unknown> }[];
};

function serve(over: Partial<World> = {}): World {
  const w: World = {
    pending: [], history: [], paused: [], asked: [], failing: null, failingHistory: null, decisions: [], plugins: [{ name: "widgets", title: "Widgets Pro" }],
    answer: (id) => ({ id, decision: "approved", resumed: false, status: "ok" }),
    ...over,
  };
  mocks.api.mockImplementation((path: string, init?: Init) => {
    const url = new URL(path, "http://x");
    if (url.pathname === "/approvals" && !init?.method && url.searchParams.get("state") === "paused") return Promise.resolve(w.paused);
    if (url.pathname === "/approvals" && !init?.method) {
      w.asked.push(url.searchParams);
      if (w.failing) return Promise.reject(new ApiError(503, w.failing));
      if (url.searchParams.get("state") === "history") {
        if (w.failingHistory) return Promise.reject(new ApiError(503, w.failingHistory));
        const limit = Number(url.searchParams.get("limit") ?? 100);
        const from = Number(url.searchParams.get("cursor") ?? 0);
        const items = w.history.slice(from, from + limit);
        const more = from + limit < w.history.length;
        return Promise.resolve({ items, total: w.history.length, limit, cursor: more ? String(from + limit) : null });
      }
      return Promise.resolve(w.pending.filter((r) => {
        const q = url.searchParams;
        return (!q.get("plugin") || r.plugin === q.get("plugin")) && (!q.get("kind") || r.kind === q.get("kind"))
          && (q.get("conversation") !== "none" || r.session_id === null);
      }));
    }
    if (url.pathname === "/plugins" && !init?.method) return Promise.resolve(w.plugins);
    const decide = /^\/approvals\/(\d+)\/decide$/.exec(url.pathname);
    if (decide && init?.method === "POST") {
      const id = Number(decide[1]);
      w.decisions.push({ id, body: init.body ?? {} });
      const out = w.answer(id, init.body ?? {});
      const landed = out && typeof out === "object" && (out as { decided?: boolean }).decided !== false;
      if (landed) w.pending = w.pending.filter((r) => r.id !== id);
      return out instanceof Promise ? out : Promise.resolve(out);
    }
    return Promise.resolve({});
  });
  return w;
}

function Where() {
  const at = useLocation();
  return <output data-testid="where">{at.pathname + at.search}</output>;
}

function open(at = "/approvals") {
  const tree = () => (
    <MemoryRouter initialEntries={[at]}>
      <Routes><Route path="/approvals" element={<><Approvals /><Where /></>} /></Routes>
    </MemoryRouter>);
  const shown = render(tree());
  /** The `approvals` revision moves: the page reads the queue again. */
  return { ...shown, moved: () => { rev.n += 1; shown.rerender(tree()); } };
}

const items = () => screen.queryAllByTestId("queue-item");
const option = (index: number) => within(items()[index]!).getByRole("option");
const cardOf = () => screen.getByTestId("approval-card");
const idOf = (index: number) => Number(items()[index]!.getAttribute("data-approval"));
const chosen = () => Number(items().find((li) => within(li).getByRole("option").getAttribute("aria-selected") === "true")?.getAttribute("data-approval"));
const decided = (w: World) => w.decisions.map((d) => d.id);
const lastAsked = (w: World) => w.asked[w.asked.length - 1]!;
const key = (k: string, over: Record<string, unknown> = {}, at: Element = document.body) => fireEvent.keyDown(at, { key: k, ...over });
const three = () => [row(), row(), row()];
/** A card put in front of you without your J, K or click, the first one on opening the page included, is held for `READ_MS`. A test that
 *  means to press a key on it reads it first: the clock moves on, and fake time keeps it from moving by itself. */
const read = (from = Date.now()) => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(from + 2 * READ_MS); return from + 2 * READ_MS; };

beforeEach(() => {
  mocks.api.mockReset();
  setSingleKeys(true);
  rev.n = 0;
});

afterEach(() => {
  vi.useRealTimers();
});

describe("loading, empty and failed", () => {
  it("draws two skeleton cards while the queue is read, and no card and no empty sentence", async () => {
    serve();
    mocks.api.mockImplementation((path: string) => (path.startsWith("/approvals?state=pending") ? new Promise(() => {}) : Promise.resolve({ items: [], total: 0, limit: 25, cursor: null })));
    open();
    await waitFor(() => expect(document.querySelectorAll(".skeleton").length).toBeGreaterThanOrEqual(2));
    expect(items().length).toBe(0);
    expect(screen.queryByText("Nothing waits on you.")).toBeNull();
    expect(screen.queryByText("All clear")).toBeNull();
  });

  it("says an empty queue in one line, the page is clear, and Decided today adds a second empty block to it", async () => {
    serve();
    open();
    expect(await screen.findByText("Nothing waits on you.")).toBeTruthy();
    expect(screen.getByText("All clear")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    // the decisions' own emptiness is one quiet line, never a second card
    expect(await screen.findByText("Nothing decided yet today.")).toBeTruthy();
    expect(screen.getByText("Nothing decided yet today.").closest(".card, .empty, [data-testid='empty']")).toBeNull();
  });

  it("says how many wait", async () => {
    serve({ pending: three() });
    open();
    expect(await screen.findByText("3 waiting on you")).toBeTruthy();
  });

  it("says why it could not be read, and Retry reads it again", async () => {
    const w = serve({ failing: "the approvals store is not readable" });
    open();
    expect(await screen.findByText("Could not read what needs you: the approvals store is not readable")).toBeTruthy();
    expect(screen.queryByText("Nothing waits on you.")).toBeNull();
    w.failing = null;
    w.pending = [row()];
    fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]!);
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.queryByText(/Could not read what needs you/)).toBeNull();
  });
});

describe("the queue", () => {
  it("lists every card newest first, with the newest in front of you and the conversation's turn one tap away", async () => {
    const older = row({ requested_at: 1_000 });
    const newer = row({ requested_at: 9_000, session_id: "s/other" });
    serve({ pending: [older, newer] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    expect(items().map((li) => li.getAttribute("data-approval"))).toEqual([String(newer.id), String(older.id)]);
    expect(chosen()).toBe(newer.id);
    expect(screen.getAllByTestId("approval-card").length).toBe(1);
    expect(within(screen.getByTestId("queue-detail")).getByRole("link", { name: /^Open the turn/ }).getAttribute("href")).toBe("/chat/s%2Fother");
  });

  it("does not draw the card in front of you twice on a phone: its row is hidden there, and with no other card the list is not drawn", async () => {
    const older = row({ requested_at: 1_000 });
    const newer = row({ requested_at: 9_000 });
    serve({ pending: [older, newer] });
    const view = open();
    await waitFor(() => expect(items().length).toBe(2));
    const classes = items().map((li) => [li.getAttribute("data-approval"), /max-nav:hidden/.test(li.className)]);
    expect(classes).toEqual([[String(newer.id), true], [String(older.id), false]]);
    expect(screen.getByRole("listbox", { name: "waiting for you" }).className).not.toContain("max-nav:hidden");
    view.unmount();
    serve({ pending: [row()] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.getByRole("listbox", { name: "waiting for you" }).className).toContain("max-nav:hidden");
  });

  it("calls the way to the chat Edit in chat on a held email, and Open the turn on any other card", async () => {
    const args = { to: "dana@example.com", subject: "Lease", body: "Hello" };
    const draft = row({ tool: "mcp__google-workspace__draft_gmail_message", plugin: "google-workspace", requested_at: 9_000,
      preview: { kind: "tool_call", tool: "mcp__google-workspace__draft_gmail_message", arguments: JSON.stringify(args),
        action: `draft_gmail_message(to, subject, body)\nto: ${args.to}\nsubject: ${args.subject}\nbody: ${args.body}` } });
    const plain = row({ requested_at: 1_000 });
    serve({ pending: [plain, draft] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    const detail = () => within(screen.getByTestId("queue-detail"));
    expect(detail().getByRole("link", { name: /^Edit in chat/ }).getAttribute("href")).toBe("/chat/s-chat");
    expect(detail().queryByRole("link", { name: /^Open the turn/ })).toBeNull();
    fireEvent.click(items()[1]!.querySelector("button")!);
    expect(detail().getByRole("link", { name: /^Open the turn/ })).toBeTruthy();
    expect(detail().queryByRole("link", { name: /^Edit in chat/ })).toBeNull();
  });

  it("puts a card in front of you when its entry is pressed, and its fingerprint is the one a tap sends", async () => {
    const cards = three();
    const w = serve({ pending: cards });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    fireEvent.click(option(2));
    // The card pressed, named before its decision lands: the queue is read again then and the entry leaves it.
    const pressed = idOf(2);
    expect(chosen()).toBe(pressed);
    await waitFor(() => expect(document.activeElement).toBe(cardOf()));
    fireEvent.click(within(screen.getByTestId("queue-detail")).getByRole("button", { name: /^Allow once/ }));
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]).toEqual({ id: pressed, body: { decision: "approve", scope: "once", content_sha256: String(pressed).padStart(64, "0") } });
  });

  it("lists a card with no conversation, says so, offers no turn to open, and decides it", async () => {
    const lone = row({ session_id: null, trace_id: null, kind: "task_run", plugin: null, tool: "nightly", scopes: ["once"], requested_at: 9_000 });
    const w = serve({ pending: [row({ requested_at: 1_000 }), lone] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    expect(within(items()[0]!).getByTestId("queue-meta").textContent).toContain("No conversation");
    expect(within(screen.getByTestId("queue-detail")).queryByRole("link", { name: /^Open the turn/ })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    await waitFor(() => expect(w.decisions).toEqual([{ id: lone.id, body: { decision: "approve", scope: "once", content_sha256: lone.content_sha256 } }]));
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.getByTestId("where").textContent).toBe("/approvals");
  });

  it("draws an install as its title and the way to its own page, with nothing to decide it by, and the other cards as they are", async () => {
    const install = row({ rule: "PLUGIN:install", kind: "plugin_install", plugin: "gadgets", tool: "plugin", session_id: null, scopes: ["once"],
      trace_id: "plugin-install:a-trace-the-agent-could-write", preview: { kind: "grant", tool: "plugin", action: "Install connector gadgets 1.0.0" }, requested_at: 9_000 });
    const w = serve({ pending: [install, row({ requested_at: 1_000 })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    const detail = screen.getByTestId("queue-detail");
    expect(within(detail).queryByTestId("approval-verbs")).toBeNull();
    expect(within(detail).queryAllByRole("button")).toEqual([]);
    expect(within(detail).getByTestId("approval-install").textContent).toBe("Install connector gadgets 1.0.0");
    // By the card's own id: the trace of a row is the agent container's to rewrite.
    expect(within(detail).getByRole("link", { name: /^Open the install card/ }).getAttribute("href")).toBe(`/plugins/install/${install.id}`);

    for (const k of ["y", "n", "t", "a", "d"]) { key(k); key(k, {}, within(detail).getByTestId("approval-card")); }
    expect(w.decisions).toEqual([]);
    // The keys press nothing on an install, so the page does not offer A or D while one is in front: only the way to move.
    const hint = () => screen.getByText("move").closest("p")!.textContent;
    expect(hint()).toBe("JK move");
    fireEvent.click(option(1));
    expect(within(screen.getByTestId("queue-detail")).getByTestId("approval-verbs")).toBeTruthy();
    expect(hint()).toBe("JK moveY allow onceN don't allow");
  });

  it("says the tool once: as the title where the server gave no sentence, beside the connector where it did", async () => {
    serve({ pending: [row({ requested_at: 2_000 }), row({ requested_at: 1_000, sentence: "Read your profile", tool: "mcp__widgets__get_profile" })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    expect(items()[0]!.textContent!.split("get_me").length - 1).toBe(1);
    const head = within(screen.getByTestId("queue-detail")).getByRole("heading", { level: 2 }).parentElement!;
    expect(head.textContent!.split("get_me").length - 1).toBe(1);
    expect(items()[1]!.textContent).toContain("Read your profile");
    expect(items()[1]!.textContent).toContain("get_profile");
    fireEvent.click(option(1));
    expect(within(screen.getByTestId("queue-detail")).getByRole("heading", { level: 2 }).textContent).toBe("Read your profile");
    expect(screen.getByTestId("queue-detail").textContent).toContain("Widgets Pro · get_profile");
  });

  it("names a connector by its title in the list, the card's header and the filter line, and by its slug where no title is read", async () => {
    serve({ pending: [row({ requested_at: 2_000 }), row({ requested_at: 1_000, plugin: "gadgets" })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    expect(items()[0]!.textContent).toContain("Widgets Pro");
    expect(items()[0]!.textContent).not.toContain("widgets ·");
    expect(items()[1]!.textContent).toContain("gadgets");
    expect(screen.getByTestId("queue-detail").textContent).toContain("Widgets Pro");
  });

  it("names the connector, the tool and where each card came from", async () => {
    serve({ pending: [row({ requested_at: 2_000, run_title: "Nightly backup" }), row({ requested_at: 1_000, plugin: null, kind: "task_run", tool: "nightly", session_id: null })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    expect(items()[0]!.textContent).toContain("Widgets Pro");
    expect(items()[0]!.textContent).toContain("get_me");
    expect(items()[0]!.textContent).not.toContain("mcp__");
    expect(within(items()[0]!).getByTestId("queue-meta").textContent).toContain("Nightly backup");
    expect(within(items()[1]!).getByTestId("queue-meta").textContent).toContain("No conversation");
  });

  it("tells two cards for one file apart: the background task's own and the chat's", async () => {
    // A task spawned from a chat and the chat's model itself raised the same write, 17 s apart.
    const write = { tool: "mcp__filesystem__write_file", plugin: "filesystem", kind: "plugin_tool", preview: { kind: "tool_call", tool: "mcp__filesystem__write_file", action: "/mnt/docs/child-note.txt\ncontent: child note" } };
    serve({ pending: [
      row({ ...write, requested_at: 2_000, run_title: null, parent_trace_id: null, session_id: "s-chat" }),
      row({ ...write, requested_at: 1_000, run_title: "Write child-note.txt", parent_trace_id: "t-parent", session_id: "s-chat" })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    const meta = items().map((item) => within(item).getByTestId("queue-meta").textContent);
    expect(meta[0]).toContain("In a chat");
    expect(meta[1]).toContain("Background · Write child-note.txt");
    expect(meta[0]).not.toContain("Background");
  });

  it("names the chat each card waits in, so the card just raised is told from one a chat left hours ago", async () => {
    serve({ pending: [
      row({ requested_at: 3_000, session_id: "s-new", chat_title: "clone itsdangerous and run its tests" }),
      row({ requested_at: 2_000, session_id: "s-old", chat_title: "Research task. Use 3 subagents in parallel: (1) the latest stable Python" }),
      row({ requested_at: 1_000, session_id: "s-unnamed", chat_title: null })] });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    const meta = items().map((item) => within(item).getByTestId("queue-meta").textContent ?? "");
    expect(meta[0]).toContain("In “clone itsdangerous and run its tests”");
    expect(meta[1]).toContain("In “Research task. Use 3 subagents in…”");
    expect(meta[2]).toContain("In a chat");
  });
});

describe("the words", () => {
  it("reads an age by the minute, never the second", () => {
    const now = 1_800_000_000_000;
    expect([0, 59_000, 60_000, 25 * 60_000 + 1_000, 61 * 60_000, 26 * 3_600_000, 3 * 86_400_000].map((ms) => waitedAgo(now - ms, now)))
      .toEqual(["just now", "just now", "1m ago", "25m ago", "1h ago", "1d ago", "3d ago"]);
    expect(waitedAgo(null)).toBe("—");
    expect(waitedAgo(now + 5_000, now)).toBe("just now");
  });

  it("counts what waits, and says N of M while the list is narrowed", () => {
    expect([waitingLine(0), waitingLine(3), waitingLine(1, 3), waitingLine(0, 3), waitingLine(0, 0)])
      .toEqual(["All clear", "3 waiting on you", "1 of 3 waiting on you", "0 of 3 waiting on you", "All clear"]);
    // The total is a separate read: stale at 0, or short, it is never fewer than the cards listed, and never says All clear over a card.
    expect([waitingLine(2, 0), waitingLine(2, 1), waitingLine(1, 1)]).toEqual(["2 waiting on you", "2 waiting on you", "1 waiting on you"]);
  });

  it("is drawn in the list without a second", async () => {
    serve({ pending: [row()] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    expect(within(items()[0]!).getByTestId("queue-meta").textContent).toMatch(/ · \d+d ago$/);
  });
});

describe("the address", () => {
  it("holds the filters a connector row's link carries, says so, and Show all lifts them", async () => {
    const w = serve({ pending: [row(), row({ plugin: "gadgets" })] });
    open("/approvals?plugin=widgets&kind=plugin_tool&conversation=none");
    await waitFor(() => expect(lastAsked(w).get("state")).toBe("pending"));
    expect(Object.fromEntries(w.asked.filter((q) => q.get("plugin")).at(-1)!)).toEqual({ state: "pending", plugin: "widgets", kind: "plugin_tool", conversation: "none" });
    expect(await screen.findByText(/^Only/)).toBeTruthy();
    expect(screen.getByText(/^Only/).textContent).toContain("Widgets Pro");
    expect(screen.getByText(/^Only/).textContent).toContain("a connector's tool call");
    expect(screen.getByText(/^Only/).textContent).toContain("no conversation");

    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/approvals"));
    await waitFor(() => expect(items().length).toBe(2));
    expect(screen.queryByText(/^Only/)).toBeNull();
  });

  it("counts every card that waits while a filter narrows the list: N of M", async () => {
    serve({ pending: [row(), row({ plugin: "gadgets" }), row({ plugin: "gadgets" })] });
    open("/approvals?plugin=widgets");
    expect(await screen.findByText("1 of 3 waiting on you")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(await screen.findByText("3 waiting on you")).toBeTruthy();
  });

  it("draws Allow once in the action colour: amber is the waiting, not the verb that ends it", async () => {
    serve({ pending: [row()] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    const once = screen.getByRole("button", { name: /^Allow once/ }).getAttribute("class")!.split(/\s+/);
    expect(once).toEqual(expect.arrayContaining(["bg-brand", "text-brand-ink"]));
    expect(once).not.toContain("bg-signal");
  });

  it("names a decided call by its short tool name too", async () => {
    serve({ history: [DONE(802)] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(1));
    const text = screen.getAllByTestId("history-row")[0]!.textContent!;
    expect(text).toContain("Widgets Pro");
    expect(text).not.toContain("mcp__");
  });

  it("files a cancelled install as Cancelled and neutral, and a denied tool call stays Denied and red", async () => {
    const install = DONE(803, { decision: "denied", scope: null, rule: "PLUGIN:install", kind: "plugin_install", tool: "plugin", plugin: "google-workspace" });
    serve({ history: [install, DONE(804, { decision: "denied", scope: null })] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(2));
    const [cancelled, denied] = screen.getAllByTestId("history-row");
    expect(within(cancelled!).getByText("Cancelled")).toBeTruthy();
    expect(within(cancelled!).queryByText("Denied")).toBeNull();
    expect(within(denied!).getByText("Denied")).toBeTruthy();
    expect(within(cancelled!).getByText("Cancelled").className).not.toMatch(/stop/);
    expect(within(denied!).getByText("Denied").className).toMatch(/stop/);
  });

  it("titles a decided shell command by the command, where the server could only give the rule's own explanation", async () => {
    const RULE = "It wants to write a file outside its own space. Nothing out there is deleted or moved — this is one file, at the path shown, for this run only.";
    const outside = DONE(805, { decision: "denied", scope: null, tool: "bash", plugin: null, kind: "other", rule: "path-outside-namespace-needs-grant", plain: RULE, sentence: RULE, input_digest: "bash(command)",
      preview: { kind: "tool_call", tool: "bash", action: "echo hi > /srv/elsewhere/a.txt" } });
    const named = DONE(806, { decision: "denied", scope: null, tool: "bash", plugin: null, kind: "other", rule: "irreversible-needs-approval", plain: "x", sentence: "Runs rm -rf /workspace/old — can't be undone." });
    serve({ history: [outside, named] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(2));
    const [first, second] = screen.getAllByTestId("history-row");
    expect(first!.textContent).toContain("Runs echo hi > /srv/elsewhere/a.txt");
    expect(first!.textContent).not.toContain("Nothing out there is deleted");
    expect(second!.textContent).toContain("Runs rm -rf /workspace/old — can't be undone.");
  });

  it("shows the call itself under a decided row the rule's reason titles, never a pointer to an address nobody sees", async () => {
    const url = "https://pages.example.net/read?topic=ferns";
    const WHY = "This chat has read something from outside, and this address is none you typed in this chat, so the fetch waits for you.";
    const fetched = DONE(809, { decision: "denied", scope: null, tool: "web_fetch", plugin: null, kind: "other", rule: "fetch-url-not-issued",
      plain: WHY, sentence: WHY, input_digest: url,
      preview: { kind: "tool_call", tool: "web_fetch", action: url } });
    serve({ history: [fetched, DONE(810)] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(2));
    const [page, plugin] = screen.getAllByTestId("history-row");
    expect(within(page!).getByTestId("history-call").textContent).toBe(url);
    expect(within(plugin!).getByTestId("history-call").textContent, "past the gateway's tool(keys) opener").toBe("login: octocat");
  });

  it("says no reach of a decided task card: turning a task on is not a call allowed once", async () => {
    const turnedOn = DONE(807, { tool: "task", plugin: null, kind: "task_create", rule: "TASK:create", task: "refresh_cache", sentence: "Turn on the task", plain: "Turn on the task" });
    serve({ history: [turnedOn, DONE(808)] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(2));
    const [task, call] = screen.getAllByTestId("history-row");
    expect(task!.textContent).not.toContain("once");
    expect(call!.textContent).toContain("· once");
  });

  it("narrows the decisions too", async () => {
    const w = serve({ history: [DONE(801)] });
    open("/approvals?plugin=widgets");
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(1));
    expect(w.asked.some((q) => q.get("state") === "history" && q.get("plugin") === "widgets")).toBe(true);
    await waitFor(() => expect(screen.getAllByTestId("history-row")[0]!.textContent).toContain("Widgets Pro"));
  });

  it("ignores a kind the queue does not have, which the server would refuse, a name from the object's own chain included", async () => {
    for (const kind of ["everything", "constructor", "__proto__", "toString", "hasOwnProperty"]) {
      cleanup();
      const w = serve({ pending: [row()] });
      open(`/approvals?kind=${kind}&conversation=sometimes`);
      await waitFor(() => expect(items().length).toBe(1));
      expect(Object.fromEntries(w.asked.find((q) => q.get("state") === "pending")!), kind).toEqual({ state: "pending" });
      expect(screen.queryByText(/^Only/)).toBeNull();
    }
  });

  it("says that the filter did it when nothing matches, and clears itself", async () => {
    const w = serve({ pending: [row()] });
    open("/approvals?plugin=gadgets");
    expect(await screen.findByText("Nothing matches that.")).toBeTruthy();
    expect(screen.queryByText("Nothing waits on you.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "clear the filter" }));
    await waitFor(() => expect(items().length).toBe(1));
    expect(w.asked.filter((q) => q.get("state") === "pending").at(-1)!.get("plugin")).toBeNull();
    expect(screen.getByTestId("where").textContent).toBe("/approvals");
  });
});

describe("decided today", () => {
  const OLD = 1_700_000_100_000;

  it("lists the decisions of today, newest first, behind a cursor while every one on the page is from today", async () => {
    const w = serve({ history: Array.from({ length: PAGE + 5 }, (_, i) => DONE(900 - i, { sentence: `it did thing ${i}` })) });
    open();
    await waitFor(() => expect(screen.queryAllByTestId("history-row").length).toBe(PAGE));
    expect(screen.getByRole("heading", { name: /^Decided today/ })).toBeTruthy();
    const first = Object.fromEntries(w.asked.find((q) => q.get("state") === "history")!);
    expect(first).toMatchObject({ state: "history", limit: String(PAGE) });
    expect(first.cursor).toBeUndefined();

    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(PAGE + 5));
    expect(lastAsked(w).get("cursor")).toBe(String(PAGE));
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
    expect(new Set(screen.getAllByTestId("history-row").map((r) => r.getAttribute("data-approval"))).size).toBe(PAGE + 5);
  });

  it("tags an approval in the neutral plate (`here` means stayed on your machine) and a denial or an expiry in the stop hue", async () => {
    serve({ history: [DONE(801), DONE(803, { decision: "denied", scope: null }), DONE(804, { decision: "expired", decided_via: "expired", scope: null })] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(3));
    const tag = (id: number) => screen.getAllByTestId("history-row").find((r) => r.getAttribute("data-approval") === String(id))!.querySelector(".badge")!.className;
    expect(tag(801)).toContain("badge-solid");
    expect(tag(801)).not.toContain("badge-here");
    expect(tag(803)).toContain("badge-stop");
    expect(tag(804)).toContain("badge-stop");
  });

  it("leaves an earlier day out, and offers nothing further back once the page holds one", async () => {
    serve({ history: [DONE(801), DONE(802, { decided_at: OLD }), ...Array.from({ length: PAGE }, (_, i) => DONE(700 - i, { decided_at: OLD }))] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(1));
    expect(screen.getAllByTestId("history-row")[0]!.getAttribute("data-approval")).toBe("801");
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("says what became of each in the prototype's tag, and how far an approval reached after the tool", async () => {
    serve({ history: [DONE(801), DONE(802, { scope: "always" }), DONE(803, { decision: "denied", scope: null }),
      DONE(804, { decision: "expired", decided_via: "expired", scope: null }), DONE(805, { scope: "run" }),
      DONE(806, { scope: "mark" })] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(6));
    const rowOf = (id: number) => screen.getAllByTestId("history-row").find((r) => r.getAttribute("data-approval") === String(id))!;
    expect(rowOf(801).textContent).toMatch(/Approved/);
    expect(rowOf(801).textContent).toMatch(/· once/);
    expect(rowOf(802).textContent).toMatch(/· set to Allow/);
    expect(rowOf(805).textContent).toMatch(/· for this task/);
    // A private-data card's Allow for this task signs `mark`: the record says the button's word, not "once".
    expect(rowOf(806).textContent).toMatch(/· for this task/);
    expect(rowOf(806).textContent).not.toMatch(/once/);
    expect(rowOf(803).textContent).toMatch(/Denied/);
    expect(rowOf(803).textContent).not.toMatch(/once|for this task/);
    expect(rowOf(804).textContent).toMatch(/Expired/);
  });

  it("titles a decided install by what it asked, never by the word connector its tool column holds", async () => {
    serve({ history: [DONE(810, { kind: "plugin_install", tool: "plugin", plugin: "filesystem", sentence: null, rule: "PLUGIN:install" }),
      DONE(811, { kind: "task_run", tool: "task", plugin: null, sentence: null, run_title: "Nightly backup check" })] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(2));
    const rows = screen.getAllByTestId("history-row");
    const install = rows.find((r) => r.getAttribute("data-approval") === "810")!;
    expect(install.querySelector("p")!.textContent).toBe("Install filesystem");
    expect(install.textContent).not.toMatch(/\bplugin\b/);
    expect(rows.find((r) => r.getAttribute("data-approval") === "811")!.querySelector("p")!.textContent).toBe("Start Nightly backup check");
  });

  it("shows an install in words only: its record is a job's JSON, and the row never draws it", async () => {
    const job = '{"job":"7f3a9c","source":"checked:filesystem","sha":"0123abcd"}';
    serve({ history: [DONE(812, { kind: "plugin_install", tool: "plugin", plugin: "filesystem", sentence: null, rule: "PLUGIN:install", preview: null, input_digest: job })] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(1));
    const install = screen.getByTestId("history-row");
    expect(install.querySelector("p")!.textContent).toBe("Install filesystem");
    expect(within(install).queryByTestId("history-call")).toBeNull();
    expect(install.textContent).not.toMatch(/\{|"job"|checked:|0123abcd/);
  });

  it("links the heading to every permission the owner has given", async () => {
    serve({ history: [DONE(801)] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(1));
    expect(screen.getByRole("link", { name: "Approved permissions" }).getAttribute("href")).toBe("/activity/permissions");
  });

  it("says what is true when nothing was decided today, and why when it could not be read", async () => {
    const w = serve({ failingHistory: "the record is not readable" });
    open();
    expect(await screen.findByText("Could not read your decisions: the record is not readable")).toBeTruthy();
    w.failingHistory = null;
    fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]!);
    expect(await screen.findByText("Nothing decided yet today.")).toBeTruthy();
  });
});

describe("a connector that waits on you is a row of the body, so the line over the page and the page say the same", () => {
  const waits = () => [
    { name: "widgets", title: "Widgets Pro", state: "needs_secret" },
    { name: "filesystem", title: "Filesystem", state: "ready", needs_folder: true },
    { name: "gadgets", title: "Gadgets", state: "ready" },
  ];

  it("lists each one with what it waits for and where to give it, and no empty-queue sentence over them", async () => {
    serve({ plugins: waits() });
    open();
    await waitFor(() => expect(screen.getAllByTestId("missing-row").length).toBe(2));
    const [token, folder] = screen.getAllByTestId("missing-row");
    expect(token!.textContent).toContain("Widgets Pro");
    expect(token!.textContent).toContain(MISSING.token);
    expect(within(token!).getByRole("link", { name: MISSING.open }).getAttribute("href")).toBe("/plugins/widgets");
    expect(folder!.textContent).toContain("Filesystem");
    expect(folder!.textContent).toContain(MISSING.folder);
    expect(within(folder!).getByRole("link", { name: MISSING.open }).getAttribute("href")).toBe("/plugins/filesystem?pick=folder");
    expect(screen.queryByText("Nothing waits on you.")).toBeNull();
    expect(screen.queryByText("Gadgets")).toBeNull();
  });

  it("says their number over them, never All clear", async () => {
    serve({ plugins: waits() });
    open();
    expect(await screen.findByText("2 waiting on you")).toBeTruthy();
    expect(screen.queryByText("All clear")).toBeNull();
  });

  it("does not say nothing waits under a number that says something does, when the list of it could not be read", async () => {
    serve();
    const was = mocks.api.getMockImplementation()!;
    /* The page reads the connectors before the shell's number does (a child's effects run first): its own read fails and the number's answers. */
    let reads = 0;
    mocks.api.mockImplementation((path: string, init?: Init) => {
      if (path !== "/plugins") return path === "/waiting/plans" ? Promise.resolve([]) : was(path, init);
      reads += 1;
      return reads <= 2 ? Promise.reject(new ApiError(503, "the connectors could not be read")) : Promise.resolve(waits());
    });
    render(<MemoryRouter initialEntries={["/approvals"]}><NeedsYouProvider><Approvals /></NeedsYouProvider></MemoryRouter>);
    expect(await screen.findByText("2 waiting on you")).toBeTruthy();
    expect(screen.queryByText("Nothing waits on you.")).toBeNull();
  });

  it("counts a connector that waits on a token once, and draws nothing when none waits", async () => {
    serve({ plugins: [{ name: "widgets", title: "Widgets Pro", state: "needs_secret", needs_folder: true }] });
    open();
    await waitFor(() => expect(screen.getAllByTestId("missing-row").length).toBe(1));
    expect(screen.getByTestId("missing-row").textContent).toContain(MISSING.token);
    cleanup();
    serve({ plugins: [{ name: "widgets", title: "Widgets Pro", state: "ready" }] });
    open();
    expect(await screen.findByText("Nothing waits on you.")).toBeTruthy();
    expect(screen.queryByTestId("missing-row")).toBeNull();
  });

  it("draws none on a page narrowed to a connector, which is a list of its cards", async () => {
    serve({ plugins: waits(), pending: [row()] });
    open("/approvals?plugin=widgets");
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.queryByTestId("missing-row")).toBeNull();
  });
});

describe("the keys", () => {
  it("J and K move the card in front of you, and focus goes to it; at either end they stay", async () => {
    serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    const [a, b, c] = [idOf(0), idOf(1), idOf(2)];
    expect(chosen()).toBe(a);
    key("k");
    expect(chosen()).toBe(a);
    key("j");
    expect(chosen()).toBe(b);
    await waitFor(() => expect(document.activeElement).toBe(cardOf()));
    key("J");
    key("j");
    expect(chosen()).toBe(c);
    key("k");
    expect(chosen()).toBe(b);
  });

  it("Y allows the card in front of you once, with no focus in it, bound to that card's own fingerprint; N denies", async () => {
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    key("j");
    const second = idOf(1);
    document.body.focus();
    (document.activeElement as HTMLElement | null)?.blur();
    key("y");
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]).toEqual({ id: second, body: { decision: "approve", scope: "once", content_sha256: String(second).padStart(64, "0") } });

    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.now() + READ_MS + 1);
    const third = chosen();
    key("n");
    await waitFor(() => expect(w.decisions.length).toBe(2));
    expect(w.decisions[1]).toEqual({ id: third, body: { decision: "deny", content_sha256: String(third).padStart(64, "0") } });
  });

  it("Y pressed in the card itself decides it once, not twice", async () => {
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    read();
    cardOf().focus();
    key("y", {}, cardOf());
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(decided(w).length).toBe(1);
  });

  it("T presses Allow for this task where the card has one, and does nothing where it has none", async () => {
    const w = serve({ pending: [row({ requested_at: 2_000, scopes: ["once"] }), row({ requested_at: 1_000 })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    read();
    key("t");
    expect(w.decisions).toEqual([]);
    key("j");
    key("t");
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]!.body).toMatchObject({ decision: "approve", scope: "run" });
  });

  it("do nothing on a key held down, a key with a modifier, a key typed in a field, or while a sheet is open", async () => {
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    key("y", { repeat: true });
    key("j", { repeat: true });
    for (const mod of ["ctrlKey", "metaKey", "altKey"]) { key("y", { [mod]: true }); key("j", { [mod]: true }); }
    const field = document.createElement("input");
    document.body.appendChild(field);
    field.focus();
    key("y", {}, field);
    key("j", {}, field);
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    document.body.appendChild(dialog);
    key("y");
    key("j");
    expect(w.decisions).toEqual([]);
    expect(chosen()).toBe(idOf(0));
    field.remove();
    dialog.remove();
  });

  it("cannot approve a card whose text is not its action, and can still deny it", async () => {
    const w = serve({ pending: [row({ preview_verified: false })] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    read();
    key("y");
    expect(w.decisions).toEqual([]);
    key("n");
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]!.body.decision).toBe("deny");
  });

  it("decides a card once, and puts the next in front of you, where a key lands once it has been read", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(1_800_000_000_000);
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    const [a, b] = [idOf(0), idOf(1)];
    const opened = read(1_800_000_000_000);
    key("y");
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(decided(w)).toEqual([a]);
    await waitFor(() => expect(chosen()).toBe(b));
    await waitFor(() => expect(document.activeElement).toBe(cardOf()));
    await waitFor(() => expect(items().length).toBe(2));
    vi.setSystemTime(opened + READ_MS + 1);
    key("n");
    await waitFor(() => expect(w.decisions.length).toBe(2));
    expect(decided(w)).toEqual([a, b]);
  });

  it("decides exactly one card on Y, Y in quick succession: the card that arrived has not been read", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(1_800_000_000_000);
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    const second = idOf(1);
    const t0 = read(1_800_000_000_000);
    key("y");
    await waitFor(() => expect(chosen()).toBe(second));
    // The second press lands on the card that arrived under the hand, at once, as a second press and not a repeat.
    for (const k of ["y", "n", "t"]) key(k);
    vi.setSystemTime(t0 + READ_MS - 1);
    key("y");
    key("y", {}, cardOf());
    expect(w.decisions.length).toBe(1);
    // Never on a held key, read or not.
    vi.setSystemTime(t0 + 10 * READ_MS);
    key("y", { repeat: true });
    expect(w.decisions.length).toBe(1);
    // Once it has been read, a press is a decision.
    key("y");
    await waitFor(() => expect(w.decisions.length).toBe(2));
  });

  it("takes a fresh action on the next card as the owner having read it: Tab, an arrow key or a click", async () => {
    for (const fresh of [() => key("Tab"), () => key("ArrowDown"), () => fireEvent.pointerDown(screen.getByTestId("queue-detail"))]) {
      cleanup();
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(1_800_000_000_000);
      const w = serve({ pending: three() });
      open();
      await waitFor(() => expect(items().length).toBe(3));
      const second = idOf(1);
      read(1_800_000_000_000);
      key("y");
      await waitFor(() => expect(chosen()).toBe(second));
      key("y");
      expect(w.decisions.length).toBe(1);
      fresh();
      key("y");
      await waitFor(() => expect(w.decisions.length).toBe(2));
    }
  });
});

describe("the card in front of you is pinned, and held when it is not your pick", () => {
  const newer = () => row({ requested_at: 2_000_000_000_000, tool: "mcp__widgets__arrived" });

  it("is held for a moment when the page opens, and decided once it has been read", async () => {
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    key("y");
    key("n");
    expect(w.decisions).toEqual([]);
    read();
    key("y");
    await waitFor(() => expect(w.decisions.length).toBe(1));
  });

  it("is not taken from you by a card that arrives: the new card is listed, and Y decides the one you were reading", async () => {
    const cards = three();
    const w = serve({ pending: cards });
    const page = open();
    await waitFor(() => expect(items().length).toBe(3));
    key("j");
    const reading = chosen();
    expect(reading).toBe(idOf(1));
    const arrival = newer();
    w.pending = [...w.pending, arrival];
    page.moved();
    await waitFor(() => expect(items().length).toBe(4));
    expect(idOf(0)).toBe(arrival.id);
    expect(chosen()).toBe(reading);
    expect(screen.getByTestId("queue-detail").getAttribute("data-approval")).toBe(String(reading));
    key("y");
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]!.id).toBe(reading);
    expect(w.decisions[0]!.body.content_sha256).toBe(String(reading).padStart(64, "0"));
  });

  it("puts the next card in front of you, held, when the one you were on leaves the queue", async () => {
    const w = serve({ pending: three() });
    const page = open();
    await waitFor(() => expect(items().length).toBe(3));
    key("j");
    const [gone, next] = [idOf(1), idOf(2)];
    expect(chosen()).toBe(gone);
    w.pending = w.pending.filter((r) => r.id !== gone);
    page.moved();
    await waitFor(() => expect(items().length).toBe(2));
    expect(chosen()).toBe(next);
    expect(screen.getByTestId("queue-detail").getAttribute("data-approval")).toBe(String(next));
    // The next card is not the one the owner chose: the key lands on it only once it has been read.
    key("y");
    key("n");
    expect(w.decisions).toEqual([]);
    read();
    key("n");
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]!.id).toBe(next);
  });

  it("is the last card's neighbour before it, when the card you were on was the last", async () => {
    const w = serve({ pending: three() });
    const page = open();
    await waitFor(() => expect(items().length).toBe(3));
    key("j");
    key("j");
    const [gone, before] = [idOf(2), idOf(1)];
    expect(chosen()).toBe(gone);
    w.pending = w.pending.filter((r) => r.id !== gone);
    page.moved();
    await waitFor(() => expect(items().length).toBe(2));
    expect(chosen()).toBe(before);
  });

  it("is held when the first card arrives in an empty queue, and not the newest of a later arrival", async () => {
    const w = serve();
    const page = open();
    expect(await screen.findByText("Nothing waits on you.")).toBeTruthy();
    w.pending = [row()];
    page.moved();
    await waitFor(() => expect(items().length).toBe(1));
    key("y");
    expect(w.decisions).toEqual([]);
    read();
    key("y");
    await waitFor(() => expect(w.decisions.length).toBe(1));
  });

  it("stays on your card when a read fails and is made again, and holds it", async () => {
    const w = serve({ pending: three() });
    const page = open();
    await waitFor(() => expect(items().length).toBe(3));
    key("j");
    const reading = chosen();
    w.failing = "the approvals store is not readable";
    page.moved();
    expect(await screen.findByText(/Could not read what needs you/)).toBeTruthy();
    expect(items().length).toBe(0);
    w.failing = null;
    fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]!);
    await waitFor(() => expect(items().length).toBe(3));
    expect(chosen()).toBe(reading);
    key("y");
    expect(w.decisions).toEqual([]);
    read();
    key("y");
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]!.id).toBe(reading);
  });
});

describe("a single key is a plain lowercase press", () => {
  it("is not Shift, not Caps Lock, not a composition: none of them decides or moves", async () => {
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    read();
    for (const over of [{ shiftKey: true }, { modifierCapsLock: true }, { isComposing: true }]) {
      for (const k of ["y", "n", "t", "j", "k"]) { key(k, over); key(k, over, cardOf()); }
    }
    // A capital that carries no Shift or Caps Lock flag is not a press a keyboard makes, and the page takes only the lowercase one.
    for (const k of ["Y", "N", "T", "J", "K"]) key(k);
    expect(w.decisions).toEqual([]);
    expect(chosen()).toBe(idOf(0));
  });
});

describe("the single-key switch", () => {
  it("off, no letter does anything: J K A D, and the card's own Y T N, and no keycap is drawn", async () => {
    setSingleKeys(false);
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    for (const k of ["j", "k", "a", "d", "t", "y", "n", "J", "A", "D"]) { key(k); key(k, {}, cardOf()); }
    expect(w.decisions).toEqual([]);
    expect(chosen()).toBe(idOf(0));
    expect(screen.getByTestId("approval-verbs").textContent).toBe("Allow onceAllow for this taskDon't allowMore");
  });

  it("off, the buttons still decide, and the hint of keys is not drawn", async () => {
    setSingleKeys(false);
    const w = serve({ pending: [row()] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.queryByText("move")).toBeNull();
    expect(document.querySelector("kbd")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    await waitFor(() => expect(w.decisions.length).toBe(1));
  });

  it("on, the hint and the keycaps are drawn: Y, T and N, the keys the same card answers to in the chat", async () => {
    serve({ pending: [row()] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.getByTestId("approval-verbs").textContent).toBe("Allow once YAllow for this task TDon't allow NMore");
    expect(screen.getByTestId("queue-keys").textContent).toBe("JK moveY allow onceN don't allow");
    expect(screen.getByText("move")).toBeTruthy();
  });

  it("is switched while the page is open: the keys follow it", async () => {
    const w = serve({ pending: three() });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    act(() => setSingleKeys(false));
    key("j");
    expect(chosen()).toBe(idOf(0));
    act(() => setSingleKeys(true));
    key("j");
    expect(chosen()).toBe(idOf(1));
    expect(w.decisions).toEqual([]);
  });
});

describe("the verbs a card lists", () => {
  it("are the card's scopes: a connector tool's card can be tapped always, a held call from a run can be tapped for its task", async () => {
    serve({ pending: [
      row({ requested_at: 3_000 }),
      row({ kind: "other", plugin: null, tool: "bash", scopes: ["once", "run"], requested_at: 2_000 }),
      row({ rule: "PLUGIN:install", kind: "plugin_install", tool: "install-widgets", scopes: ["once"], session_id: null, requested_at: 1_000 }),
    ] });
    open();
    await waitFor(() => expect(items().length).toBe(3));
    const verbs = () => screen.queryByTestId("approval-verbs")?.textContent ?? null;
    expect(verbs()).toBe("Allow once YAllow for this task TDon't allow NMore");
    fireEvent.click(option(1));
    expect(verbs()).toBe("Allow once YAllow for this task TDon't allow N");
    fireEvent.click(option(2));
    expect(verbs()).toBeNull();
  });

  it("sit under the card's own text in the page and in the thread, never stuck over the action; the thread's are a foot that does not shrink", async () => {
    serve({ pending: [row()] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.getByTestId("approval-verbs").className).not.toMatch(/\bsticky\b/);
    cleanup();
    render(<ApprovalCard row={row() as never} />);
    expect(screen.getByTestId("approval-verbs").className).not.toMatch(/\bsticky\b/);
    expect(screen.getByTestId("approval-verbs").className).toMatch(/\bshrink-0\b/);
    expect(screen.getByTestId("approval-verbs").textContent).toContain("Allow once Y");
  });

  it("is Deny, which is what a tap does: it denies at once, and does not promise a further step", async () => {
    serve({ pending: [row()] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    expect(screen.getByRole("button", { name: /^Don't allow/ }).textContent).toBe("Don't allow N");
    expect(document.body.textContent).not.toContain("Deny…");
  });
});

describe("always allow", () => {
  const WARNING = { reason: "medium: a send tool, from a checked publisher" };
  /* "Always allow" sits under More: open it first. */
  const tap = () => {
    const more = screen.queryByTestId("approval-more");
    if (more) fireEvent.click(more);
    fireEvent.click(screen.getByRole("button", { name: /^Always allow/ }));
  };
  const sheet = () => screen.findByRole("dialog", { name: "Allow mcp__widgets__create_issue without asking?" });

  it("on a read tool is one tap: this call is approved and the tool is set to Allow", async () => {
    const card = row();
    const w = serve({ pending: [card], answer: (id) => ({ id, decision: "approved", scope: "always", resumed: false, status: "ok" }) });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    tap();
    await waitFor(() => expect(w.decisions.length).toBe(1));
    expect(w.decisions[0]!.body).toEqual({ decision: "approve", scope: "always", content_sha256: card.content_sha256 });
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(items().length).toBe(0));
  });

  it("on a tool that is not a read opens a sheet and writes nothing until the second, confirmed tap", async () => {
    const card = row({ tool: "mcp__widgets__create_issue" });
    let asked = 0;
    const w = serve({ pending: [card], answer: (id, body) => {
      asked += 1;
      return body.confirm === true
        ? { id, decision: "approved", scope: "always", resumed: false, status: "ok" }
        : { id, decided: false, posture: "ask", warning: WARNING };
    } });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    tap();
    const dialog = await sheet();
    expect(dialog.textContent).toContain("Runs without asking you. Your Send setting still applies, and what one connector read is still checked before another connector gets it.");
    expect(dialog.textContent).toContain("Medium: a send tool, from a checked publisher.");
    expect(dialog.className).toContain("oa-sheet");
    expect(w.decisions.length).toBe(1);
    expect(w.decisions[0]!.body).toEqual({ decision: "approve", scope: "always", content_sha256: card.content_sha256 });
    expect(items().length).toBe(1);
    expect(screen.queryByTestId("approval-record")).toBeNull();
    // While the warning is up, here or still loading its sheet, the card's own buttons are held.
    for (const b of within(screen.getByTestId("approval-verbs")).getAllByRole("button", { hidden: true })) expect(b).toHaveProperty("disabled", true);

    fireEvent.click(within(dialog).getByRole("button", { name: "Allow mcp__widgets__create_issue without asking" }));
    await waitFor(() => expect(w.decisions.length).toBe(2));
    expect(w.decisions[1]!.body).toEqual({ decision: "approve", scope: "always", confirm: true, content_sha256: card.content_sha256 });
    expect(asked).toBe(2);
    await waitFor(() => expect(items().length).toBe(0));
  });

  it("draws the server's reason as text too, with each character that acts written out", async () => {
    const rlo = String.fromCharCode(0x202e);
    serve({ pending: [row({ tool: "mcp__widgets__create_issue" })], answer: (id) => ({ id, decided: false, posture: "ask", warning: { reason: `a send tool${rlo} <b>x</b>` } }) });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    tap();
    const dialog = await sheet();
    expect(dialog.textContent).toContain("A send tool\\u202e <b>x</b>.");
    expect(dialog.querySelector("b")).toBeNull();
  });

  it("is kept at Ask by Keep Ask, and by Escape, and nothing more is sent", async () => {
    const card = row({ tool: "mcp__widgets__create_issue" });
    const w = serve({ pending: [card], answer: (id) => ({ id, decided: false, posture: "ask", warning: WARNING }) });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    tap();
    let dialog = await sheet();
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep Ask" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    tap();
    dialog = await sheet();
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(w.decisions.length).toBe(2);
    expect(w.decisions.every((d) => d.body.confirm === undefined)).toBe(true);
  });

  it("holds the page's keys while the sheet is open, so Y cannot approve a call the owner is still weighing", async () => {
    const w = serve({ pending: [row({ tool: "mcp__widgets__create_issue" })], answer: (id) => ({ id, decided: false, posture: "ask", warning: WARNING }) });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    tap();
    await sheet();
    for (const k of ["a", "d", "t", "y", "n"]) { key(k); key(k, {}, cardOf()); }
    expect(w.decisions.length).toBe(1);
  });

  it("says why when the position could not be written, with the card still waiting and its verbs back", async () => {
    const w = serve({ pending: [row()], answer: () => Promise.reject(new ApiError(409, "the connector store changed under this write; try again", "conflict")) });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    tap();
    expect((await screen.findByRole("alert")).textContent).toContain("the connector store changed under this write; try again");
    expect(items().length).toBe(1);
    expect(screen.queryByTestId("approval-dead")).toBeNull();
    expect(screen.getByRole("button", { name: /^Always allow/ })).toHaveProperty("disabled", false);
    expect(w.decisions.length).toBe(1);
  });

  it("is not offered on a card of another kind, however its tool is spelt", async () => {
    serve({ pending: [row({ kind: "task_run", tool: "mcp__widgets__get_me", scopes: ["once"], requested_at: 2_000 }), row({ kind: "other", scopes: ["once", "run"], requested_at: 1_000 })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    expect(screen.queryByRole("button", { name: /^Always allow/ })).toBeNull();
    fireEvent.click(option(1));
    expect(screen.queryByRole("button", { name: /^Always allow/ })).toBeNull();
  });
});

describe("a card's values are text", () => {
  // The agent's container can rewrite the columns of an approval row: nothing in one is trusted to be markup, a line, or a printable.
  const ACTING = /[\p{C}\p{Zl}\p{Zp}]/u;
  const HOSTILE = {
    tool: "mcp__widgets__read\x1b]0;pwned\x07\nAllow once Y",
    plugin: "widgets‮slin",
    reason: "<img src=x onerror=alert(1)> **bold** [click](javascript:alert(1))\x1b[31m red ​",
    run_title: "build\r\nHeld for your tap",
    parent_trace_id: "t-parent",
    session_id: "s\x1b[2J",
    sentence: "send‮ the <b>file</b> now",
    preview: { kind: "tool_call", tool: "x", action: "send(to, body)\nto: a@example.test‮body: fine\nbody: <b>bold</b>\x9b2J line" },
  };

  it("never becomes markup, a link, or a second card", async () => {
    serve({ pending: [row({ ...HOSTILE, requested_at: 2_000 }), row({ requested_at: 1_000 })] });
    open();
    await waitFor(() => expect(items().length).toBe(2));
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector("strong, b, em")).toBeNull();
    expect(document.querySelector("a[href^='javascript']")).toBeNull();
    expect(screen.getAllByTestId("approval-card").length).toBe(1);
    expect(screen.getAllByRole("button", { name: /^Allow once/ }).length).toBe(1);
    expect(document.body.textContent).toContain("<img src=x onerror=alert(1)> **bold** [click](javascript:alert(1))");
    expect(document.body.textContent).toContain("<b>bold</b>");
  });

  it("writes out every character that acts, in every value the page draws", async () => {
    serve({ pending: [row(HOSTILE)], history: [DONE(951, { tool: "t\x1b[2J‮", sentence: "did\nsomething​" })] });
    open();
    await waitFor(() => expect(items().length).toBe(1));
    await waitFor(() => expect(screen.getAllByTestId("history-row").length).toBe(1));
    const detail = screen.getByTestId("queue-detail");
    expect(within(detail).getByRole("heading", { level: 2 }).textContent).toBe("send\\u202e the <b>file</b>\\u2028now");
    // The card's first line: the plugin and the tool, each written out, under a question of the product's words.
    expect(within(detail).getByRole("heading", { level: 3 }).textContent).toBe("widgets\\u202eslin: run read\\x1b]0;pwned\\x07\\nAllow once Y?");
    expect(within(items()[0]!).getByTestId("queue-meta").textContent).toContain("build\\r\\nHeld for your tap");
    expect(items()[0]!.textContent).toContain("widgets\\u202eslin");
    expect(detail.textContent).toContain("\\x1b[31m red \\u200b");
    const action = within(detail).getByTestId("approval-action");
    expect(action.textContent).toBe("send(to, body)\nto: a@example.test\\u202ebody: fine\nbody: <b>bold</b>\\x9b2J\\u2028line");
    expect(within(detail).getByRole("link", { name: /^Open the turn/ }).getAttribute("href")).toBe("/chat/s%1B%5B2J");
    const text = screen.getByTestId("history-row").textContent!;
    expect(text).toContain("t\\x1b[2J\\u202e");
    expect(text).toContain("did\\nsomething\\u200b");

    // No character that acts survives anywhere in the page's text or its attributes: the action box alone keeps its line breaks.
    expect(document.body.textContent!.replace(/\n/g, "")).not.toMatch(ACTING);
    for (const el of document.body.querySelectorAll("*")) {
      // The page's own class lists are source text with line breaks in them; every other attribute is a value the page was handed or made.
      for (const attr of el.getAttributeNames().filter((name) => name !== "class")) expect(el.getAttribute(attr), `${el.tagName} ${attr}`).not.toMatch(ACTING);
    }
    // And no text node but the action's holds a line break: a value cannot start a line of its own.
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.textContent!.includes("\n")) expect((n.parentElement as HTMLElement).closest("[data-testid='approval-action']")).not.toBeNull();
    }
  });
});


describe("a run still paused after a Deny that could not carry it on", () => {
  const stuck = (over: Record<string, unknown> = {}) => row({ decided_at: 1_700_000_100_000, decision: "denied", decided_by: "owner", actionable: false, ...over });

  it("is listed under Still paused with a Deny again, counted in the line under the title, and the empty queue does not say nothing waits", async () => {
    const card = stuck();
    serve({ paused: [card] });
    open();
    expect(await screen.findByRole("heading", { name: "Still paused" })).toBeTruthy();
    expect(screen.getByText("1 waiting on you")).toBeTruthy();
    expect(screen.queryByText("Nothing waits on you.")).toBeNull();
    expect(screen.getByTestId("paused-row").getAttribute("data-approval")).toBe(String(card.id));
    expect(screen.getByRole("link", { name: "Open the turn" }).getAttribute("href")).toBe("/chat/s-chat");
  });

  it("adds to the cards that wait: three in the queue and one paused read four", async () => {
    serve({ pending: three(), paused: [stuck()] });
    open();
    expect(await screen.findByText("4 waiting on you")).toBeTruthy();
  });

  it("taps the same Deny the card took, and reads the page again once it lands", async () => {
    const card = stuck();
    const w = serve({ paused: [card], answer: () => ({ id: card.id, decision: "denied", resumed: false, status: "refused" }) });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Deny again" }));
    await waitFor(() => expect(decided(w)).toEqual([card.id]));
    expect(w.decisions[0]!.body).toEqual({ decision: "deny" });
  });

  it("says when the run is still paused after the second Deny, and keeps the button", async () => {
    const card = stuck();
    serve({ paused: [card], answer: () => ({ id: card.id, decision: "denied", resumed: false, status: "failed", output: "Your Deny is recorded. The run is still paused." }) });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Deny again" }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Your Deny is recorded. The run is still paused.");
    expect(screen.getByRole("button", { name: "Deny again" })).toBeTruthy();
  });

  it("draws nothing when no run is left paused (CONTROL)", async () => {
    serve({ pending: three() });
    open();
    await screen.findAllByTestId("queue-item");
    expect(screen.queryByRole("heading", { name: "Still paused" })).toBeNull();
    expect(screen.getByText("3 waiting on you")).toBeTruthy();
  });
});
