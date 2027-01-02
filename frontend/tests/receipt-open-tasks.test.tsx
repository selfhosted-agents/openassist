/* A TASK OUTLIVES THE TURN THAT STARTED IT, and the receipt must not say Stayed, "local" over a task that is about to go to the cloud;
 * and Stayed follows where the endpoint is, never the provider's name (item 2).
 *
 * Every row here is a shape the server really sends, read from `fixtures/wire/child-reach.json` (written by `tests/reads/test_child_reach.py`): the frames a turn
 * is watched through (`live`), and the spawn call as the stored thread reads it while its task is waiting, going and over (`stages`). The page reads the thread
 * again when the `sessions` revision moves, which its running-runs count does when a task ends (`test_the_sessions_revision_moves_when_a_task_ends...`), and
 * `mergeThread` hands the stored work of a turn this tab owns to the receipt: the last describe drives that path.
 */
import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { reduce } from "../src/kernel/lib/tracesteps";
import { Thread } from "../src/surfaces/chat/Thread";
import { Timeline } from "../src/surfaces/chat/Timeline";
import { Receipt } from "../src/surfaces/chat/Receipt";
import { TraceBlocks } from "../src/surfaces/chat/TraceBlocks";
import { mergeThread } from "../src/surfaces/chat/merge";
import { openTasks, priceWord, receiptOf, stayed, withStoredReach } from "../src/surfaces/chat/receiptFacts";
import fixture from "./fixtures/wire/child-reach.json";

import type { SpanFrame, TraceStep } from "../src/contract/wire";
import type { Message, Turn } from "../src/kernel/lib/turntypes";

class Watcher { observe() {} disconnect() {} unobserve() {} }

type Stage = "queued" | "running" | "ended";
const asRows = (value: unknown) => value as Parameters<typeof receiptOf>[0];
const line = (stage: Stage) => fixture.stages[stage].work_line as unknown as SpanFrame;
const step = (stage: Stage) => fixture.stages[stage].spawn_step as unknown as TraceStep;

/** The turn as this tab watched it: the parent's own model call, on this machine, and the spawn call whose answer names the task. */
const watched = (model: unknown = fixture.live.model): TraceStep[] => reduce([["span", model], ["span", fixture.live.spawn]], "read the two files");

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === "/providers") return Promise.resolve({ providers: [{ slug: "openai", base_url: "https://api.openai.com/v1" }] });
    if (path === "/sessions/s1/children") return Promise.resolve({ forks: [], tasks: [] });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

function receipt(props: Partial<React.ComponentProps<typeof Timeline>> = {}) {
  return render(<MemoryRouter><Timeline steps={watched()} traceId="t-parent" onInspect={() => {}} model="qwen2.5:7b-instruct" {...props} /></MemoryRouter>);
}
/** The receipt's price cell, "local" or dollars: under Details, in the page either way. */
const price = () => screen.queryAllByTestId("receipt-price").map((cell) => cell.textContent ?? "");

describe("the facts", () => {
  it("count a spawn whose answer names a task as one task nobody has seen end, and a stored count as the whole truth", () => {
    const [, , spawn] = watched();
    expect(openTasks(spawn as never)).toBe(1);
    expect(receiptOf(asRows(watched()), "q", null, false).open).toBe(1);
    expect(openTasks({ ...spawn, unfinished: 0 } as never)).toBe(0);
    expect(openTasks({ ...spawn, unfinished: 2 } as never)).toBe(2);
  });

  it("count none for a spawn the room refused, one held on a card, or one that was denied", () => {
    const [, , spawn] = watched();
    const refused = { ...spawn, says: JSON.stringify({ error: "spawn-no-route", is_error: true, message: "no model" }) };
    expect(openTasks(refused as never)).toBe(0);
    expect(openTasks({ ...spawn, outcome: "held", status: "needs_approval", allowed: 0 } as never)).toBe(0);
    expect(openTasks({ ...spawn, outcome: "refused", allowed: 0, status: "denied" } as never)).toBe(0);
    expect(openTasks({ ...spawn, says: "not json" } as never)).toBe(0);
  });

  it("say Stayed only for a row that says it stayed, never for a provider named ollama", () => {
    expect(stayed({ local: true })).toBe(true);
    expect(stayed({})).toBe(false);
    expect(stayed({ local: false })).toBe(false);
    expect(stayed({ provider: "ollama-local" } as never)).toBe(false);
  });
});

describe("a turn on this machine whose task has not been read", () => {
  it("says no local price, where it used to say Stayed and local over a task about to go to the cloud", () => {
    receipt();
    expect(screen.getByTestId("receipt-stayed").textContent).toContain("ollama-local");
    expect(screen.queryByTestId("receipt-partial"), "a done turn never says partial: the helper rows say a task is going").toBeNull();
    expect(price()).not.toContain("local");
  });

  it("says in a title why a turn that is still running is partial", () => {
    render(<MemoryRouter><Receipt facts={receiptOf([], "m", null, false)} partial /></MemoryRouter>);
    expect(screen.getByTestId("receipt-partial").getAttribute("title")).toMatch(/still going, so these figures may still grow/);
  });

  it("says local when it started no task", () => {
    receipt({ steps: reduce([["span", fixture.live.model]], "q") });
    expect(screen.queryByTestId("receipt-partial")).toBeNull();
    expect(price()).toEqual(["local"]);
  });
});

describe("a re-pointed endpoint", () => {
  it("reads Left, though its slug says ollama-local", () => {
    expect(fixture.live.model_repointed).toHaveProperty("local", false);
    const steps = reduce([["span", fixture.live.model_repointed]], "q");
    expect(receiptOf(asRows(steps), "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: true }]);
    receipt({ steps });
    expect(screen.queryByTestId("receipt-stayed")).toBeNull();
    expect(screen.getByTestId("receipt-left").textContent).toContain("Left this machine:");
    expect(price()).not.toContain("local");
  });

  it("reads Left only for a row that recorded leaving, Stayed only for one that recorded staying, and neither for a stored row that recorded nothing", () => {
    const stored = (over: object) => [{ kind: "model_call", provider: "ollama-local", model: "m", status: "ok", cost: 0, ...over }];
    expect(receiptOf(asRows(stored({ local: false })), "m", null, false).endpoints).toEqual([{ slug: "ollama-local", left: true }]);
    expect(receiptOf(asRows(stored({ local: true })), "m", null, false).endpoints).toEqual([{ slug: "ollama-local", left: false }]);
    const said = receiptOf(asRows(stored({})), "m", null, false);
    expect(said.endpoints).toEqual([{ slug: "ollama-local", left: false, unsaid: true }]);
    expect(said.unsaid).toBe(1);
    expect(priceWord(said, (usd) => "$" + usd)).not.toBe("local");
  });
});

describe("once the stored thread has been read", () => {
  it("a task still waiting to start adds nothing yet, and no local price", () => {
    receipt({ settled: [line("queued")] });
    expect(price()).not.toContain("local");
    expect(screen.queryByTestId("receipt-left")).toBeNull();
  });

  it("a task still going that has reached the cloud says Left with its endpoint and a price, not local", async () => {
    receipt({ settled: [line("running")] });
    expect(price()).not.toContain("local");
    await waitFor(() => expect(screen.getByTestId("receipt-left").textContent).toContain("openai"));
    expect(price()).not.toContain("local");
  });

  it("a task that ended in the cloud settles the receipt: Left with its endpoint, no partial", async () => {
    receipt({ settled: [line("ended")] });
    await waitFor(() => expect(screen.getByTestId("receipt-left").textContent).toContain("api.openai.com"));
    expect(screen.queryByTestId("receipt-partial")).toBeNull();
    expect(screen.getByTestId("receipt-stayed").textContent).toContain("ollama-local");
  });

  it("a task that ended on this machine settles it to local, with nothing left", () => {
    const here = { ...line("ended"), reach: (line("ended").reach ?? []).filter((call) => call.provider === "ollama-local") };
    receipt({ settled: [here] });
    expect(screen.queryByTestId("receipt-partial")).toBeNull();
    expect(screen.queryByTestId("receipt-left")).toBeNull();
    expect(price()).toEqual(["local"]);
  });

  it("settles when the thread is read again after the task ends", async () => {
    const { rerender } = receipt({ settled: [line("running")] });
    expect(price()).not.toContain("local");
    rerender(<MemoryRouter><Timeline steps={watched()} traceId="t-parent" onInspect={() => {}} model="qwen2.5:7b-instruct" settled={[line("ended")]} /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("receipt-left").textContent).toContain("api.openai.com"));
  });

  it("lays the stored count over the matching spawn call by its span and touches nothing else", () => {
    const rows = watched();
    const laid = withStoredReach(rows, [line("running")] as never) as TraceStep[];
    expect(laid[2]).toMatchObject({ unfinished: 1, reach: expect.any(Array) });
    expect(laid[0]).toBe(rows[0]);
    expect(rows[2]).not.toHaveProperty("unfinished");
    expect(withStoredReach(rows, undefined)).toBe(rows);
    expect(withStoredReach(rows, [{ ...line("running"), span_id: "another-call" }] as never)).toBe(rows);
    expect(withStoredReach(rows, [{ ...line("running"), outcome: "held", status: "needs_approval" }] as never)).toBe(rows);
  });
});

describe("a stored trace, read whole", () => {
  const trace = (stage: Stage, model: unknown = fixture.live.model) =>
    [...reduce([["span", model]], "q"), step(stage)] as TraceStep[];

  it("says it is not final and prices what it has so far while a task is not over", () => {
    render(<MemoryRouter><TraceBlocks steps={trace("running")} /></MemoryRouter>);
    const blocks = screen.getByTestId("trace-blocks");
    expect(within(blocks).getByTestId("trace-still-going").textContent).toMatch(/not over, so this is not final/);
    expect(blocks.textContent).toContain("so far");
    // The task's gpt-5 call left this machine and recorded no cost: no price anyone knows, so it is never drawn as $0.
    expect(blocks.querySelector("b")?.textContent).toBe("not priced");
    expect(blocks.textContent).not.toContain("No call is recorded as leaving this machine");
  });

  it("is final once the task is over, and prices a turn that stayed home as local", () => {
    const here = { ...step("ended"), reach: ((step("ended") as { reach: { provider?: string }[] }).reach).filter((call) => call.provider === "ollama-local") };
    render(<MemoryRouter><TraceBlocks steps={[...reduce([["span", fixture.live.model]], "q"), here] as TraceStep[]} /></MemoryRouter>);
    const blocks = screen.getByTestId("trace-blocks");
    expect(within(blocks).queryByTestId("trace-still-going")).toBeNull();
    expect(blocks.textContent).toContain("this turn");
    expect(blocks.querySelector("b")?.textContent).toBe("local");
  });
});

describe("the thread this tab holds", () => {
  const ASKED: Message = { id: 1, seq: 1, role: "user", content: "read the two files", created_ms: 1, trace_id: "t-parent" };
  const stored = (stage: Stage): Message => ({
    id: 2, seq: 2, role: "assistant", content: "Done.", status: "ok", trace_id: "t-parent", created_ms: 2,
    work: [fixture.live.model, { ...fixture.live.spawn, ...line(stage) }] as never,
  });
  const mine = (): Turn => ({
    key: 1, startedMs: 1, session: "s1", prompt: "read the two files", output: "Done.", trace: [], state: "done", approvals: [], spent: 0,
    steps: watched(), traceId: "t-parent", model: "qwen2.5:7b-instruct",
  });

  it("gets the stored work of a turn it owns, from a served row that is not a question or a pause", () => {
    const owned = mergeThread([mine()], [ASKED, stored("running")], "s1", undefined);
    expect(owned.stored.get("t-parent")).toEqual(stored("running").work);
    expect(owned.messages).toEqual([]);
    expect(mergeThread([mine()], [ASKED, { ...stored("running"), status: "needs_approval" }], "s1", undefined).stored.size).toBe(0);
    expect(mergeThread([], [ASKED, stored("running")], "s1", undefined).stored.size).toBe(0);
  });

  it("settles the receipt under the answer when the thread is read again after the task ended", async () => {
    const draw = (stage: Stage) => {
      const merged = mergeThread([mine()], [ASKED, stored(stage)], "s1", undefined);
      return (
        <MemoryRouter initialEntries={["/chat/s1"]}>
          <Thread messages={merged.messages} turns={merged.shown} stored={merged.stored} busy={false} onRetry={vi.fn()} onPinnedChange={() => {}} pinned session="s1" />
        </MemoryRouter>);
    };
    const { rerender } = render(draw("running"));
    expect(price()).not.toContain("local");
    expect(price()).not.toContain("local");
    rerender(draw("ended"));
    await waitFor(() => expect(screen.getByTestId("receipt-left").textContent).toContain("api.openai.com"));
    await waitFor(() => expect(screen.getByTestId("receipt-left").textContent).toContain("api.openai.com"));
  });
});

describe("the receipt's words", () => {
  it("never says partial once the turn is done, and folds the model and where it went into Details on a phone", () => {
    const facts = receiptOf([], "qwen", null, false);
    const { rerender } = render(<MemoryRouter><Receipt facts={{ ...facts, left: ["web"], fetched: true, pages: ["example.com"] }} partial={false} /></MemoryRouter>);
    expect(screen.queryByTestId("receipt-partial")).toBeNull();
    expect(screen.getByTestId("receipt-model").className).toContain("max-nav:hidden!");
    expect(screen.getByTestId("receipt-left").className).toContain("max-nav:hidden!");
    rerender(<MemoryRouter><Receipt facts={{ ...facts, left: ["web"], fetched: true, pages: ["example.com"] }} partial={false} detailed /></MemoryRouter>);
    expect(screen.getByTestId("receipt-model").className ?? "").not.toContain("hidden");
    expect(screen.getByTestId("receipt-left").className).not.toContain("hidden");
  });
});
