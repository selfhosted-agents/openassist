/* A NIGHT OF A STANDING TASK ON THE WATCH PAGE (`/chat/<id>/watch/<trace>`): the chat made the task, so its runs are the chat's children. The header says what the
 * night did in the prototype's words ("Finished · 1 step parked for you"), the one thing to do about it is the morning card, and the log ends on the step the
 * sentinel kept, drawn as waiting on the owner (amber), never as a failure. What waits is the sentinel's own list; the run's row cannot raise it. */
import { render, screen, within, act, renderHook } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import WatchPage from "../src/surfaces/chat/WatchPage";
import { useWatchedSteps } from "../src/surfaces/chat/WatchDetail";

const mocks = vi.hoisted(() => ({ api: vi.fn(), follow: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api, follow: mocks.follow }));

const T0 = 1_000_000;
const night = (over: Record<string, unknown>) => ({
  trace_id: "task-leg:n1", task: "nightly_backup_check", status: "ok", started: T0, ended: T0 + 60_000, cost: 0, waiting: false, parked: { open: 0, total: 0 }, ...over,
});
const CHAT = { id: "s1", title: "Backup retention fix", messages: [{ id: 1, seq: 0, role: "user", content: "q" }, { id: 2, seq: 1, role: "assistant", content: "a", status: "ok" }] };
const TRACE = (id: string) => ({ contract: "trace/2", trace_id: id, status: "ok", started_ts: T0, ended_ts: null, model: "m", steps: [
  { seq: 0, kind: "prompt", ts: T0, text: "After the 3am backup, check every guest finished" },
  { outcome: "ran", seq: 1, kind: "tool_call", ts: T0 + 1000, span_id: "c1", parent_id: null, tool: "proxmox.get_storage", input: null, says: "", allowed: 1, status: "ok", latency_ms: 5, step: 1, input_summary: "node1" },
  { outcome: "parked", seq: 2, kind: "tool_call", ts: T0 + 2000, span_id: "c2", parent_id: null, tool: "proxmox.start_vm", input: null, says: "", allowed: 1, status: "parked", latency_ms: 5, step: 2, input_summary: "VM 201" }] });
const PARKED = (cards: unknown[]) => ({ version: 1, readable: true, says: "", waiting: cards.length, cards, recent: [], refused: { count: 0, items: [] } });

let children: Record<string, unknown>;
let parked: unknown;

function open(path: string) {
  mocks.api.mockImplementation((p: string) => {
    if (p === "/sessions/s1") return Promise.resolve(CHAT);
    if (p === "/sessions/s1/children") return Promise.resolve(children);
    if (p === "/parked") return parked instanceof Error ? Promise.reject(parked) : Promise.resolve(parked);
    if (p === "/approvals") return Promise.resolve([]);
    const trace = /^\/runs\/([^/]+)\/trace$/.exec(p);
    return trace ? Promise.resolve(TRACE(decodeURIComponent(trace[1]))) : Promise.reject(new Error(`unexpected ${p}`));
  });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/chat/:sessionId/watch/:node?" element={<WatchPage />} /><Route path="*" element={<p>elsewhere</p>} /></Routes>
    </MemoryRouter>);
}

beforeEach(() => {
  mocks.api.mockReset();
  mocks.follow.mockReset();
  mocks.follow.mockImplementation(() => new Promise(() => undefined));
  children = { forks: [], tasks: [], task_runs: [night({ parked: { open: 1, total: 1 }, waiting: true })] };
  parked = PARKED([{ id: "park-0", approval_id: 42, run_trace: "task-leg:n1", task: "nightly_backup_check" }]);
});

describe("a night that parked a step", () => {
  it("is a node tagged Parked, named as the prototype names it, and the page opens on it", async () => {
    open("/chat/s1/watch");
    const [node] = await screen.findAllByTestId("watch-node");
    expect(node.textContent).toContain("Nightly backup check");
    expect(node.textContent).not.toContain("Task run");        // the column leaves the prefix off; the detail's head says it
    expect(node.textContent).toContain("1 card parked for morning");
    expect(within(node).getByText("Parked").className).toContain("text-signal");
    expect(node.getAttribute("aria-current")).toBe("true");
    expect(node.getAttribute("href")).toBe("/chat/s1/watch/task-leg%3An1");
  });

  it("says Finished · 1 step parked for you and sends the owner to the card that waits", async () => {
    open("/chat/s1/watch/task-leg%3An1");
    const detail = await screen.findByTestId("watch-detail");
    await within(detail).findByText(/^Finished · 1 step parked for you/);
    expect(detail.textContent).toContain("Task run: Nightly backup check");
    const link = await within(detail).findByRole("link", { name: "See morning card" });
    expect(link.getAttribute("href")).toBe("/approvals?card=42");
    expect(within(detail).queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("ends its log on the step the sentinel kept, waiting on the owner and not failed", async () => {
    open("/chat/s1/watch/task-leg%3An1");
    const lines = await screen.findAllByTestId("watch-line");
    await screen.findByText(/parked · becomes a morning card/);
    const kept = screen.getAllByTestId("watch-line").find((l) => l.textContent?.includes("proxmox.start_vm"))!;
    const verdict = within(kept).getByText("parked · becomes a morning card");
    expect(verdict.className).toContain("text-signal");
    expect(verdict.className).not.toContain("text-stop");
    expect(lines.length).toBeGreaterThan(0);
  });

  it("falls back to Today when the list of cards cannot say which card is this night's", async () => {
    parked = new Error("the sentinel's folder could not be read");
    open("/chat/s1/watch/task-leg%3An1");
    const link = await screen.findByRole("link", { name: "See morning card" });
    expect(link.getAttribute("href")).toBe("/today");
  });
});

describe("a night that parked nothing, or whose cards were dealt with", () => {
  it("says how many cards it left once nothing waits, with no button", async () => {
    children = { forks: [], tasks: [], task_runs: [night({ parked: { open: 0, total: 2 } })] };
    open("/chat/s1/watch/task-leg%3An1");
    const detail = await screen.findByTestId("watch-detail");
    await within(detail).findByText(/^Finished · 2 cards parked/);
    expect(within(detail).queryByRole("link", { name: "See morning card" })).toBeNull();
    expect(within((await screen.findAllByTestId("watch-node"))[0]).getByText("Done")).toBeTruthy();
  });

  it("draws the step it kept as history, not as waiting, once the card for it was dealt with", async () => {
    children = { forks: [], tasks: [], task_runs: [night({ parked: { open: 0, total: 1 } })] };
    open("/chat/s1/watch/task-leg%3An1");
    await screen.findByText(/parked · becomes a morning card/);
    const verdict = within(screen.getAllByTestId("watch-line").find((l) => l.textContent?.includes("proxmox.start_vm"))!).getByText("parked · becomes a morning card");
    expect(verdict.className).not.toContain("text-signal");
    expect(verdict.className).not.toContain("text-stop");
  });

  it("offers Stop to a night still going and no card", async () => {
    children = { forks: [], tasks: [], task_runs: [night({ status: "running", ended: null })] };
    open("/chat/s1/watch/task-leg%3An1");
    expect(await screen.findByRole("button", { name: "Stop" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "See morning card" })).toBeNull();
    expect((await screen.findByTestId("watch-detail")).textContent).toContain("Running now");
  });

  it("draws a night that failed in red, which is for failure and nothing else", async () => {
    children = { forks: [], tasks: [], task_runs: [night({ status: "error" })] };
    open("/chat/s1/watch/task-leg%3An1");
    const [node] = await screen.findAllByTestId("watch-node");
    expect(within(node).getByText("Failed").className).toContain("text-stop");
    await screen.findByText(/Ended without its answer/);
  });
});

describe("steps retry", () => {
  type FrameHandler = (name: string, payload: unknown) => void;
  const TRACE = { contract: "trace/2", trace_id: "t1", status: "running", steps: [{ seq: 0, kind: "prompt", ts: 1, text: "check the backups" }] };
  const flush = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

  beforeEach(() => {
    vi.useFakeTimers();
    mocks.api.mockReset();
    mocks.follow.mockReset();
    mocks.api.mockResolvedValue(TRACE);
  });
  afterEach(() => { vi.useRealTimers(); });

  describe("a running task whose stream drops", () => {
    it("is followed again after a pause, and its steps are the replay's", async () => {
      let call = 0;
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        call += 1;
        if (call === 1) throw new Error("network changed");
        onFrame("accepted", { trace_id: "t1" });
        onFrame("span", { kind: "tool_call", span_id: "c1", trace_id: "t1", tool: "proxmox.get_storage", ts: 2, outcome: "ran", allowed: 1,
                          status: "ok", latency_ms: 5, step: 1, says: "" });
        await new Promise(() => undefined);
      });
      const { result } = renderHook(() => useWatchedSteps("t1", "running"));
      await flush(0);
      expect(mocks.follow).toHaveBeenCalledTimes(1);

      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(2);
      expect(result.current.steps?.some((step) => step.kind === "tool_call")).toBe(true);
    });

    it("asks again when the stream ends without the task's ending, and waits longer each time it does", async () => {
      mocks.follow.mockResolvedValue(undefined);
      renderHook(() => useWatchedSteps("t1", "running"));
      await flush(0);
      expect(mocks.follow).toHaveBeenCalledTimes(1);
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(2);
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(2);       // the second pause is two seconds
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(3);
    });

    it("does not take a replay, or a ping, for the stream having worked: a stream that replays and ends is still waited on longer each time", async () => {
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("accepted", { trace_id: "t1" });
        onFrame("ping", { ts: 1 });
        onFrame("span", { kind: "tool_call", span_id: "c1", trace_id: "t1", tool: "proxmox.get_storage", ts: 2, outcome: "ran", allowed: 1,
                          status: "ok", latency_ms: 5, step: 1, says: "" });
      });
      renderHook(() => useWatchedSteps("t1", "running"));
      await flush(0);
      expect(mocks.follow).toHaveBeenCalledTimes(1);
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(2);
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(2);       // the second pause is two seconds, not one
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(3);
    });

    it("starts the pauses over once a stream has stayed up a while before it dropped", async () => {
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("ping", { ts: 1 });
        await new Promise<void>((resolve) => { setTimeout(resolve, 40_000); });
        throw new Error("network changed");
      });
      renderHook(() => useWatchedSteps("t1", "running"));
      await flush(40_000);                                  // the first stream has held 40 s and drops
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(2);
      await flush(40_000);                                  // the second holds as long: its pause is a second again, not two
      await flush(1_000);
      expect(mocks.follow).toHaveBeenCalledTimes(3);
    });

    it("stops asking once the stream has given the task its ending, and reads the stored trace instead", async () => {
      mocks.follow.mockImplementation(async (_path: string, onFrame: FrameHandler) => {
        onFrame("done", { status: "ok", output: "finished", trace_id: "t1" });
      });
      renderHook(() => useWatchedSteps("t1", "running"));
      await flush(0);
      const reads = mocks.api.mock.calls.length;
      await flush(60_000);
      expect(mocks.follow).toHaveBeenCalledTimes(1);
      expect(mocks.api.mock.calls.length).toBe(reads);
      expect(reads).toBeGreaterThanOrEqual(2);              // the first read, and the one after the stream ended
    });

    it("does not follow a task that is not going, or keep asking once it is left", async () => {
      mocks.follow.mockRejectedValue(new Error("down"));
      renderHook(() => useWatchedSteps("t1", "ok"));
      await flush(10_000);
      expect(mocks.follow).not.toHaveBeenCalled();

      const going = renderHook(() => useWatchedSteps("t2", "running"));
      await flush(0);
      going.unmount();
      const calls = mocks.follow.mock.calls.length;
      await flush(60_000);
      expect(mocks.follow.mock.calls.length).toBe(calls);
    });
  });
});
