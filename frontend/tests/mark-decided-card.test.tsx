/* A CARD THE OWNER DECIDED IS NOT COUNTED AGAIN: the mark and the badge leave a card at the tap (its hold for Undo), and must not take it back when the hold ends and the decide has been
 * posted but the approvals read has not moved yet (the mark went waiting, rest, then waiting again for about two seconds). The card is answered, as far as the owner can tell, from the tap
 * until the server's list stops naming it; a tap that landed nothing (a refused edit, an answer that never came and was read back as pending) gives it back. The cards are the real ones:
 * `ApprovalCard` makes the tap, the hold and the record. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/kernel/lib/api";
import { READBACK_GAP_MS, READBACK_TRIES } from "../src/kernel/lib/decideread";
import { dropHolds, HOLD_MS, setHoldMs } from "../src/kernel/lib/decidehold";
import { NeedsYouProvider, useNeedsCards, useNeedsYou } from "../src/kernel/lib/needsyou";
import { setSingleKeys } from "../src/kernel/lib/singlekeys";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { PASSWORD_ASKS } from "../src/kernel/ui/PasswordStep";
import { mocks } from "./kit";

const rev = vi.hoisted(() => ({ n: 0 }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => String(rev.n) }));

const card = (id: number, over: Record<string, unknown> = {}) => ({
  id, trace_id: `t-${id}`, span_id: `c${id}`, ns: "work", tool: "mcp__widgets__get_me", rule: "plugin-ask", reason: "an Ask tool holds for you", requested_at: 1_700_000_000_000 - id,
  input_digest: "call", preview: { kind: "tool_call", tool: "mcp__widgets__get_me", action: "mcp__widgets__get_me()" }, risk: "contained", actionable: true, decided_at: null,
  decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true, kind: "plugin_tool", plugin: "widgets", session_id: "s", scopes: ["once"], run_title: null,
  parent_trace_id: null, sentence: "Read your GitHub profile", ...over,
});

/** What `GET /approvals` answers: the server's list, which a test moves when it wants the server to have decided. */
const server = { cards: [] as ReturnType<typeof card>[] };
/** Each test's card is a new id and trace: a tap's record is kept in module state. */
let next = 100;
let mine = card(next);

const Probe = () => <b data-testid="n">{String(useNeedsYou())}:{useNeedsCards().map((c) => c.id).join(",")}</b>;
const count = () => screen.getByTestId("n").textContent;
const tick = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };

beforeEach(() => {
  vi.useFakeTimers();
  setHoldMs(HOLD_MS);
  setSingleKeys(true);
  rev.n = 0;
  mine = card(++next);
  server.cards = [mine];
  mocks.api.mockReset();
});

afterEach(async () => {
  dropHolds();
  cleanup();
  await tick(HOLD_MS);
  setHoldMs(0);
  vi.useRealTimers();
});

/** The five reads of the shell's number, and the decide, which the test answers. */
function serve(decide: () => Promise<unknown>) {
  mocks.api.mockImplementation((path: string) => {
    if (/\/decide$/.test(path)) return decide();
    if (path === "/approvals") return Promise.resolve([...server.cards]);
    if (path === "/parked") return Promise.resolve({ readable: true, cards: [], recent: [], refused: null });
    if (path === "/plugins") return Promise.resolve([]);
    return Promise.resolve([]);
  });
}

let view: ReturnType<typeof render>;
const tree = () => <NeedsYouProvider><Probe /><ApprovalCard row={mine as never} /></NeedsYouProvider>;
async function open() {
  view = render(tree());
  await tick(0);
}
/** The stream moves: the approvals are read again. */
async function moveStream() {
  rev.n += 1;
  view.rerender(tree());
  await tick(0);
}

describe("a card the owner decided", () => {
  it("is not counted again between the end of its hold and the approvals read that no longer names it", async () => {
    serve(() => Promise.resolve({ id: mine.id, decision: "approved", resumed: false, status: "ok" }));
    await open();
    expect(count()).toBe(`1:${mine.id}`);
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    await tick(0);
    expect(count(), "gone at the tap").toBe("0:");
    await tick(HOLD_MS);
    // the decide is posted and answered; the server has not told the stream yet, so the list still names the card
    expect(mocks.api.mock.calls.filter(([path]) => /\/decide$/.test(path as string))).toHaveLength(1);
    expect(count(), "answered, so not waiting again").toBe("0:");
    // the stream moves, the read comes back without the card
    server.cards = [];
    await moveStream();
    expect(count()).toBe("0:");
  });

  describe("whose tap never got an answer and whose card could not be read back", () => {
    const lost = () => {
      mocks.api.mockImplementation((path: string) => {
        if (/\/decide$/.test(path)) return Promise.reject(new TypeError("Failed to fetch"));
        if (path === `/approvals/${mine.id}`) return Promise.reject(new TypeError("Failed to fetch"));
        if (path === "/approvals") return Promise.resolve([...server.cards]);
        if (path === "/parked") return Promise.resolve({ readable: true, cards: [], recent: [], refused: null });
        return Promise.resolve([]);
      });
    };
    const tapAndLose = async () => {
      await open();
      fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
      await tick(HOLD_MS + (READBACK_TRIES - 1) * READBACK_GAP_MS + 100);
    };

    it("stands as answered until the next read of the approvals, and counts again when that read still lists the card", async () => {
      lost();
      await tapAndLose();
      expect(screen.getByTestId("approval-dead").textContent, "unread: the card says to reload").toMatch(/could not be read/);
      expect(count(), "unknown whether it landed: not counted again on a guess").toBe("0:");
      await moveStream();
      expect(count(), "the next read still lists it: the tap did not land").toBe(`1:${mine.id}`);
    });

    it("stays out of the count when that read no longer lists the card", async () => {
      lost();
      await tapAndLose();
      server.cards = [];
      await moveStream();
      expect(count()).toBe("0:");
    });
  });

  describe("that asks for the password, and goes at the tap with no hold", () => {
    const typed = ["owner", "typed", "this"].join("-");
    const askAndSend = async () => {
      await open();
      fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
      fireEvent.change(screen.getByLabelText(PASSWORD_ASKS), { target: { value: typed } });
      fireEvent.submit(screen.getByTestId("approval-password"));
      await tick(0);
    };

    it("is not counted while the decide is on its way, and is not counted again once it is answered", async () => {
      let answer: (value: unknown) => void = () => {};
      mine = card(mine.id, { password_for: ["once"] });
      server.cards = [mine];
      serve(() => new Promise((resolve) => { answer = resolve; }));
      await askAndSend();
      expect(mocks.api.mock.calls.filter(([path]) => /\/decide$/.test(path as string)), "posted at the tap, with no hold").toHaveLength(1);
      expect(count(), "in flight, so not waiting").toBe("0:");
      await act(async () => { answer({ id: mine.id, decision: "approved", resumed: false, status: "ok" }); });
      await tick(0);
      expect(count(), "answered; the list still names it until the stream moves").toBe("0:");
    });

    it("is counted again when the decide is refused", async () => {
      let refuse: (error: unknown) => void = () => {};
      mine = card(mine.id, { password_for: ["once"] });
      server.cards = [mine];
      serve(() => new Promise((_resolve, reject) => { refuse = reject; }));
      await askAndSend();
      expect(count(), "in flight").toBe("0:");
      await act(async () => { refuse(new ApiError(409, "That card changed since you saw it.", "changed")); });
      await tick(0);
      expect(count(), "refused, the card is waiting again").toBe(`1:${mine.id}`);
    });
  });

  it("is counted again when the decide landed nothing and the read says it is still pending", async () => {
    serve(() => Promise.reject(new ApiError(409, "That card changed since you saw it.", "changed")));
    await open();
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    await tick(HOLD_MS);
    expect(count(), "the tap was refused, the card is waiting").toBe(`1:${mine.id}`);
  });
});
