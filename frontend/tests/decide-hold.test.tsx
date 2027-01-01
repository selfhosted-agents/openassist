/* THE UNDO TOAST: a decide is held four seconds in this browser before it is posted, and Undo inside that time sends nothing.
 * `tests/setup.ts` runs every other file with no hold; this one puts the four seconds back and drives them with fake time.
 *
 * What is pinned: nothing is sent before the time is up; Undo sends nothing and gives the card back; a second decide on the same card
 * (another copy of it, a key, a second hold) never posts twice; a hold outlives the card that made it; the page leaving (`pagehide`, or the
 * page going hidden on a phone) sends every hold that has not gone, once, by a keepalive request carrying the same body, because the toast
 * says "Allowing" at the tap and a reload must not lose it; `always` is not held; the toast is a status
 * with a real button and ⌘Z / Ctrl+Z, left alone in a text field; and entry 14 is one `transform`-and-`opacity` rise. */

import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import { dropHolds, HOLD_MS, holdDecide, isHeld, setHoldMs, undoHold } from "../src/kernel/lib/decidehold";
import { READBACK_GAP_MS, answerLost, READBACK_TRIES } from "../src/kernel/lib/decideread";
import { setSingleKeys } from "../src/kernel/lib/singlekeys";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { DecisionRecords } from "../src/kernel/shell/decisionRecords";
import { SaidToast } from "../src/kernel/shell/SaidToast";
import { UndoToast } from "../src/kernel/shell/UndoToast";
import Approvals from "../src/surfaces/approvals/Approvals";
import { READ_MS } from "../src/surfaces/approvals/words";
import { mocks } from "./kit";
const rev = vi.hoisted(() => ({ n: 0 }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => String(rev.n),
}));

let next = 7000;
/** A pending card in the shape `GET /approvals` serves it. Each call is a new id and trace: the card keeps what it was told in module state. */
function row(over: Record<string, unknown> = {}) {
  const id = next++;
  return {
    id, trace_id: `t-${id}`, span_id: `call-${id}`, ns: "work", tool: "mcp__widgets__get_me", rule: "plugin-ask", reason: "an Ask tool holds for you",
    requested_at: 1_700_000_000_000 - id * 1000, input_digest: "call mcp__widgets__get_me",
    preview: { kind: "tool_call", tool: "mcp__widgets__get_me", action: "mcp__widgets__get_me(login)\nlogin: octocat" }, risk: "contained",
    actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
    kind: "plugin_tool", plugin: "widgets", session_id: "s-chat", scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null,
    sentence: "Read your GitHub profile",
    ...over,
  } as never;
}

const posts = () => mocks.api.mock.calls.filter(([path, init]) => /\/decide$/.test(path as string) && (init as { method?: string })?.method === "POST");
const idOf = (card: unknown) => (card as { id: number }).id;
/** Time moves and the promises it releases settle. */
const tick = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const once = () => screen.getByRole("button", { name: /^Allow once/ });
const undo = () => screen.getByRole("button", { name: "Undo" });
const landed = (id: number) => ({ id, decision: "approved", resumed: false, status: "ok" });

beforeEach(() => {
  vi.useFakeTimers();
  setHoldMs(HOLD_MS);
  setSingleKeys(true);
  rev.n = 0;
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    const id = Number(/\/approvals\/(\d+)\/decide/.exec(path)?.[1]);
    return Promise.resolve(Number.isNaN(id) ? [] : landed(id));
  });
});

afterEach(async () => {
  dropHolds();
  cleanup();
  await tick(HOLD_MS);
  setHoldMs(0);
  vi.useRealTimers();
});

describe("the hold", () => {
  const spec = (id: number, extra: Partial<Parameters<typeof holdDecide>[0]> = {}) => ({
    id, words: "allowed once", what: "a call", at: Date.now(), post: vi.fn(() => Promise.resolve(null)), back: vi.fn(), ...extra,
  });

  it("sends nothing before four seconds are up, and then sends once", async () => {
    const hold = spec(1);
    const outcome = holdDecide(hold)!;
    await tick(HOLD_MS - 1);
    expect(hold.post).not.toHaveBeenCalled();
    await tick(1);
    expect(hold.post).toHaveBeenCalledTimes(1);
    await expect(outcome).resolves.toBe("posted");
    await tick(HOLD_MS * 2);
    expect(hold.post).toHaveBeenCalledTimes(1);
  });

  it("Undo inside the time sends nothing, puts the card back, and says so", async () => {
    const hold = spec(2);
    const outcome = holdDecide(hold)!;
    await tick(HOLD_MS - 1);
    expect(undoHold(2)).toBe(true);
    await tick(HOLD_MS * 2);
    expect(hold.post).not.toHaveBeenCalled();
    expect(hold.back).toHaveBeenCalledTimes(1);
    await expect(outcome).resolves.toBe("undone");
    expect(isHeld(2)).toBe(false);
    expect(undoHold(2)).toBe(false);
  });

  it("refuses a second hold on a card that is held, and on one whose post is on its way, and allows one after the answer", async () => {
    let answer: (v: unknown) => void = () => {};
    const first = spec(3, { post: vi.fn(() => new Promise((resolve) => { answer = resolve; })) });
    const second = spec(3);
    expect(holdDecide(first)).not.toBeNull();
    expect(holdDecide(second)).toBeNull();
    await tick(HOLD_MS);
    expect(first.post).toHaveBeenCalledTimes(1);
    expect(isHeld(3)).toBe(true);
    expect(holdDecide(second)).toBeNull();
    expect(undoHold(3)).toBe(false);
    await act(async () => { answer(null); });
    expect(isHeld(3)).toBe(false);
    expect(holdDecide(second)).not.toBeNull();
    expect(second.post).not.toHaveBeenCalled();
  });

  it("frees a card whose post failed or threw", async () => {
    holdDecide(spec(4, { post: () => Promise.reject(new Error("down")) }));
    holdDecide(spec(5, { post: () => { throw new Error("broke"); } }));
    await tick(HOLD_MS);
    expect(isHeld(4)).toBe(false);
    expect(isHeld(5)).toBe(false);
  });

  it("takes the newest back first", async () => {
    const [a, b] = [spec(6), spec(7)];
    holdDecide(a);
    await tick(1000);
    holdDecide(b);
    expect(undoHold()).toBe(true);
    expect(b.back).toHaveBeenCalledTimes(1);
    expect(a.back).not.toHaveBeenCalled();
    await tick(HOLD_MS);
    expect(a.post).toHaveBeenCalledTimes(1);
    expect(b.post).not.toHaveBeenCalled();
  });

  it("sends every hold when the page goes, once each, by a keepalive request, and never again however long the clock runs", async () => {
    const [a, b] = [spec(8), spec(9)];
    holdDecide(a);
    holdDecide(b);
    await tick(HOLD_MS - 1);
    window.dispatchEvent(new Event("pagehide"));
    await tick(HOLD_MS * 3);
    expect(a.post).toHaveBeenCalledTimes(1);
    expect(b.post).toHaveBeenCalledTimes(1);
    expect(a.post).toHaveBeenCalledWith({ keepalive: true });
    expect(a.back).not.toHaveBeenCalled();
    expect(b.back).not.toHaveBeenCalled();
    expect(isHeld(8) || isHeld(9)).toBe(false);
  });

  it("sends a hold when the page goes hidden (a phone app switch that never reaches pagehide), and the pagehide after it sends nothing more", async () => {
    const hold = spec(11);
    holdDecide(hold);
    await tick(1000);
    const was = Object.getOwnPropertyDescriptor(Document.prototype, "visibilityState");
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    try {
      document.dispatchEvent(new Event("visibilitychange"));
      expect(hold.post).toHaveBeenCalledTimes(1);
      window.dispatchEvent(new Event("pagehide"));
      await tick(HOLD_MS * 2);
    } finally {
      delete (document as unknown as Record<string, unknown>).visibilityState;
      if (was) Object.defineProperty(Document.prototype, "visibilityState", was);
    }
    expect(hold.post).toHaveBeenCalledTimes(1);
    expect(hold.post).toHaveBeenCalledWith({ keepalive: true });
  });

  it("does not send a hold that was taken back with Undo before the page went", async () => {
    const hold = spec(12);
    holdDecide(hold);
    await tick(1000);
    expect(undoHold(12)).toBe(true);
    window.dispatchEvent(new Event("pagehide"));
    await tick(HOLD_MS * 2);
    expect(hold.post).not.toHaveBeenCalled();
    expect(hold.back).toHaveBeenCalledTimes(1);
  });

  it("holds a card whose request left with the page until the page comes back from the cache, then lets it go, and never posts it again", async () => {
    const hold = spec(13, { post: vi.fn(() => new Promise(() => {})) });
    holdDecide(hold);
    await tick(1000);
    window.dispatchEvent(new Event("pagehide"));
    expect(isHeld(13)).toBe(true);
    expect(holdDecide(spec(13))).toBeNull();
    window.dispatchEvent(Object.assign(new Event("pageshow"), { persisted: true }));
    expect(isHeld(13)).toBe(false);
    await tick(HOLD_MS * 3);
    expect(hold.post).toHaveBeenCalledTimes(1);
  });

  it("does not drop a decide whose post has already gone", async () => {
    const sent = spec(10, { post: vi.fn(() => new Promise(() => {})) });
    holdDecide(sent);
    await tick(HOLD_MS);
    window.dispatchEvent(new Event("pagehide"));
    expect(sent.back).not.toHaveBeenCalled();
    expect(isHeld(10)).toBe(true);
  });
});

describe("an endpoint's card", () => {
  it("says the address stays allowed until you revoke it, in the toast, on the card and once it landed, never once", async () => {
    const card = row({ rule: "PROVIDER:endpoint", tool: "providers", trace_id: "provider-endpoint:custom" });
    render(<><ApprovalCard row={card} /><DecisionRecords traceId="provider-endpoint:custom" /><UndoToast /></>);
    fireEvent.click(screen.getByRole("button", { name: /^Allow this endpoint/ }));
    expect(screen.getByTestId("undo-toast").textContent).toContain("Allowing until you revoke it");
    expect(document.body.textContent).not.toMatch(/allow(ing|ed) once/i);
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
    await tick(1);
    expect(document.body.textContent).toContain("allowed until you revoke it");
    expect(document.body.textContent).not.toMatch(/allow(ing|ed) once/i);
  });
});

describe("the card", () => {
  it("posts nothing at the tap, records the tap, offers Undo, and posts once after four seconds", async () => {
    const card = row();
    const told = vi.fn();
    render(<><ApprovalCard row={card} onDecided={told} /><UndoToast /></>);
    fireEvent.click(once());
    expect(posts()).toHaveLength(0);
    expect(told).not.toHaveBeenCalled();
    expect(screen.getByTestId("approval-record").textContent).toContain("allowing once");
    expect(screen.queryByRole("button", { name: /^Allow once/ })).toBeNull();
    const toast = screen.getByTestId("undo-toast");
    expect(toast.getAttribute("role")).toBe("status");
    expect(toast.textContent).toContain("Allowing once");
    expect(toast.textContent).not.toMatch(/Allowed/);
    expect(toast.textContent).toContain("Read your GitHub profile");

    await tick(HOLD_MS - 1);
    expect(posts()).toHaveLength(0);
    await tick(1);
    expect(posts()).toHaveLength(1);
    expect(posts()[0]).toEqual([`/approvals/${idOf(card)}/decide`, { method: "POST", body: { decision: "approve", scope: "once", content_sha256: String(idOf(card)).padStart(64, "0") } }]);
    expect(told).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("undo-toast")).toBeNull();
    await tick(HOLD_MS * 2);
    expect(posts()).toHaveLength(1);
  });

  it("moves focus to the record line at the tap: the verbs that held it are gone, and a keyboard is not left on nothing", () => {
    render(<><ApprovalCard row={row()} /><UndoToast /></>);
    once().focus();
    fireEvent.click(once());
    expect(document.activeElement).toBe(screen.getByTestId("approval-record"));
  });

  it("Undo within the time sends nothing, tells nobody it was decided, and gives the card its buttons back", async () => {
    const card = row();
    const told = vi.fn();
    const outcome = vi.fn();
    render(<><ApprovalCard row={card} onDecided={told} onTap={(_verb, how) => void how.then(outcome)} /><UndoToast /></>);
    fireEvent.click(once());
    await tick(HOLD_MS - 1);
    fireEvent.click(undo());
    await tick(HOLD_MS * 3);
    expect(posts()).toHaveLength(0);
    expect(told).not.toHaveBeenCalled();
    expect(outcome).toHaveBeenCalledWith("undone");
    expect(screen.queryByTestId("undo-toast")).toBeNull();
    expect(screen.queryByTestId("approval-record")).toBeNull();
    expect(once().hasAttribute("disabled")).toBe(false);
    // and the card can be decided again, the second time for good
    fireEvent.click(once());
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
  });

  it("holds a Deny the same way, and sends the deny", async () => {
    const card = row();
    render(<><ApprovalCard row={card} /><UndoToast /></>);
    fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ }));
    expect(screen.getByTestId("undo-toast").textContent).toContain("Denying");
    expect(screen.getByTestId("undo-toast").textContent).not.toMatch(/Denied/);
    expect(screen.getByTestId("undo-toast").textContent).toMatch(/^Denying · \S/);          // one space before the dot, not two and not none
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
    expect((posts()[0]![1] as { body: { decision: string } }).body.decision).toBe("deny");
  });

  it("never posts twice for two copies of one card, a repeated key, or a second tap during the hold", async () => {
    const card = row();
    render(<><ApprovalCard row={card} /><ApprovalCard row={card} /><UndoToast /></>);
    const [first, second] = screen.getAllByRole("button", { name: /^Allow once/ });
    fireEvent.click(first!);
    // The second copy reads the hold: it has no buttons to press and says what the first did.
    expect(screen.queryAllByRole("button", { name: /^Allow once/ })).toHaveLength(0);
    expect(screen.getAllByTestId("approval-record")).toHaveLength(2);
    fireEvent.click(second!);
    fireEvent.keyDown(screen.getAllByTestId("approval-record")[0]!, { key: "y" });
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
    expect(screen.queryByTestId("undo-toast")).toBeNull();
  });

  it("holds on after its card is gone from the page, and posts at its time", async () => {
    const card = row({ trace_id: null });
    const { unmount } = render(<><ApprovalCard row={card} /><UndoToast /></>);
    fireEvent.click(once());
    unmount();
    expect(posts()).toHaveLength(0);
    render(<UndoToast />);
    expect(screen.getByTestId("undo-toast")).toBeTruthy();
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
  });

  it("puts a card with no conversation back when the page remounts it during the hold, as held", async () => {
    const card = row({ trace_id: null, session_id: null });
    const first = render(<ApprovalCard row={card} />);
    fireEvent.click(once());
    first.unmount();
    render(<ApprovalCard row={card} />);
    expect(screen.queryByRole("button", { name: /^Allow once/ })).toBeNull();
    expect(screen.getByTestId("approval-record").textContent).toContain("allowing once");
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
  });

  it("sends the tap when the page leaves, once, with the fingerprint the card showed and keepalive, and the toast is gone", async () => {
    const card = row();
    render(<><ApprovalCard row={card} /><UndoToast /></>);
    fireEvent.click(once());
    await tick(HOLD_MS - 1);
    expect(posts()).toHaveLength(0);
    act(() => { window.dispatchEvent(new Event("pagehide")); });
    await tick(HOLD_MS * 3);
    expect(posts()).toHaveLength(1);
    const [path, init] = posts()[0]! as [string, { keepalive?: boolean; body: Record<string, unknown> }];
    expect(path).toBe(`/approvals/${idOf(card)}/decide`);
    expect(init.keepalive).toBe(true);
    expect(init.body).toEqual({ decision: "approve", scope: "once", content_sha256: String(idOf(card)).padStart(64, "0") });
    expect(screen.queryByTestId("undo-toast")).toBeNull();
  });

  it("sends an ordinary request, with no keepalive, when the four seconds simply run out", async () => {
    const card = row();
    render(<><ApprovalCard row={card} /><UndoToast /></>);
    fireEvent.click(once());
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
    expect((posts()[0]![1] as { keepalive?: boolean }).keepalive).toBeUndefined();
  });

  it("does not hold Always allow: it posts at the tap, because the server's warning is its answer", async () => {
    const card = row();
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.endsWith("/decide") ? { id: idOf(card), decided: true, decision: "approved" } : []));
    render(<><ApprovalCard row={card} /><UndoToast /></>);
    fireEvent.click(screen.getByTestId("approval-more"));
    fireEvent.click(screen.getByRole("button", { name: /^Always allow/ }));
    await tick(0);
    expect(posts()).toHaveLength(1);
    expect(screen.queryByTestId("undo-toast")).toBeNull();
  });

  it("brings the buttons back with the reason when the post, after the hold, fails; the next tap is held again", async () => {
    const card = row();
    mocks.api.mockRejectedValueOnce(new ApiError(503, "the gateway is down"));
    render(<><ApprovalCard row={card} /><UndoToast /></>);
    fireEvent.click(once());
    await tick(HOLD_MS + READBACK_GAP_MS + 100);                 // the hold, then the two reads of the card that say it is still waiting
    expect(posts()).toHaveLength(1);
    expect(screen.getByRole("alert").textContent).toContain("the gateway is down");
    fireEvent.click(once());
    expect(posts()).toHaveLength(1);
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(2);
  });
});

describe("the toast", () => {
  const cards = () => [row({ sentence: "First call" }), row({ sentence: "Second call" })];

  it("is a status with a real Undo button that takes focus, and names the key", () => {
    render(<><ApprovalCard row={row()} /><UndoToast /></>);
    fireEvent.click(once());
    const button = undo();
    expect(button.tagName).toBe("BUTTON");
    expect(button.getAttribute("aria-keyshortcuts")).toBe("Control+Z Meta+Z");
    button.focus();
    expect(document.activeElement).toBe(button);
    expect(within(screen.getByRole("status")).getByRole("button", { name: "Undo" })).toBe(button);
  });

  it("makes room under the page while a hold is up, so the toast on a phone covers no verb, and gives it back when the hold goes", async () => {
    const room = () => document.documentElement.style.getPropertyValue("--hold-h");
    render(<><ApprovalCard row={row()} /><UndoToast /></>);
    expect(room()).toBe("");
    fireEvent.click(once());
    expect(room()).not.toBe("");
    fireEvent.click(undo());
    expect(room()).toBe("");
    fireEvent.click(once());
    expect(room()).not.toBe("");
    await tick(HOLD_MS);
    expect(room()).toBe("");
  });

  it("is taken back by Ctrl+Z or ⌘Z from wherever focus is, newest first, and shows the one before it", async () => {
    const [a, b] = cards();
    render(<><ApprovalCard row={a} /><ApprovalCard row={b} /><UndoToast /></>);
    fireEvent.click(screen.getAllByRole("button", { name: /^Allow once/ })[0]!);
    fireEvent.click(screen.getAllByRole("button", { name: /^Allow once/ })[0]!);
    expect(screen.getByTestId("undo-toast").textContent).toContain("Second call");

    expect(fireEvent.keyDown(document.body, { key: "z", ctrlKey: true })).toBe(false);
    expect(screen.getByTestId("undo-toast").textContent).toContain("First call");
    expect(screen.getAllByRole("button", { name: /^Allow once/ })).toHaveLength(1);

    fireEvent.keyDown(document.body, { key: "Z", metaKey: true });
    expect(screen.queryByTestId("undo-toast")).toBeNull();
    await tick(HOLD_MS * 2);
    expect(posts()).toHaveLength(0);
  });

  it("leaves the chord to a text field's own undo, and to the browser when nothing is held", async () => {
    render(<><textarea aria-label="draft" /><ApprovalCard row={row()} /><UndoToast /></>);
    expect(fireEvent.keyDown(document.body, { key: "z", ctrlKey: true })).toBe(true);
    fireEvent.click(once());
    expect(fireEvent.keyDown(screen.getByLabelText("draft"), { key: "z", ctrlKey: true })).toBe(true);
    expect(fireEvent.keyDown(document.body, { key: "z" })).toBe(true);
    expect(fireEvent.keyDown(document.body, { key: "z", ctrlKey: true, shiftKey: true })).toBe(true);
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
  });

  it("draws its call as text: a character that acts is written out", () => {
    render(<><ApprovalCard row={row({ sentence: "Read‮moc.evil" })} /><UndoToast /></>);
    fireEvent.click(once());
    expect(within(screen.getByTestId("undo-toast")).getByTitle(/character that acts/)).toBeTruthy();
  });

  it("rises once as entry 14 of the motion budget", () => {
    render(<><ApprovalCard row={row()} /><UndoToast /></>);
    fireEvent.click(once());
    expect(screen.getByTestId("undo-toast").className).toContain("toast-in");
  });
});

describe("the Approvals page", () => {
  function open(pending: ReturnType<typeof row>[]) {
    mocks.api.mockImplementation((path: string) => {
      const id = Number(/\/approvals\/(\d+)\/decide/.exec(path)?.[1]);
      if (!Number.isNaN(id)) return Promise.resolve(landed(id));
      if (path.startsWith("/approvals?state=history")) return Promise.resolve({ items: [], total: 0, limit: 25, cursor: null });
      if (path === "/waiting/plans") return Promise.resolve([]);
      return Promise.resolve(pending);
    });
    return render(
      <MemoryRouter initialEntries={["/approvals"]}>
        <Routes><Route path="/approvals" element={<><Approvals /><UndoToast /></>} /></Routes>
      </MemoryRouter>);
  }
  const chosen = () => Number(screen.getByTestId("queue-detail").getAttribute("data-approval"));
  const read = () => { vi.setSystemTime(Date.now() + 2 * READ_MS); };

  it("moves to the next card at the tap, comes back to the card on Undo with nothing sent, and decides it for good the second time", async () => {
    const [newer, older] = [row({ requested_at: 9_000 }), row({ requested_at: 1_000 })];
    open([older, newer]);
    await tick(0);
    expect(chosen()).toBe(idOf(newer));
    read();
    fireEvent.click(within(screen.getByTestId("queue-detail")).getByRole("button", { name: /^Allow once/ }));
    await tick(0);
    expect(chosen()).toBe(idOf(older));
    expect(posts()).toHaveLength(0);

    fireEvent.click(undo());
    await tick(0);
    expect(chosen()).toBe(idOf(newer));
    expect(within(screen.getByTestId("queue-detail")).getByRole("button", { name: /^Allow once/ }).hasAttribute("disabled")).toBe(false);
    await tick(HOLD_MS * 2);
    expect(posts()).toHaveLength(0);

    read();
    fireEvent.click(within(screen.getByTestId("queue-detail")).getByRole("button", { name: /^Allow once/ }));
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
    expect((posts()[0]![0] as string)).toBe(`/approvals/${idOf(newer)}/decide`);
  });

  it("keeps a card that is held in the list, marked with what was tapped, until its answer reads it off", async () => {
    const [a, b] = [row({ requested_at: 9_000 }), row({ requested_at: 1_000 })];
    open([a, b]);
    await tick(0);
    read();
    fireEvent.click(within(screen.getByTestId("queue-detail")).getByRole("button", { name: /^Allow once/ }));
    await tick(0);
    const items = screen.getAllByTestId("queue-item");
    expect(items).toHaveLength(2);
    expect(within(items[0]!).getByTestId("queue-held").textContent).toMatch(/allowing once/i);
    expect(within(items[1]!).queryByTestId("queue-held")).toBeNull();
    fireEvent.click(undo());
    await tick(0);
    expect(screen.queryByTestId("queue-held")).toBeNull();
  });

  it("works through the queue on Y, Y, the keys the card answers to in the chat, while each decide is held", async () => {
    const [a, b] = [row({ requested_at: 9_000 }), row({ requested_at: 1_000 })];
    open([a, b]);
    await tick(0);
    read();
    fireEvent.keyDown(document.body, { key: "y" });
    await tick(0);
    expect(chosen()).toBe(idOf(b));
    // The card put in front of you without your own key is read before a key decides it.
    read();
    fireEvent.keyDown(document.body, { key: "y" });
    await tick(HOLD_MS);
    expect(posts().map(([path]) => path)).toEqual([`/approvals/${idOf(a)}/decide`, `/approvals/${idOf(b)}/decide`]);
  });
});

describe("the hold and its toast, at their edges", () => {
  it("waits while the pointer is over the toast or Undo has focus, and sends once the rest of its time has run when both are gone", async () => {
    render(<><ApprovalCard row={row()} /><UndoToast /></>);
    fireEvent.click(once());
    await tick(1000);
    const toast = screen.getByTestId("undo-toast");
    fireEvent.pointerEnter(toast);
    await tick(HOLD_MS * 3);
    expect(posts()).toHaveLength(0);
    fireEvent.focus(undo());
    fireEvent.pointerLeave(toast);
    await tick(HOLD_MS * 3);
    expect(posts()).toHaveLength(0);                        // the pointer is gone and Undo still has focus
    fireEvent.blur(undo());
    await tick(HOLD_MS - 1000 - 1);
    expect(posts()).toHaveLength(0);
    await tick(1);
    expect(posts()).toHaveLength(1);
  });

  it("does not leave a hold waiting when the toast it was waiting on is replaced", async () => {
    const [a, b] = [row({ sentence: "First call" }), row({ sentence: "Second call" })];
    render(<><ApprovalCard row={a} /><ApprovalCard row={b} /><UndoToast /></>);
    fireEvent.click(screen.getAllByRole("button", { name: /^Allow once/ })[0]!);
    fireEvent.pointerEnter(screen.getByTestId("undo-toast"));
    fireEvent.click(screen.getAllByRole("button", { name: /^Allow once/ })[0]!);   // the toast now shows the second hold, and the first toast is gone with its pointer
    await tick(HOLD_MS * 2);
    expect(posts()).toHaveLength(2);
  });

  it("says Already sent when Undo is pressed in the instant after the time ran out", async () => {
    render(<><ApprovalCard row={row()} /><UndoToast /><SaidToast /></>);
    fireEvent.click(once());
    const button = undo();
    await act(async () => { vi.advanceTimersByTime(HOLD_MS); button.click(); });
    expect(posts()).toHaveLength(1);
    expect(screen.getByTestId("said-toast").textContent).toContain("Already sent");
  });

  it("refuses a second decide on a card whose Always allow is still on its way", async () => {
    const card = row();
    mocks.api.mockImplementation(() => new Promise(() => {}));
    render(<><ApprovalCard row={card} /><ApprovalCard row={card} /><UndoToast /></>);
    fireEvent.click(screen.getAllByTestId("approval-more")[0]!);
    fireEvent.click(screen.getAllByRole("button", { name: /^Always allow/ })[0]!);
    fireEvent.click(screen.getAllByRole("button", { name: /^Allow once/ })[1]!);
    await tick(HOLD_MS);
    expect(posts()).toHaveLength(1);
    expect((posts()[0]![1] as { body: { scope: string } }).body.scope).toBe("always");
  });
});
