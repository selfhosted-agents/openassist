/* A CARD THE OWNER DECIDED IS NOT COUNTED AGAIN: the mark and the badge leave a card at the tap (its hold for Undo), and must not take it back when the hold ends and the decide has been
 * posted but the approvals read has not moved yet (the mark went waiting, rest, then waiting again for about two seconds). The card is answered, as far as the owner can tell, from the tap
 * until the server's list stops naming it; a tap that landed nothing (a refused edit, an answer that never came and was read back as pending) gives it back. The cards are the real ones:
 * `ApprovalCard` makes the tap, the hold and the record. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/kernel/lib/api";
import { dropHolds, HOLD_MS, setHoldMs } from "../src/kernel/lib/decidehold";
import { NeedsYouProvider, useNeedsCards, useNeedsYou } from "../src/kernel/lib/needsyou";
import { setSingleKeys } from "../src/kernel/lib/singlekeys";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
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
    if (path === "/approvals") return Promise.resolve(server.cards);
    if (path === "/parked") return Promise.resolve({ readable: true, cards: [], recent: [], refused: null });
    if (path === "/plugins") return Promise.resolve([]);
    return Promise.resolve([]);
  });
}

async function open() {
  render(<NeedsYouProvider><Probe /><ApprovalCard row={mine as never} /></NeedsYouProvider>);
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
    rev.n += 1;
    await tick(0);
    expect(count()).toBe("0:");
  });

  it("is counted again when the decide landed nothing and the read says it is still pending", async () => {
    serve(() => Promise.reject(new ApiError(409, "That card changed since you saw it.", "changed")));
    await open();
    fireEvent.click(screen.getByRole("button", { name: /^Allow once/ }));
    await tick(HOLD_MS);
    expect(count(), "the tap was refused, the card is waiting").toBe(`1:${mine.id}`);
  });
});
