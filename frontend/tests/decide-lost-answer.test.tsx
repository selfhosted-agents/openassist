/* A DECIDE WHOSE ANSWER NEVER CAME. The route records the decision and answers once the run's leg is taken up
 * (`resumed: true, status: "running"`), however long the leg runs. This file pins the browser half:
 *
 *  - a leg that runs for minutes is not a failed tap: the answer says `running`, and the record the tap left stays, with no alert and no
 *    verbs, whatever the clock does afterwards;
 *  - an answer that is lost on the way back (the browser's 20 s, a dropped connection) is NOT taken for a tap that failed: the card is
 *    read back, a decided card keeps its record and its verbs stay away, and the decide is posted ONCE (never retried by the card);
 *  - only a card the server says is still waiting gets its verbs back, with the sentence; a card that cannot be read does not offer
 *    them (a second tap would be a second decision asked for), and says to reload.
 *
 * The real `api()` is under these (only `fetch` is stubbed), so the 20 s is the client's own, not a rejection written by hand. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/kernel/lib/api";
import { isHeld } from "../src/kernel/lib/decidehold";
import { answerLost, READBACK_GAP_MS, READBACK_TRIES } from "../src/kernel/lib/decideread";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { DecisionRecords } from "../src/kernel/shell/decisionRecords";

let next = 6100;
/** A pending card the way `GET /approvals` serves it. A new id and trace each call: the card keeps what it was told in module state. */
function card() {
  const id = next++;
  return {
    id, trace_id: `t-lost-${id}`, span_id: `call-${id}`, ns: "work", tool: "web_search", rule: "web-search-asks",
    reason: "It wants to send this search query to the search host shown above.", requested_at: Date.now(),
    input_digest: "today's weather", preview: { kind: "tool_call", tool: "web_search", action: 'search html.duckduckgo.com for "today\'s weather"' },
    risk: "leaves-box", actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), scopes: ["once", "run"],
  } as never;
}
const idOf = (row: unknown) => (row as { id: number }).id;

/** What the server holds for a card after the lost tap: `run` is the run's status beside it, `amended` the call a decided edit carries. */
type World = { post: "hangs" | "drops"; card: "decided" | "denied" | "waiting" | "unreadable" | "expired"; run?: string; amended?: Record<string, unknown> };

const reply = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));

function serve(world: World, row: unknown) {
  const id = idOf(row);
  const fetched = vi.fn((url: string, init: RequestInit = {}) => {
    if (init.method === "POST") {
      if (world.post === "drops") return Promise.reject(new TypeError("Failed to fetch"));
      // THE OLD SHAPE OF THE BUG: a request that never answers, until the client's own 20 s aborts it.
      return new Promise<Response>((_, reject) => {
        init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
      });
    }
    if (world.card === "unreadable") return Promise.reject(new TypeError("Failed to fetch"));
    const decided = world.card === "decided" || world.card === "denied" || world.card === "expired";
    return reply({
      ...(row as object), id, decided_at: decided ? Date.now() : null, scope: null, decided_via: decided ? "single" : null,
      decision: world.card === "decided" ? "approved" : world.card === "denied" ? "denied" : world.card === "expired" ? "expired" : null,
      ...(world.run ? { run_status: world.run } : {}), ...(world.amended ? { amended: world.amended } : {}),
    });
  });
  vi.stubGlobal("fetch", fetched);
  return fetched;
}
const posts = (fetched: ReturnType<typeof serve>) => fetched.mock.calls.filter(([, init]) => (init as RequestInit)?.method === "POST");
const reads = (fetched: ReturnType<typeof serve>, id: number) =>
  fetched.mock.calls.filter(([url, init]) => String(url).endsWith(`/approvals/${id}`) && !(init as RequestInit)?.method);

const once = () => screen.getByRole("button", { name: /^Allow once/ });
/** Time moves and the promises it releases settle. */
const tick = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const mount = (row: unknown) => render(<MemoryRouter><ApprovalCard row={row as never} /></MemoryRouter>);

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("a leg that runs for minutes", () => {
  it("is answered 'running' and the tap stays recorded, with nothing to retry, however long the clock runs", async () => {
    const row = card();
    const fetched = vi.fn(() => reply({ id: idOf(row), decision: "approved", resumed: true, status: "running", trace_id: "t-slow" }));
    vi.stubGlobal("fetch", fetched);
    mount(row);
    fireEvent.click(once());
    await tick(0);
    // The leg outlasts the browser's patience by far; nothing on the card depends on it.
    await tick(5 * 60_000);

    expect(screen.getByTestId("approval-record").textContent).toMatch(/^allowed once · /);
    expect(screen.queryByTestId("approval-dead")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    expect(fetched).toHaveBeenCalledTimes(1);
  });
});

describe("an answer that never came", () => {
  it("a timeout at 20 s is read back: a card that landed keeps its record, the verbs stay away and nothing is posted twice", async () => {
    const row = card();
    const fetched = serve({ post: "hangs", card: "decided" }, row);
    mount(row);
    fireEvent.click(once());

    await tick(19_000);
    expect(screen.getByTestId("approval-record").textContent).toMatch(/^allowing once · /);   // still the tap's own line, in the present tense: nothing is recorded until the server answers
    expect(reads(fetched, idOf(row))).toHaveLength(0);

    await tick(1_100);                                                                         // the client's 20 s has run out
    expect(reads(fetched, idOf(row))).toHaveLength(1);
    expect(screen.getByTestId("approval-record").textContent).toMatch(/^allowed once · /);
    expect(screen.queryByTestId("approval-dead")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
    expect(posts(fetched)).toHaveLength(1);
    await tick(60_000);
    expect(posts(fetched)).toHaveLength(1);
  });

  it("says what is being checked while the read is on its way", async () => {
    const row = card();
    const fetched = serve({ post: "drops", card: "decided" }, row);
    let release: (r: Response) => void = () => {};
    fetched.mockImplementationOnce(() => Promise.reject(new TypeError("Failed to fetch")));
    fetched.mockImplementationOnce(() => new Promise<Response>((resolve) => { release = resolve; }));
    mount(row);
    fireEvent.click(once());
    await tick(0);

    expect(screen.getByTestId("approval-dead").textContent).toMatch(/^sent; no answer yet, checking that it landed · /);
    expect(screen.queryByRole("button")).toBeNull();
    // NO OTHER COPY OF THE CARD, AND NO KEY, CAN POST IT AGAIN while its fate is unknown.
    expect(isHeld(idOf(row))).toBe(true);
    await act(async () => { release(new Response(JSON.stringify({ ...(row as object), decided_at: 1, decision: "approved", scope: null }))); });
    await tick(0);
    expect(screen.getByTestId("approval-record").textContent).toMatch(/^allowed once · /);
    expect(isHeld(idOf(row))).toBe(false);
  });

  it("a card another tab denied reads as denied, not as this tab's tap", async () => {
    const row = card();
    serve({ post: "drops", card: "denied" }, row);
    mount(row);
    fireEvent.click(once());
    await tick(0);

    expect(screen.getByTestId("approval-record").textContent).toMatch(/^denied · /);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("a card that landed while its run is still paused says so, not that it was allowed and is running", async () => {
    const row = card();
    serve({ post: "hangs", card: "decided", run: "needs_approval" }, row);
    mount(row);
    fireEvent.click(once());
    await tick(20_100);

    expect(screen.getByTestId("approval-dead").textContent).toMatch(/^recorded; the run is still paused · /);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("a card the clock closed first says so", async () => {
    const row = card();
    serve({ post: "drops", card: "expired" }, row);
    mount(row);
    fireEvent.click(once());
    await tick(0);

    expect(screen.getByTestId("approval-dead").textContent).toMatch(/^This card was closed before your tap landed\. · /);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("a card the server says is still waiting gets its verbs back, with the sentence", async () => {
    const row = card();
    const fetched = serve({ post: "hangs", card: "waiting" }, row);
    mount(row);
    fireEvent.click(once());
    await tick(21_000 + READBACK_GAP_MS);                         // the client's 20 s, then two reads a gap apart

    expect(screen.getByRole("alert").textContent).toMatch(
      /^timed out after 20s .* \(Nothing was recorded; the card is still waiting\.\)$/);
    expect(once()).toBeTruthy();
    expect(screen.queryByTestId("approval-record")).toBeNull();
    expect(posts(fetched)).toHaveLength(1);                       // the card never retried for the owner
  });

  it("a card read as waiting once is read again before the verbs come back, and a tap that landed in between is kept", async () => {
    const row = card();
    const fetched = serve({ post: "drops", card: "decided" }, row);
    fetched.mockImplementationOnce(() => Promise.reject(new TypeError("Failed to fetch")));
    fetched.mockImplementationOnce(() => reply({ ...(row as object), id: idOf(row), decided_at: null, decision: null, scope: null, decided_via: null }));
    mount(row);
    fireEvent.click(once());
    await tick(0);
    expect(screen.queryByRole("alert")).toBeNull();               // one waiting read is not yet "nothing was recorded"

    await tick(READBACK_GAP_MS + 100);
    expect(reads(fetched, idOf(row))).toHaveLength(2);
    expect(screen.getByTestId("approval-record").textContent).toMatch(/^allowed once · /);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("a card that cannot be read offers no verbs and says to reload", async () => {
    const row = card();
    const fetched = serve({ post: "drops", card: "unreadable" }, row);
    mount(row);
    fireEvent.click(once());
    await tick((READBACK_TRIES - 1) * READBACK_GAP_MS + 100);

    expect(reads(fetched, idOf(row))).toHaveLength(READBACK_TRIES);
    expect(screen.getByTestId("approval-dead").textContent).toMatch(
      /^Sent, but no answer came back and the card could not be read\. Reload to see whether it landed\. · /);
    expect(screen.queryByRole("button")).toBeNull();
    expect(posts(fetched)).toHaveLength(1);
  });

  it("an answer the server gave (a 400) still brings the verbs back at once, with no read", async () => {
    const row = card();
    const fetched = vi.fn(() => reply({ error: "bad_scope", detail: "scope must be once" }, 400));
    vi.stubGlobal("fetch", fetched);
    mount(row);
    fireEvent.click(once());
    await tick(0);

    expect(screen.getByRole("alert").textContent).toContain("scope must be once");
    expect(once()).toBeTruthy();
    expect(fetched).toHaveBeenCalledTimes(1);
  });
});

/** An email the assistant drafted, held for a tap: the card the owner edits before approving. */
const MAIL_ARGS = { to: "marco@example.com", subject: "Re: Saturday meetup", body: "Hey Marco,\n\nCount me in for Saturday.\n\nAlex" };
function mailCard() {
  const id = next++;
  return {
    id, trace_id: `t-mail-${id}`, span_id: `call-${id}`, ns: "memory", tool: "mcp__google-workspace__draft_gmail_message", rule: "plugin-ask",
    requested_at: Date.now(), input_digest: "to marco@example.com", plugin: "google-workspace", kind: "plugin_tool", scopes: ["once", "run", "always"],
    preview: { kind: "tool_call", tool: "mcp__google-workspace__draft_gmail_message", arguments: JSON.stringify(MAIL_ARGS),
      action: `to: ${MAIL_ARGS.to}\nto ${MAIL_ARGS.to} — ${MAIL_ARGS.subject}: ${MAIL_ARGS.body}` },
    risk: "leaves-box", actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "a"), preview_verified: true,
  } as never;
}
/** The card with its editor open and the owner's words in it, and Save and approve tapped. */
function editedAndTapped(row: unknown, onDecided = vi.fn()) {
  render(<MemoryRouter><ApprovalCard row={row as never} onDecided={onDecided} /><DecisionRecords traceId={(row as { trace_id: string }).trace_id} /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Email body" }), { target: { value: "Count me in. Alex" } });
  fireEvent.click(screen.getByRole("button", { name: "Save and approve" }));
  return onDecided;
}

describe("an Always allow on a card another tab decided first", () => {
  /** A plugin tool's card, which has the Always verb. */
  function plugin() {
    const id = next++;
    return {
      id, trace_id: `t-always-${id}`, span_id: `call-${id}`, ns: "work", tool: "mcp__widgets__get_me", rule: "plugin-ask", reason: "an Ask tool holds for you",
      requested_at: Date.now(), input_digest: "call mcp__widgets__get_me", preview: { kind: "tool_call", tool: "mcp__widgets__get_me", action: "mcp__widgets__get_me" },
      risk: "contained", actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
      kind: "plugin_tool", plugin: "widgets", scopes: ["once", "run", "always"],
    } as never;
  }
  const NOT_PENDING = new Response(JSON.stringify({ detail: "that approval is not pending" }), { status: 409 });

  it("is read back and drawn as what the other tab decided, not as a failed save with the verbs back", async () => {
    const row = plugin();
    const fetched = vi.fn((_url: string, init: RequestInit = {}) => init.method === "POST" ? Promise.resolve(NOT_PENDING.clone())
      : reply({ ...(row as object), decided_at: Date.now(), decision: "approved", scope: "run", decided_via: "single" }));
    vi.stubGlobal("fetch", fetched);
    mount(row);
    fireEvent.click(screen.getByTestId("approval-more"));
    fireEvent.click(screen.getByRole("button", { name: /^Always allow/ }));
    await tick(0);
    expect(reads(fetched as never, idOf(row))).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
    // No verb is back: the one button is the record's own words, which open the grant that tap wrote (`GrantChip`).
    expect(screen.queryAllByRole("button").map((b) => b.textContent)).toEqual(["allowed for this task"]);
    expect(screen.getByTestId("approval-record").textContent).toMatch(/^allowed for this task · /);
  });

  it("keeps the failure and the verbs when the server's refusal has a reason of its own", async () => {
    const row = plugin();
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ error: "conflict", detail: "the connector changed under the tap" }), { status: 409 }))));
    mount(row);
    fireEvent.click(screen.getByTestId("approval-more"));
    fireEvent.click(screen.getByRole("button", { name: /^Always allow/ }));
    await tick(0);
    expect(screen.getByRole("alert").textContent).toContain("the connector changed under the tap");
    expect(screen.getByRole("button", { name: /^Always allow/ })).toBeTruthy();
  });
});

describe("an edited email whose answer never came", () => {
  it("is handed on once the read finds it landed, and its record keeps the email it was about", async () => {
    const row = mailCard();
    const fetched = serve({ post: "drops", card: "decided", amended: { ...MAIL_ARGS, body: "Count me in. Alex" } }, row);
    const onDecided = editedAndTapped(row);
    expect(onDecided).not.toHaveBeenCalled();                     // an edit is handed on when the server took it, never at the tap
    await tick(0);

    expect(onDecided).toHaveBeenCalledTimes(1);                   // or chat never follows the leg
    expect(screen.getByTestId("mail-decided").textContent).toContain("marco@example.com");
    expect(screen.queryByRole("button", { name: "Save and approve" })).toBeNull();
    expect(posts(fetched)).toHaveLength(1);
  });

  it("a card another tab approved with other words shows the words that ran, not this tab's edit", async () => {
    const row = mailCard();
    serve({ post: "drops", card: "decided", amended: { ...MAIL_ARGS, body: "Other words. Alex" } }, row);
    editedAndTapped(row);
    await tick(0);

    const shown = screen.getByTestId("mail-decided").textContent ?? "";
    expect(shown).toContain("Other words. Alex");
    expect(shown).not.toContain("Count me in. Alex");
  });

  it("a card another tab approved unedited claims no edit", async () => {
    const row = mailCard();
    serve({ post: "drops", card: "decided" }, row);
    editedAndTapped(row);
    await tick(0);

    expect(screen.queryByText(/Count me in\. Alex/)).toBeNull();
    expect(screen.getAllByTestId("approval-record").map((one) => one.textContent).join(" ")).toMatch(/allowed once · /);
  });

  it("a card still waiting leaves the owner's draft and the verbs, and tells the thread nothing", async () => {
    const row = mailCard();
    serve({ post: "drops", card: "waiting" }, row);
    const onDecided = editedAndTapped(row);
    await tick(READBACK_GAP_MS + 100);

    expect(onDecided).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toMatch(/^Not saved: Failed to fetch \(Nothing was recorded; the card is still waiting\.\)$/);
    expect(screen.queryByTestId("mail-decided")).toBeNull();
    // THE OWNER'S WORDS ARE WHERE THEY WERE LEFT, and the verbs are back.
    expect((screen.getByRole("textbox", { name: "Email body" }) as HTMLTextAreaElement).value).toBe("Count me in. Alex");
    expect(screen.getByRole("button", { name: "Save and approve" })).toBeTruthy();
  });

  it("a card another tab denied reads as denied, with no edit claimed", async () => {
    const row = mailCard();
    serve({ post: "drops", card: "denied" }, row);
    const onDecided = editedAndTapped(row);
    await tick(0);

    expect(onDecided).toHaveBeenCalledTimes(1);                   // the run may be carrying on (a deny skips the call): the thread follows it
    expect(screen.queryByTestId("mail-decided")).toBeNull();      // and the owner's edit is not claimed over a decision the owner did not take
    expect(screen.getAllByTestId("approval-record").map((one) => one.textContent).join(" ")).toMatch(/denied · /);
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("which failures are an answer that never came", () => {
  it("is the browser's own timeout, a dropped connection and a gateway's 5xx, and nothing the server said", () => {
    expect(answerLost(new ApiError(0, "timed out after 20s"))).toBe(true);
    expect(answerLost(new TypeError("Failed to fetch"))).toBe(true);
    expect(answerLost(new ApiError(502, "bad gateway"))).toBe(true);
    expect(answerLost(new ApiError(504, "gateway timeout"))).toBe(true);
    expect(answerLost(new ApiError(409, "that approval is not pending"))).toBe(false);
    expect(answerLost(new ApiError(400, "bad scope"))).toBe(false);
    expect(answerLost(new Error("something of the caller's own"))).toBe(false);
  });
});
