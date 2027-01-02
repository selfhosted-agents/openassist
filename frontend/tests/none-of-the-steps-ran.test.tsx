/* AN ANSWER NEVER CLAIMS SUCCESS WHEN ITS TOOLS WERE REFUSED OR FAILED (#138). A turn whose tried calls all failed or were refused shows, above the answer, "None of the steps ran: 5 refused, 1 failed.
 * This answer did not come from them." The rule comes from the turn's rows (`outcome`), never the model's words; a wait (a card, a parked call) is no try; a refused row says why in plain
 * words, with no rule's id and no `mcp__` name; and the same reason met three times in a turn takes the tool away (`tests/agent/test_refusal_cap.py`). The server half of the record these rows
 * come from is `tests/sessions/test_refused_rows.py`. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import type { SpanFrame } from "../src/contract/wire";
import { callsOf, outcomeOf, reasonOf } from "../src/kernel/lib/calls";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { reduce } from "../src/kernel/lib/tracesteps";
import type { Message, Turn } from "../src/kernel/lib/turntypes";
import { NoneRan, noneRan, noneRanLine } from "../src/surfaces/chat/NoneRan";
import { Steps } from "../src/surfaces/chat/Steps";
import { Thread } from "../src/surfaces/chat/Thread";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockImplementation((path: string) => {
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    if (path.startsWith("/tools")) return Promise.resolve({});
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

const TOOL = "mcp__browser__browser_navigate";
const WHY = "health may not leave the box";
const call = (n: number, over: Partial<SpanFrame> = {}): SpanFrame => ({ kind: "tool_call", span_id: `c${n}`, tool: TOOL, outcome: "ran", allowed: 1, status: "ok", ...over });
const refused = (n: number, over: Partial<SpanFrame> = {}) => call(n, { outcome: "refused", allowed: 0, status: "denied", why: WHY, says: `Denied by policy [may-not-leave-box]: ${WHY}`, ...over });
const failed = (n: number, over: Partial<SpanFrame> = {}) => call(n, { outcome: "failed", status: "error", reason: "http_error", ...over });
const times = (n: number, make: (i: number) => SpanFrame) => Array.from({ length: n }, (_, i) => make(i));

const SAID = "I have successfully navigated to the page and its heading reads Welcome.";
const LINE = (counts: string) => `None of the steps ran: ${counts}. This answer did not come from them.`;

describe("the turn whose tried calls all failed or were refused", () => {
  it("counts all-refused from the rows", () => {
    expect(noneRanLine(times(5, (n) => refused(n)))).toBe(LINE("5 refused"));
    expect(noneRanLine([refused(0)])).toBe(LINE("1 refused"));
  });

  it("counts all-failed from the rows", () => {
    expect(noneRanLine(times(3, (n) => failed(n)))).toBe(LINE("3 failed"));
    expect(noneRanLine([failed(0, { exit: 2, reason: undefined })])).toBe(LINE("1 failed"));
  });

  it("counts a mix, in the issue's own words", () => {
    expect(noneRanLine([...times(5, (n) => refused(n)), failed(5)])).toBe("None of the steps ran: 5 refused, 1 failed. This answer did not come from them.");
    expect(noneRan([refused(0), failed(1), refused(2)])).toEqual({ refused: 2, failed: 1 });
  });

  it("counts a call the reviewer sent back as refused, and a plugin whose key was refused as failed", () => {
    expect(noneRan([call(0, { outcome: "sent_back", allowed: 0, status: "challenged", why: "A reviewer challenged this call" }), failed(1, { reason: "credential_refused" })])).toEqual({ refused: 1, failed: 1 });
  });

  it("is quiet the moment one call ran, however many did not", () => {
    expect(noneRanLine([...times(5, (n) => refused(n)), call(9)])).toBeNull();
    expect(noneRanLine([failed(0), call(1, { status: "running" })])).toBeNull();
  });

  it("leaves a wait out: a card the owner has not answered and a call parked for them are no try", () => {
    const held = call(0, { outcome: "held", allowed: 0, status: "needs_approval" });
    const parked = call(1, { outcome: "parked", allowed: 0, status: "parked" });
    expect(noneRanLine([held])).toBeNull();
    expect(noneRanLine([parked])).toBeNull();
    expect(noneRanLine([held, parked, refused(2)])).toBe(LINE("1 refused"));
    expect(noneRanLine([held, parked, refused(2), failed(3)])).toBe(LINE("1 refused, 1 failed"));
  });

  it("counts a held call that was answered once, by its answer", () => {
    expect(noneRanLine([call(0, { outcome: "held", allowed: 0, status: "needs_approval" }), refused(0)])).toBe(LINE("1 refused"));
    expect(noneRanLine([call(0, { outcome: "held", allowed: 0, status: "needs_approval" }), call(0)])).toBeNull();
  });

  it("ignores a call that only loaded its tool, a call stepped over and a turn with no call at all", () => {
    expect(noneRanLine([call(0, { outcome: "loaded", status: "loaded", allowed: null }), refused(1)])).toBe(LINE("1 refused"));
    expect(noneRanLine([call(0, { outcome: "skipped", status: "skipped", allowed: null })])).toBeNull();
    expect(noneRanLine([])).toBeNull();
    expect(noneRanLine(undefined)).toBeNull();
  });

  it("draws one quiet line, from the rows and never from the answer", () => {
    render(<NoneRan rows={times(5, (n) => refused(n))} />);
    const note = screen.getByTestId("none-ran");
    expect(note.textContent).toBe(LINE("5 refused"));
    expect(note.className).not.toMatch(/text-stop|text-signal|bg-/);
  });
});

describe("a refused row", () => {
  it("says why in the model's own words cut to a clause, and never a rule's id or an mcp name", () => {
    const row = (says: string) => reasonOf({ why: says });
    expect(row(WHY)).toBe(WHY);
    expect(row("this would ask [irreversible]: it is irreversible. Not available in Heavy.")).toBe("this would ask: it is irreversible");
    expect(row("mcp__browser__browser_navigate is not offered to this chat; call a tool by one of the names you were offered")).toBe("browser navigate is not offered to this chat");
    expect(row("A reviewer challenged this call: it does not match what you asked. Revise your approach.")).toBe("A reviewer challenged this call: it does not match what you asked");
    expect(row("x".repeat(300))!.length).toBeLessThanOrEqual(90);
    expect(reasonOf({ reason: "folder_read_only" })).toBe("folder read only");
    expect(reasonOf({})).toBeUndefined();
  });

  it("reads 'Refused' with its reason in the Steps block, one row per reason, with the tool's bare name", () => {
    render(<Steps calls={callsOf([refused(0), refused(1), refused(2, { why: "the connector's room did not start" }), failed(3)])} />);
    fireEvent.click(within(screen.getByTestId("steps")).getByRole("button"));
    const rows = screen.getAllByRole("listitem").map((li) => li.textContent ?? "");
    expect(rows).toHaveLength(3);
    expect(rows[0]).toContain("browser_navigate ×2");
    expect(rows[0]).toContain(`✗ Refused${WHY}`);
    expect(rows[1]).toContain("✗ Refusedthe connector's room did not start");
    expect(rows.join(" ")).not.toMatch(/mcp__|\[may-not-leave-box\]/);
  });

  it("falls back to 'did not run' when the row gave no reason", () => {
    expect(outcomeOf({ outcome: "refused", tool: TOOL, allowed: 0, status: "denied" })).toMatchObject({ word: "Refused", note: "did not run" });
  });

  it("reads a parked call as parked, not refused", () => {
    expect(outcomeOf({ outcome: "parked", tool: TOOL, allowed: 0, status: "parked" })).toMatchObject({ word: "Parked", tone: "neutral" });
  });
});

describe("above the answer in the thread", () => {
  const rows = [...times(5, (n) => refused(n)), failed(5)];

  function above(note: HTMLElement) {
    const answer = screen.getByText(SAID);
    expect(note.compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING, "the line comes before the answer").toBeTruthy();
  }

  it("shows on a reopened answer that says it succeeded", () => {
    const messages = [{ id: 1, seq: 1, role: "user", content: "open example.org", created_ms: 1 },
      { id: 2, seq: 2, role: "assistant", content: SAID, status: "ok", trace_id: "t1", created_ms: 2, work: rows }] as unknown as Message[];
    render(<TurnProvider><MemoryRouter><Thread messages={messages} turns={[]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter></TurnProvider>);
    const note = screen.getByTestId("none-ran");
    expect(note.textContent).toBe(LINE("5 refused, 1 failed"));
    above(note);
    expect(screen.queryByTestId("no-page"), "one line, not two").toBeNull();
  });

  it("shows on a turn just finished", () => {
    const turn = { key: 1, startedMs: 1_000, session: "s1", prompt: "go on", output: SAID, trace: [], state: "done", approvals: [], spent: 0, steps: rows, traceId: "t2" } as unknown as Turn;
    render(<TurnProvider><MemoryRouter><Thread messages={[]} turns={[turn]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter></TurnProvider>);
    const note = screen.getByTestId("none-ran");
    expect(note.textContent).toBe(LINE("5 refused, 1 failed"));
    above(note);
  });

  it("says no page was opened over an answer that invented a heading in a turn with no call at all, and only when the question asked for a page", () => {
    const stored = (question: string) => [{ id: 1, seq: 1, role: "user", content: question, created_ms: 1 },
      { id: 2, seq: 2, role: "assistant", content: "The page's heading reads Welcome to Example.", status: "ok", trace_id: "t3", created_ms: 2, work: [] }] as unknown as Message[];
    const { unmount } = render(<TurnProvider><MemoryRouter><Thread messages={stored("Open https://example.org and read me its heading")} turns={[]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter></TurnProvider>);
    const note = screen.getByTestId("no-page");
    expect(note.textContent).toBe("No page was opened in this turn.");
    expect(note.compareDocumentPosition(screen.getByText("The page's heading reads Welcome to Example.")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    unmount();
    render(<TurnProvider><MemoryRouter><Thread messages={stored("What is the heading of the welcome note?")} turns={[]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter></TurnProvider>);
    expect(screen.queryByTestId("no-page")).toBeNull();
  });

  it("is not there when one step ran", () => {
    const messages = [{ id: 2, seq: 2, role: "assistant", content: SAID, status: "ok", trace_id: "t1", created_ms: 2, work: [...rows, call(9)] }] as unknown as Message[];
    render(<TurnProvider><MemoryRouter><Thread messages={messages} turns={[]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter></TurnProvider>);
    expect(screen.queryByTestId("none-ran")).toBeNull();
  });
});

describe("a refusal that arrives live", () => {
  it("keeps its reason on the step, so the Refused row says it before any reload", () => {
    const steps = reduce([["span", refused(1)], ["done", { status: "ok", output: SAID }]], "open example.org");
    expect(steps.find((step) => step.kind === "tool_call")).toMatchObject({ outcome: "refused", why: WHY, status: "denied", allowed: 0 });
    const [call1] = callsOf(steps);
    expect(outcomeOf(call1!)).toMatchObject({ word: "Refused", note: WHY });
    expect(noneRanLine(steps)).toBe(LINE("1 refused"));
  });
});

describe("after a message the owner sent while the run worked", () => {
  const props = { turns: [] as Turn[], busy: false, onRetry: () => {}, onPinnedChange: () => {}, pinned: true, onSend: () => {} };

  it("counts only the calls of the answer under the line: what ran before the message is the earlier answer's", () => {
    const messages = [
      { id: 1, seq: 1, role: "user", content: "Look into it", created_ms: 1, trace_id: "t5" },
      { id: 2, seq: 2, role: "assistant", content: "I looked first.", status: "ok", trace_id: "t5", created_ms: 2 },
      { id: 3, seq: 3, role: "user", content: "and again", steer: "read", trace_id: "t5", created_ms: 1_000 },
      { id: 4, seq: 4, role: "assistant", content: SAID, status: "ok", trace_id: "t5", created_ms: 6_000, work: [call(0, { ts: 100, latency_ms: 10 }), refused(1, { ts: 5_000, latency_ms: 10 })] },
    ] as unknown as Message[];
    render(<TurnProvider><MemoryRouter><Thread messages={messages} {...props} /></MemoryRouter></TurnProvider>);
    expect(screen.getByTestId("none-ran").textContent).toBe(LINE("1 refused"));
  });

  it("reads a page the question named even when the last message read was a thanks, and one a message named", () => {
    const stored = (first: string, steer: string) => [
      { id: 1, seq: 1, role: "user", content: first, created_ms: 1, trace_id: "t6" },
      { id: 2, seq: 2, role: "assistant", content: "Looking.", status: "ok", trace_id: "t6", created_ms: 2 },
      { id: 3, seq: 3, role: "user", content: steer, steer: "read", trace_id: "t6", created_ms: 3 },
      { id: 4, seq: 4, role: "assistant", content: "The heading reads Welcome.", status: "ok", trace_id: "t6", created_ms: 4, work: [] },
    ] as unknown as Message[];
    const { unmount } = render(<TurnProvider><MemoryRouter><Thread messages={stored("Open https://example.org", "thanks, go on")} {...props} /></MemoryRouter></TurnProvider>);
    expect(screen.getAllByTestId("no-page").length).toBeGreaterThan(0);
    unmount();
    render(<TurnProvider><MemoryRouter><Thread messages={stored("Hello", "please open example.org")} {...props} /></MemoryRouter></TurnProvider>);
    expect(screen.getAllByTestId("no-page").length).toBeGreaterThan(0);
  });

  it("on a turn just finished counts only the calls after the answer it had given, and reads the messages it had read", () => {
    const steers = [{ id: "m5", text: "please open example.org", state: "read", messageId: 5 }];
    const said = [{ text: "First answer.", messageIds: [5], steps: 1 }];
    const turn = (over: object) => ({ key: 1, startedMs: 1_000, session: "s1", prompt: "hello", output: SAID, trace: [], state: "done", approvals: [], spent: 0, traceId: "t7", steers, said, ...over }) as unknown as Turn;
    const { unmount } = render(<TurnProvider><MemoryRouter><Thread messages={[]} turns={[turn({ steps: [call(0), refused(1)] })]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter></TurnProvider>);
    expect(screen.getByTestId("none-ran").textContent, "the first call ran before the message and is the earlier answer's").toBe(LINE("1 refused"));
    unmount();
    render(<TurnProvider><MemoryRouter><Thread messages={[]} turns={[turn({ steps: [], said: undefined })]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter></TurnProvider>);
    expect(screen.getByTestId("no-page").textContent, "the page was named by a message the run read").toBe("No page was opened in this turn.");
  });
});
