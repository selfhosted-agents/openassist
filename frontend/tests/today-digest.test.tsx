/* The digest card on Today: what memory changed in the night, at most five lines, each with Undo and That's wrong.
 *
 * THE CONTROLS: a quiet night draws no card and the quiet line keeps its memory count; a night with lines draws the card, below Needs you and above While you slept, and the quiet line
 * leaves its count to it. A line's buttons are named with its claim; an act says what happened and offers "Undo that"; a claim changed since says so; a failed read says so in the card's place.
 * The fixtures are `GET /today/digest`'s real shape (`core/views/reads/digest.py`), with made-up names. */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), revision: "" }));

vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => mocks.revision }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import Today from "../src/surfaces/today/Today";
import { CLOSED_KEY } from "../src/surfaces/today/words";

const NOON = new Date(2026, 10, 5, 13, 4).getTime();
const NIGHT = { from_ms: new Date(2026, 10, 4, 22).getTime(), to_ms: new Date(2026, 10, 5, 7).getTime() };
const RAN = new Date(2026, 10, 5, 2, 31).getTime();
const TITLE = "What I learned, what I let go";

type Line = { id: string; kind: string; text: string; where: string; by: string; run: string; claim_id: string | null; state: string; was?: string };
const line = (n: number, over: Partial<Line> = {}): Line => ({
  id: `dg_${n}`, kind: "learned", text: `Theo starts at the library on Monday ${n}`, where: "MEMORY.md", by: "curator", run: `t-${n}`, claim_id: `c${n}`, state: "open", ...over,
});
/** `newest` is the line made last: the first of `lines` here, which a test lists newest first. */
const night = (lines: Line[], over: Record<string, unknown> = {}) => ({ night: { ...NIGHT, newest: lines[0]?.id ?? "" }, lines, more: 0, held: 0, agreement: null, ...over });

const BASE: Record<string, unknown> = {
  approvals: [], paused: [], plugins: [{ name: "filesystem", title: "Filesystem", state: "installed" }], spaces: [], schedule: { jobs: [] }, runs: { items: [] }, summary: [],
  slept: { ...NIGHT, runs: [] }, ran: { total: 0 }, ledger: { cost: 0 }, levers: { settings: [] }, changes: { since: 0, changes: 4 }, chain: { chain: [], answers_now: null },
  models: { data: [] }, analyst: { state: "none", run: null, findings: [] }, strip: { items: [] }, account: {},
};

/** Answers each path from `reads`; the digest and the two writes are the test's own, so a test can move them. */
function serve(reads: Record<string, unknown> = {}, handlers: { digest?: () => unknown; post?: (path: string, body: unknown) => unknown } = {}) {
  const all = { ...BASE, ...reads };
  mocks.api.mockImplementation((path: string, opts?: { method?: string; body?: unknown }) => {
    if (opts?.method === "POST") return Promise.resolve().then(() => handlers.post?.(path, opts.body));
    if (path.startsWith("/today/digest")) return Promise.resolve().then(() => handlers.digest?.() ?? night([]));
    const name = path === "/models" ? "models" : path.startsWith("/today/slept") ? "slept" : path.startsWith("/approvals?state=paused") ? "paused" : path.startsWith("/approvals") ? "approvals"
      : path.startsWith("/plugins") ? "plugins" : path.startsWith("/audit") ? "ran" : path.startsWith("/ledger") ? "ledger" : path.startsWith("/settings") ? "levers"
      : path.startsWith("/memory/changes") ? "changes" : path.startsWith("/spaces/summary") ? "summary" : path.startsWith("/spaces") ? "spaces" : path.startsWith("/account") ? "account"
      : path.startsWith("/today/strip") ? "strip" : path.startsWith("/analyst") ? "analyst" : path.startsWith("/schedule") ? "schedule" : path.startsWith("/runs") ? "runs" : "chain";
    return Promise.resolve(all[name]);
  });
}

async function open() {
  const view = render(
    <MemoryRouter initialEntries={["/today"]}>
      <Routes>
        <Route path="/today" element={<Today />} />
        <Route path="*" element={<p>elsewhere</p>} />
      </Routes>
    </MemoryRouter>);
  await act(async () => {});
  return view;
}
const settle = () => act(async () => {});
const card = () => screen.getByRole("region", { name: TITLE });
const posts = () => mocks.api.mock.calls.filter(([, opts]) => (opts as { method?: string } | undefined)?.method === "POST");

beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"], now: NOON }); mocks.revision = ""; window.localStorage.clear(); });
afterEach(() => { cleanup(); vi.useRealTimers(); mocks.api.mockReset(); });

describe("a night with nothing to say", () => {
  it("draws no card, and the quiet line keeps its memory count", async () => {
    serve({}, { digest: () => night([]) });
    await open();
    expect(screen.queryByRole("region", { name: TITLE })).toBeNull();
    expect(screen.getByRole("link", { name: "4 memory changes" }).getAttribute("href")).toBe("/memory/changes");
  });
});

describe("a night with lines", () => {
  it("draws the card below Needs you and above While you slept, and the quiet line leaves its count to it", async () => {
    const finding = { id: 1, rule: "unknown-principal", tier: "critical", source: "A", page: "sent", suggested_action: "Find what presented that identity.", what: "2 decisions came from svc:ghost." };
    serve({ analyst: { state: "done", run: { started_ms: RAN - 60_000, finished_ms: RAN }, findings: [finding] } }, { digest: () => night([line(1)]) });
    await open();
    const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(before(screen.getByRole("region", { name: "Needs you" }), card())).toBe(true);
    expect(before(card(), screen.getByRole("region", { name: "While you slept" }))).toBe(true);
    expect(screen.queryByRole("link", { name: /memory changes?$/ })).toBeNull();
  });

  it("says each line by its kind, with what it replaced, and a memory pass that did not finish with nothing to press", async () => {
    serve({}, { digest: () => night([
      line(1, { kind: "stopped", claim_id: null, text: "Memory upkeep did not finish: see Tasks" }),
      line(2, { kind: "updated", text: "Mara's dentist is Thursday 14:00", was: "Mara's dentist is Tuesday 10:00" }),
      line(3, { kind: "let_go", text: "quotes due Friday" }),
      line(4),
    ]) });
    await open();
    const rows = within(card()).getAllByTestId("digest-line");
    expect(rows.map((row) => row.textContent?.split(/Undo|That's wrong/)[0])).toEqual([
      "Last nightMemory upkeep did not finish: see Tasks",
      "UpdatedMara's dentist is Thursday 14:00was Mara's dentist is Tuesday 10:00",
      "Let goquotes due Friday",
      "LearnedTheo starts at the library on Monday 4",
    ]);
    expect(within(rows[0]!).queryByRole("button")).toBeNull();
    expect(within(rows[1]!).getAllByRole("button")).toHaveLength(2);
  });

  it("names each line's buttons with its claim, cut at a word when it is long", async () => {
    serve({}, { digest: () => night([line(1), line(2, { text: "Theo starts at the library on Monday morning, every week, with his sister" })]) });
    await open();
    expect(screen.getByRole("button", { name: "Undo: learned Theo starts at the library on Monday 1" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "That's wrong: learned Theo starts at the library on Monday 1" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo: learned Theo starts at the library on Monday…" })).toBeTruthy();
  });

  it("draws the five lines it is given and says how many more wait in Memory › Changes", async () => {
    serve({}, { digest: () => night([1, 2, 3, 4, 5].map((n) => line(n)), { more: 3 }) });
    await open();
    expect(within(card()).getAllByTestId("digest-line")).toHaveLength(5);
    expect(within(card()).getByRole("link", { name: "3 more in Memory › Changes" }).getAttribute("href")).toBe("/memory/changes");
  });

  it("says what waits for a yes, linking Memory's suggestions, and how the last days went, only when it has a figure", async () => {
    serve({}, { digest: () => night([line(1)], { held: 2, agreement: { days: 7, learned: 9, wrong: 1 } }) });
    await open();
    expect(within(card()).getByRole("link", { name: "2 changes wait for your yes" }).getAttribute("href")).toBe("/memory/held");
    expect(within(card()).getByText("Last 7 days: 9 learned, 1 marked wrong")).toBeTruthy();
    cleanup();
    serve({}, { digest: () => night([line(1)], { held: 1 }) });
    await open();
    expect(within(card()).getByRole("link", { name: "1 change waits for your yes" })).toBeTruthy();
    expect(within(card()).queryByText(/Last 7 days/)).toBeNull();
  });

  it("draws on a fresh stack too, above the clean start", async () => {
    serve({ plugins: [], spaces: [] }, { digest: () => night([line(1)]) });
    await open();
    expect(card()).toBeTruthy();
    expect(screen.getByRole("region", { name: "Nothing is connected, and that's fine" })).toBeTruthy();
  });

  it("draws a line already struck, put back or changed since in its state alone", async () => {
    serve({}, { digest: () => night([line(1, { state: "undone" }), line(2, { state: "wrong" }), line(3, { kind: "let_go", state: "restored" }), line(4, { state: "changed" })]) });
    await open();
    const rows = within(card()).getAllByTestId("digest-line");
    expect(rows.map((row) => within(row).queryByRole("status")?.textContent)).toEqual(["Undone", "Marked wrong", "Back in memory", "Changed since: open in Memory"]);
    expect(rows.flatMap((row) => within(row).queryAllByRole("button"))).toEqual([]);
    expect(within(rows[3]!).getByRole("link", { name: "Changed since: open in Memory" }).getAttribute("href")).toBe("/memory/changes");
  });
});

describe("an act on a line", () => {
  /** A night whose first line follows the acts the server is sent. */
  function nightOf(state: { line: Line }) {
    return { digest: () => night([state.line]) };
  }

  it("says what happened and offers Undo that, which takes the act back through the trace it answered with", async () => {
    const at = { line: line(1) };
    serve({}, { ...nightOf(at), post: (path, body) => {
      if (path === "/today/digest/act") { at.line = { ...at.line, state: "undone" }; expect(body).toEqual({ line: "dg_1", act: "undo" }); return { line: at.line, trace_id: "t-act" }; }
      at.line = { ...at.line, state: "open" };
      return { trace_id: "t-act", undone: [] };
    } });
    await open();
    fireEvent.click(screen.getByRole("button", { name: /^Undo: learned/ }));
    await settle();
    const row = within(card()).getByTestId("digest-line");
    expect(within(row).getByRole("status").textContent).toBe("Undone");
    expect(within(row).queryByRole("button", { name: /^Undo: learned/ })).toBeNull();
    fireEvent.click(within(row).getByRole("button", { name: "Undo that" }));
    await settle();
    expect(posts().map(([path]) => path)).toEqual(["/today/digest/act", "/memory/changes/t-act/revert"]);
    expect(within(row).getByRole("button", { name: /^That's wrong: learned/ })).toBeTruthy();
    expect(within(row).queryByRole("button", { name: "Undo that" })).toBeNull();
  });

  it("marks a line wrong, and says where its words still are", async () => {
    const at = { line: line(1) };
    serve({}, { ...nightOf(at), post: () => {
      at.line = { ...at.line, state: "wrong" };
      return { line: at.line, trace_id: "t-act", remains: { phrases: ["x"], held: [{ store: "chats", count: 2 }], untouched: [] } };
    } });
    await open();
    fireEvent.click(screen.getByRole("button", { name: /^That's wrong: learned/ }));
    await settle();
    const row = within(card()).getByTestId("digest-line");
    expect(within(row).getByRole("status").textContent).toBe("Marked wrong");
    expect(row.textContent).toContain("Still in 2 past chats.");
    expect(posts()[0]![1]).toMatchObject({ body: { line: "dg_1", act: "wrong" } });
  });

  it("offers no Undo that when the act wrote nothing", async () => {
    const at = { line: line(1) };
    serve({}, { ...nightOf(at), post: () => { at.line = { ...at.line, state: "undone" }; return { line: at.line, trace_id: null }; } });
    await open();
    fireEvent.click(screen.getByRole("button", { name: /^Undo: learned/ }));
    await settle();
    expect(within(card()).getByRole("status").textContent).toBe("Undone");
    expect(screen.queryByRole("button", { name: "Undo that" })).toBeNull();
  });

  it("says Changed since when the server refuses a claim that moved, and writes nothing more", async () => {
    serve({}, { digest: () => night([line(1)]), post: () => { throw new ApiError(409, "that claim has changed since the night", "changed"); } });
    await open();
    fireEvent.click(screen.getByRole("button", { name: /^Undo: learned/ }));
    await settle();
    const row = within(card()).getByTestId("digest-line");
    expect(within(row).getByRole("link", { name: "Changed since: open in Memory" }).getAttribute("href")).toBe("/memory/changes");
    expect(within(row).queryByRole("button")).toBeNull();
  });

  it("says the server's own sentence for any other refusal, and keeps the buttons", async () => {
    serve({}, { digest: () => night([line(1, { kind: "let_go" })]), post: () => { throw new ApiError(409, "MEMORY.md has no room to put that back", "no_room"); } });
    await open();
    fireEvent.click(screen.getByRole("button", { name: /^Undo: let go/ }));
    await settle();
    const row = within(card()).getByTestId("digest-line");
    expect(within(row).getByRole("alert").textContent).toBe("MEMORY.md has no room to put that back");
    expect(within(row).getAllByRole("button")).toHaveLength(2);
  });
});

describe("closing the card", () => {
  it("hides the lines it saw in this browser, gives the quiet line its count back, and draws the next night's", async () => {
    let tonight = night([line(1)]);
    serve({}, { digest: () => tonight });
    await open();
    fireEvent.click(within(card()).getByRole("button", { name: "Hide this card" }));
    expect(screen.queryByRole("region", { name: TITLE })).toBeNull();
    expect(screen.getByRole("link", { name: "4 memory changes" })).toBeTruthy();
    expect(window.localStorage.getItem(CLOSED_KEY)).toBe(`${NIGHT.from_ms}:dg_1`);
    cleanup();
    await open();
    expect(screen.queryByRole("region", { name: TITLE })).toBeNull();
    cleanup();
    tonight = { ...night([line(2)]), night: { from_ms: NIGHT.from_ms + 86_400_000, to_ms: NIGHT.to_ms + 86_400_000, newest: "dg_2" } };
    await open();
    expect(card()).toBeTruthy();
  });

  it("draws the card again when a line comes the same night after it was closed, and a night with no line at all stays shut", async () => {
    let tonight = night([line(1)]);
    serve({}, { digest: () => tonight });
    await open();
    fireEvent.click(within(card()).getByRole("button", { name: "Hide this card" }));
    cleanup();
    tonight = night([line(2), line(1)]);        // a chat wrote another line before morning: the same night, a newer line
    await open();
    expect(within(card()).getAllByTestId("digest-line")).toHaveLength(2);
  });
});

describe("the night rolling over in an open tab", () => {
  const HOUR = 3_600_000;

  it("reads the digest again once the next night may have begun, and keeps looking every ten minutes until the night is a new one", async () => {
    vi.useRealTimers();
    vi.useFakeTimers({ now: NOON });
    let tonight = night([line(1)]);
    serve({}, { digest: () => tonight });
    await open();
    const reads = () => mocks.api.mock.calls.filter(([path]) => String(path).startsWith("/today/digest")).length;
    expect(card()).toBeTruthy();
    expect(reads()).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(NIGHT.from_ms + 23 * HOUR - NOON - 1_000); });
    expect(reads(), "not before it may have begun").toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    expect(reads()).toBe(2);
    expect(card(), "the same night still: the card stays").toBeTruthy();
    tonight = { ...night([]), night: { from_ms: NIGHT.from_ms + 24 * HOUR, to_ms: NIGHT.to_ms + 24 * HOUR } };
    await act(async () => { await vi.advanceTimersByTimeAsync(10 * 60_000); });
    expect(reads()).toBe(3);
    expect(screen.queryByRole("region", { name: TITLE })).toBeNull();
    expect(screen.getByRole("link", { name: "4 memory changes" })).toBeTruthy();
  });
});

describe("a read that fails", () => {
  it("says so in the card's place, with Retry, and the quiet line keeps its memory count", async () => {
    let up = false;
    serve({}, { digest: () => { if (!up) throw new Error("memory is down"); return night([line(1)]); } });
    await open();
    const place = screen.getByRole("region", { name: TITLE });
    expect(within(place).getByRole("alert").textContent).toContain("Could not read what memory changed in the night: memory is down");
    expect(within(place).queryByTestId("digest-line")).toBeNull();
    expect(screen.getByRole("link", { name: "4 memory changes" })).toBeTruthy();
    up = true;
    fireEvent.click(within(place).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(within(card()).getAllByTestId("digest-line")).toHaveLength(1));
    expect(within(card()).queryByRole("alert")).toBeNull();
  });
});
