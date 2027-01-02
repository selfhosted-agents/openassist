/* THE WATCH PAGE (`/chat/<id>/watch/<child>`): the chat's forks and background tasks as a column with where each stands, the one picked
 * beside it with its log, and the only things that can be done about it: Stop a task that is going, see the card of one that waits, open a
 * fork as the chat it is. Every figure is a read; the address names the child, so a reload lands on it.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import WatchPage from "../src/surfaces/chat/WatchPage";

const mocks = vi.hoisted(() => ({ api: vi.fn(), follow: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api, follow: mocks.follow,
}));

const T0 = 1_000_000;
const task = (over: Record<string, unknown>) => ({
  trace_id: "t-run", title: "Dry-run prune on node1", status: "running", parent_trace_id: "p1", waiting: false, started: T0, ended: null, model: "m", cost: 0.004, ...over,
});
const CHILDREN = {
  forks: [{ id: "f1", title: "Research: vzdump prune options", forked_at_message: 2, updated_ms: T0 + 5, snippet: "Reads three docs pages.", live: null }],
  tasks: [task({}), task({ trace_id: "t-done", title: "Size VM 201 disks", status: "ok", ended: T0 + 5_000, cost: 0.002 }),
          task({ trace_id: "t-wait", title: "Start VM 201", status: "needs_approval", waiting: true, cost: 0 })],
};
const CHAT = { id: "s1", title: "Backup retention fix", space: "homelab",
               messages: [{ id: 1, seq: 0, role: "user", content: "q" }, { id: 2, seq: 1, role: "assistant", content: "a", status: "ok" }] };
const TREE = { root: {}, depth_max: 2, subagents: [{ trace_id: "t-wait", status: "needs_approval", scope: null, pending_card: { id: 9, preview: "start_vm on VM 201" } }] };
const TRACE = (id: string) => ({ contract: "trace/2", trace_id: id, status: "ok", started_ts: T0, ended_ts: null, model: "m", steps: [
  { seq: 0, kind: "prompt", ts: T0, text: "Dry-run the prune" },
  { outcome: "ran", seq: 1, kind: "tool_call", ts: T0 + 1000, span_id: "c", parent_id: null, tool: "proxmox.list_tasks", input: null, says: "", allowed: 1, status: "ok", latency_ms: 5, step: 1, input_summary: "since Jan 22" }] });

function page(path: string, answers: Record<string, unknown> = {}) {
  mocks.api.mockImplementation((p: string, init?: { method?: string }) => {
    if (init?.method === "POST") return Promise.resolve({});
    if (p in answers) {
      const out = answers[p];
      return out instanceof Error ? Promise.reject(out) : Promise.resolve(out);
    }
    if (p === "/sessions/s1") return Promise.resolve(CHAT);
    if (p === "/sessions/s1/children") return Promise.resolve(CHILDREN);
    if (p === "/runs/p1/subagents") return Promise.resolve(TREE);
    const trace = /^\/runs\/([^/]+)\/trace$/.exec(p);
    return trace ? Promise.resolve(TRACE(trace[1])) : Promise.reject(new Error(`unexpected ${p}`));
  });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/chat/:sessionId/watch/:node?" element={<WatchPage />} /><Route path="*" element={<p>elsewhere</p>} /></Routes>
    </MemoryRouter>);
}

beforeEach(() => { mocks.api.mockReset(); mocks.follow.mockReset(); mocks.follow.mockImplementation(() => new Promise(() => undefined)); });

describe("the page", () => {
  it("is the prototype's: a way back by the chat's name, Watch and its line, the parent then each child, and the one open", async () => {
    page("/chat/s1/watch");
    expect(await screen.findByRole("heading", { name: "Watch" })).toBeTruthy();
    expect(screen.getByText(/what each one is doing, under the parent's grants and budget/)).toBeTruthy();
    expect(screen.getByTestId("back-to-chat").getAttribute("href")).toBe("/chat/s1");
    expect(screen.getByTestId("back-to-chat").textContent).toBe("Backup retention fix");
    const nodes = await screen.findAllByTestId("watch-node");
    expect(nodes.map((n) => n.textContent)).toEqual([
      expect.stringContaining("Research: vzdump prune options"), expect.stringContaining("Dry-run prune on node1"),
      expect.stringContaining("Size VM 201 disks"), expect.stringContaining("Start VM 201")]);
    expect(nodes.map((n) => n.getAttribute("aria-current"))).toEqual([null, "true", null, null]);
    expect(screen.getByText("Parent chat")).toBeTruthy();
    expect(screen.getByText(/Children can't widen what the parent may do/)).toBeTruthy();
  });

  it("opens the child its address names and keeps to it", async () => {
    page("/chat/s1/watch/t-done");
    const detail = await screen.findByTestId("watch-detail");
    await within(detail).findByText(/^Finished · \$0.002 spent/);
    expect(detail.textContent).toContain("Size VM 201 disks");
    expect((await screen.findAllByTestId("watch-node"))[2].getAttribute("href")).toBe("/chat/s1/watch/t-done");
    expect(within(detail).queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("logs a task's calls with the sentinel's verdict, and draws no progress for a task that is still going", async () => {
    page("/chat/s1/watch/t-run");
    const lines = await screen.findAllByTestId("watch-line");
    await waitFor(() => expect(screen.getAllByTestId("watch-line").length).toBe(3));
    const text = screen.getAllByTestId("watch-line").map((l) => l.textContent);
    expect(text[0]).toContain("Asked: Dry-run the prune");
    expect(text[1]).toContain("proxmox.list_tasks · since Jan 22");
    expect(text[1]).toContain("allowed");
    expect(text[2]).toContain("Working…");
    expect(lines.length).toBeGreaterThan(0);
    expect(screen.getByTestId("watch-detail").textContent).not.toMatch(/%|budget/);
  });

  it("stops a task that is going, and says it was asked and not that it stopped", async () => {
    page("/chat/s1/watch/t-run");
    const stop = await screen.findByRole("button", { name: "Stop" });
    expect(stop.className, "Stop is a neutral line button, as the prototype draws it: ending a task is not a refusal or a failure").not.toMatch(/stop/);
    fireEvent.click(stop);
    await screen.findByText("Asked to stop. It ends at its next step.");
    expect(mocks.api).toHaveBeenCalledWith("/runs/t-run/cancel", { method: "POST" });
  });

  it("says a stop that did not land", async () => {
    mocks.api.mockReset();
    page("/chat/s1/watch/t-run");
    mocks.api.mockImplementation((p: string, init?: { method?: string }) => {
      if (init?.method === "POST") return Promise.reject(new Error("the run is over"));
      if (p === "/sessions/s1") return Promise.resolve(CHAT);
      if (p === "/sessions/s1/children") return Promise.resolve(CHILDREN);
      if (p === "/runs/p1/subagents") return Promise.resolve(TREE);
      return Promise.resolve(TRACE("t-run"));
    });
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await screen.findByText("It did not stop: the run is over");
  });

  it("sends a task that waits to its card in the chat, and names what it waits on", async () => {
    page("/chat/s1/watch/t-wait");
    const link = await screen.findByRole("link", { name: "See the card" });
    expect(link.getAttribute("href")).toBe("/chat/s1");
    await screen.findByText(/Waiting on: start_vm on VM 201/);
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("opens a fork as the chat it is, with where it came from", async () => {
    page("/chat/s1/watch/f1");
    const open = await screen.findByRole("link", { name: "Open chat" });
    expect(open.getAttribute("href")).toBe("/chat/f1");
    const lines = screen.getAllByTestId("watch-line").map((l) => l.textContent);
    expect(lines[0]).toContain("Forked from turn 1");
    expect(lines[0]).toContain("its own chat, same space");
    expect(lines[1]).toContain("Reads three docs pages.");
  });

  it("says plainly when there is nothing to watch, and when the chat is not there", async () => {
    page("/chat/s1/watch", { "/sessions/s1/children": { forks: [], tasks: [] } });
    await screen.findByText("No child sessions.");
    cleanup();
    page("/chat/s1/watch", { "/sessions/s1": new ApiError(404, "no such session") });
    await screen.findByText("No such chat.");
  });

  it("says a log that could not be read and does not draw it as empty", async () => {
    page("/chat/s1/watch/t-done", { "/runs/t-done/trace": new Error("boom") });
    await screen.findByText("Its log could not be read.");
  });
});

