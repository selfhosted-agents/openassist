/* The helpers a turn started are quiet lines under the answer, as a task list is drawn: its name, where it stands in the safety colours, its step count and how long it has run, and
 * nothing more until it is tapped; opened, the exact brief, what it did in order (and the words it is writing while it runs), its approvals, Stop while it is not over and a small Open
 * full. `?helper=<trace id>` opens one. Driven with the reads the server really sends (`child-reach.json` holds a real node). */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), follow: vi.fn(), runs: { revision: "" } }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api, follow: mocks.follow }));
/* The server's "runs changed" signal, which makes the helpers read again: moved by a test that ends a helper. */
vi.mock("../src/kernel/lib/stream", async (real) => {
  const actual = await real<Record<string, unknown> & { useRevision: (kind: string) => string }>();
  return { ...actual, useRevision: (kind: string) => (kind === "runs" ? mocks.runs.revision : actual.useRevision(kind)) };
});

import type { SubagentNode, TraceStep } from "../src/contract/wire";
import { HelpersBlock } from "../src/surfaces/chat/Helpers";
import reach from "./fixtures/wire/child-reach.json";

const NODE = (over: Partial<SubagentNode>): SubagentNode => ({
  trace_id: "t-kid", parent_trace_id: "t-parent", parent_span_id: "s", title: "Dry-run prune on node1", effort: "standard", status: "ok", model: null,
  provider: null, local: null, why: null, started: 1_000, ended: 3_300, tokens_in: 10, tokens_out: 5, cost: 0, depth: 1, pending_card: null,
  escalated_from: null, ...over });
const call = (seq: number, tool: string, over: Record<string, unknown> = {}): TraceStep => ({
  seq, kind: "tool_call", ts: seq, span_id: `c${seq}`, parent_id: null, tool, input: null, says: "61 items", outcome: "ran", allowed: 1, status: "ok", latency_ms: 5, step: seq,
  input_summary: "items since Jan 22", ...over }) as TraceStep;
const TRACE = (steps: TraceStep[]) => ({ contract: "trace/2", trace_id: "t-kid", status: "ok", started_ts: 1, ended_ts: 2, model: null,
  steps: [{ seq: 0, kind: "prompt", ts: 0, text: "Show what keep-daily=7 would delete.\nDelete nothing." } as TraceStep,
    { seq: 1, kind: "thinking", ts: 1, text: "Simulate it from the backup list." } as TraceStep, ...steps] });

let nodes: SubagentNode[];
let steps: TraceStep[];
beforeEach(() => {
  mocks.runs.revision = "";
  nodes = [NODE({})];
  steps = [call(2, "mcp__proxmox__list_tasks"), call(3, "mcp__proxmox__get_storage", { says: "1.2 of 2.0 TB", input_summary: "pool/backups" })];
  mocks.api.mockReset();
  mocks.follow.mockReset();
  mocks.follow.mockImplementation(() => new Promise(() => {}));
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path.endsWith("/subagents")) return Promise.resolve({ root: NODE({ trace_id: "t-parent", depth: 0 }), depth_max: 2, subagents: nodes });
    if (path.endsWith("/trace")) return Promise.resolve(TRACE(steps));
    if (path.endsWith("/cancel") && init?.method === "POST") return Promise.resolve({});
    return Promise.reject(new Error(`unexpected ${path}`));
  });
});

const draw = (at = "/chat/s1", count = nodes.length) =>
  render(<MemoryRouter initialEntries={[at]}><HelpersBlock traceId="t-parent" count={count} session="s1" /></MemoryRouter>);

describe("a helper's row", () => {
  it("is one quiet line: its name, where it stands, its steps and how long it ran, and is shut", async () => {
    draw();
    const row = await screen.findByTestId("helper");
    await waitFor(() => expect(row.textContent).toContain("2 steps"));
    expect(row.textContent).toContain("Dry-run prune on node1");
    expect(row.textContent).toContain("Done");
    expect(row.textContent).toMatch(/2\.?\d* ?s/);
    expect(row.textContent, "the brief is in the detail, not the line").not.toContain("keep-daily");
    expect(screen.getByTestId("helper-toggle").getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByTestId("helper-detail")).toBeNull();
  });

  it("wears its standing in its own colour: Running blue, Done green, Waiting on you amber, Failed red, and a helper you stopped stays quiet", async () => {
    nodes = [NODE({ trace_id: "a", status: "running" }), NODE({ trace_id: "c", status: "needs_approval", pending_card: { id: 7, preview: "Run a status check on node1?" } }),
      NODE({ trace_id: "b", status: "ok" }), NODE({ trace_id: "d", status: "cancelled" }), NODE({ trace_id: "e", status: "error" })];
    draw();
    fireEvent.click(await screen.findByTestId("helpers-finished"));
    const rows = await waitFor(() => { const found = screen.getAllByTestId("helper"); expect(found).toHaveLength(5); return found; });
    expect(rows.map((r) => r.getAttribute("data-state"))).toEqual(["Running", "Waiting on you", "Done", "Stopped", "Failed"]);
    const tag = (r: HTMLElement, word: string) => within(r).getByText(word).className;
    expect(tag(rows[0]!, "Running")).toContain("text-brand");
    expect(tag(rows[1]!, "Waiting on you")).toContain("text-signal");
    expect(tag(rows[2]!, "Done")).toContain("text-here");
    expect(tag(rows[3]!, "Stopped"), "a stop the owner asked for is not an alarm").not.toContain("text-stop");
    expect(tag(rows[4]!, "Failed")).toContain("text-stop");
  });

  it("opens the helpers still working and folds the finished ones into one line until asked", async () => {
    nodes = [NODE({ trace_id: "a", status: "running", title: "Still going" }), NODE({ trace_id: "b", status: "ok" }),
      NODE({ trace_id: "c", status: "cancelled" }), NODE({ trace_id: "d", status: "error" })];
    draw();
    const fold = await screen.findByTestId("helpers-finished");
    expect(fold.textContent).toBe("3 helpers finished · 1 failed · show");
    expect(screen.getAllByTestId("helper")).toHaveLength(1);
    expect(screen.getByTestId("helper-toggle").getAttribute("aria-expanded"), "a working helper is open").toBe("true");
    expect(screen.getByTestId("helper-detail")).toBeTruthy();
    fireEvent.click(fold);
    expect(screen.getAllByTestId("helper")).toHaveLength(4);
    expect(screen.getByTestId("helpers-finished").textContent).toBe("3 helpers finished · 1 failed · hide");
  });

  it("closes a working helper's detail once it finishes, unless the owner opened it", async () => {
    nodes = [NODE({ status: "running", ended: null })];
    const view = draw();
    await screen.findByTestId("helper-detail");
    nodes = [NODE({ status: "ok" })];
    mocks.runs.revision = "r2";
    view.rerender(<MemoryRouter initialEntries={["/chat/s1"]}><HelpersBlock traceId="t-parent" count={1} session="s1" /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("helper").getAttribute("data-state")).toBe("Done"));
    expect(screen.queryByTestId("helper-detail")).toBeNull();
    expect(screen.queryByTestId("helpers-finished"), "one finished helper is already one line").toBeNull();
  });

  it("keeps a helper the owner opened in view and open once it finishes into a shut fold", async () => {
    nodes = [NODE({ trace_id: "a", status: "running", ended: null, title: "Read by the owner" }), NODE({ trace_id: "b", status: "ok" }), NODE({ trace_id: "c", status: "ok" })];
    const view = draw();
    const toggle = await screen.findByTestId("helper-toggle");
    fireEvent.click(toggle);
    fireEvent.click(toggle);
    nodes = [NODE({ trace_id: "a", status: "ok", title: "Read by the owner" }), nodes[1]!, nodes[2]!];
    mocks.runs.revision = "r3";
    view.rerender(<MemoryRouter initialEntries={["/chat/s1"]}><HelpersBlock traceId="t-parent" count={3} session="s1" /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("helper").getAttribute("data-state")).toBe("Done"));
    expect(screen.getAllByTestId("helper")).toHaveLength(1);
    expect(screen.getByTestId("helper").textContent).toContain("Read by the owner");
    expect(screen.getByTestId("helper-toggle"), "the same row, still open").toBe(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByTestId("helpers-finished").textContent).toBe("3 helpers finished · show");
  });

  it("opens to the exact brief and what it did in order, with Open full to its own page", async () => {
    steps = [...steps, { seq: 4, kind: "answer", ts: 4, text: "Seven would go.", status: "ok" } as TraceStep];
    draw();
    fireEvent.click(await screen.findByTestId("helper-toggle"));
    const detail = within(await screen.findByTestId("helper-detail"));
    expect((await detail.findByTestId("helper-asked")).textContent).toBe("Show what keep-daily=7 would delete.\nDelete nothing.");
    const did = within(detail.getByRole("list", { name: "transcript" })).getAllByRole("listitem");
    expect(did.map((li) => li.getAttribute("data-kind"))).toEqual(["thinking", "tool_call", "tool_call", "answer"]);
    expect(did.map((li) => li.textContent)).toEqual(["Simulate it from the backup list.", "proxmox.list_tasksitems since Jan 2261 items",
      "proxmox.get_storagepool/backups1.2 of 2.0 TB", "Seven would go."]);
    expect(detail.getByTestId("helper-open-full").getAttribute("href")).toBe("/chat/s1/watch/t-kid");
    expect(detail.queryByTestId("helper-stop")).toBeNull();
    expect(detail.queryByTestId("helper-decide")).toBeNull();
    expect(screen.getByTestId("helper-toggle").getAttribute("aria-expanded")).toBe("true");
  });

  it("shows the words it is writing while it runs, as they stream, and again when closed and opened", async () => {
    nodes = [NODE({ status: "running", ended: null })];
    mocks.follow.mockImplementation((_path: string, frame: (name: string, payload: unknown) => void) => {
      frame("delta", { label: "answer", text: "Found 61 " });
      frame("delta", { label: "answer", channel: "thinking", text: "hmm" });
      frame("delta", { label: "answer", text: "items." });
      return new Promise(() => {});
    });
    draw();
    expect((await screen.findByTestId("helper-writing")).textContent).toBe("Found 61 items.");
    fireEvent.click(screen.getByTestId("helper-toggle"));
    fireEvent.click(screen.getByTestId("helper-toggle"));
    expect((await screen.findByTestId("helper-writing")).textContent).toBe("Found 61 items.");
  });

  it("shows the command it is running while it runs, not only once it returns", async () => {
    nodes = [NODE({ status: "running", ended: null })];
    steps = [];
    let push: (name: string, payload: unknown) => void = () => {};
    mocks.follow.mockImplementation((_path: string, frame: (name: string, payload: unknown) => void) => {
      push = frame;
      frame("routed", { model: "m" });
      frame("span", { kind: "model_call", span_id: "m1", provider: "p", model: "m", status: "ok" });
      frame("tool_started", { trace_id: "t-kid", span_id: "c1", tool: "bash", plugin: null, ts: Date.now(), summary: "sleep 40; uptime" });
      return new Promise(() => {});
    });
    draw();
    const going = await screen.findByTestId("helper-going");
    expect(going.textContent).toContain("bash");
    expect(going.textContent).toContain("sleep 40; uptime");
    expect(going.textContent).toContain("running");
    expect(screen.getByTestId("helper-detail").textContent).not.toContain("No step yet");
    expect(screen.getByTestId("helper").textContent).toContain("1 step");
    expect(screen.getByTestId("helper-toggle").textContent!.endsWith(" · bash")).toBe(true);
    // ITS OWN SPAN TAKES ITS PLACE when it ends: one row, with what came back.
    act(() => push("span", { outcome: "ran", kind: "tool_call", span_id: "c1", tool: "bash", status: "ok", allowed: 1, says: "up 7 days", input_summary: "sleep 40; uptime" }));
    await waitFor(() => expect(screen.queryByTestId("helper-going")).toBeNull());
    const did = within(screen.getByRole("list", { name: "transcript" })).getAllByRole("listitem");
    expect(did.map((li) => li.getAttribute("data-kind"))).toEqual(["tool_call"]);
    expect(did[0]!.textContent).toContain("up 7 days");
  });

  it("drops a command the gate held or refused from what it is running", async () => {
    nodes = [NODE({ status: "running", ended: null })];
    steps = [];
    mocks.follow.mockImplementation((_path: string, frame: (name: string, payload: unknown) => void) => {
      frame("routed", { model: "m" });
      frame("tool_started", { trace_id: "t-kid", span_id: "c1", tool: "bash", plugin: null, ts: Date.now(), summary: "rm -rf build" });
      frame("tool_settled", { trace_id: "t-kid", span_id: "c1", ts: Date.now() });
      return new Promise(() => {});
    });
    draw();
    await screen.findByTestId("helper-detail");
    expect(screen.queryByTestId("helper-going")).toBeNull();
  });

  it("offers Stop all while more than one helper is going, asks first, and then asks each to stop", async () => {
    nodes = [NODE({ trace_id: "a", status: "running" }), NODE({ trace_id: "b", status: "queued" }), NODE({ trace_id: "c", status: "ok" })];
    draw();
    fireEvent.click(await screen.findByTestId("helpers-stop-all"));
    expect(screen.getByTestId("helpers-stop-confirm").textContent).toContain("Stop 2 helpers?");
    expect(mocks.api, "one click stops nothing: the owner clicking to look at a helper stopped both").not.toHaveBeenCalledWith("/runs/a/cancel", { method: "POST" });
    fireEvent.click(screen.getByTestId("helpers-stop-all-yes"));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/runs/a/cancel", { method: "POST" }));
    expect(mocks.api).toHaveBeenCalledWith("/runs/b/cancel", { method: "POST" });
    expect(mocks.api).not.toHaveBeenCalledWith("/runs/c/cancel", { method: "POST" });
  });

  it("keeps both helpers going when the owner answers Keep", async () => {
    nodes = [NODE({ trace_id: "a", status: "running" }), NODE({ trace_id: "b", status: "running" })];
    draw();
    fireEvent.click(await screen.findByTestId("helpers-stop-all"));
    fireEvent.click(screen.getByTestId("helpers-stop-all-keep"));
    expect(screen.queryByTestId("helpers-stop-confirm")).toBeNull();
    expect(screen.getByTestId("helpers-stop-all")).toBeTruthy();
    expect(mocks.api).not.toHaveBeenCalledWith("/runs/a/cancel", { method: "POST" });
  });

  it("holds the stop line's place from the first helper, so a second one starting does not slide a control under the pointer", async () => {
    nodes = [NODE({ trace_id: "a", status: "running" })];
    draw();
    expect(await screen.findByTestId("helpers-stop-line")).toBeTruthy();
    expect(screen.queryByTestId("helpers-stop-all"), "one helper has its own Stop in its detail").toBeNull();
  });

  it("offers Stop while it runs, and asks the run to stop", async () => {
    nodes = [NODE({ status: "running" })];
    draw();
    fireEvent.click(await screen.findByTestId("helper-stop"));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/runs/t-kid/cancel", { method: "POST" }));
    expect(await screen.findByText("Asked to stop. It ends at its next step.")).toBeTruthy();
  });

  it("says it was asked to stop only while it is still going: once it has stopped, its row says Stopped", async () => {
    nodes = [NODE({ status: "running" })];
    const view = draw();
    fireEvent.click(await screen.findByTestId("helper-stop"));
    expect(await screen.findByText("Asked to stop. It ends at its next step.")).toBeTruthy();
    nodes = [NODE({ status: "cancelled" })];
    mocks.runs.revision = "r2";
    view.rerender(<MemoryRouter initialEntries={["/chat/s1"]}><HelpersBlock traceId="t-parent" count={1} session="s1" /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("helper").textContent).toContain("Stopped"));
    expect(screen.queryByText("Asked to stop. It ends at its next step.")).toBeNull();
  });

  it("offers Decide while it waits on you, which brings its card in the sheet above the box into view", async () => {
    nodes = [NODE({ status: "needs_approval", pending_card: { id: 7, preview: "Run a status check on node1?" } })];
    const sheet = document.createElement("div");
    sheet.setAttribute("data-testid", "approval-sheet");
    sheet.innerHTML = '<div data-card-id="7"></div>';
    document.body.appendChild(sheet);
    const card = sheet.firstElementChild as HTMLElement;
    card.scrollIntoView = vi.fn();
    draw();
    const detail = within(await screen.findByTestId("helper-detail"));
    expect(detail.getByTestId("helper-card").textContent).toContain("Run a status check on node1?");
    fireEvent.click(detail.getByTestId("helper-decide"));
    expect(card.scrollIntoView).toHaveBeenCalled();
    sheet.remove();
  });

  it("makes Stop and Decide 44 px on a coarse pointer as well as under the phone line", async () => {
    nodes = [NODE({ status: "needs_approval", pending_card: { id: 7, preview: "Run a status check on node1?" } })];
    draw();
    const detail = within(await screen.findByTestId("helper-detail"));
    for (const control of [detail.getByTestId("helper-decide"), detail.getByTestId("helper-stop")]) {
      expect(control.className).toContain("max-nav:h-11");
      expect(control.className).toContain("pointer-coarse:h-11");
    }
  });

  it("says where it ran, Local or Cloud, only once a call recorded it", async () => {
    nodes = [NODE({ trace_id: "a", model: "ollama-local/qwen2.5:7b-instruct", local: true }), NODE({ trace_id: "b", model: "openai/gpt-5", local: false, cost: 0.012 }), NODE({ trace_id: "c", model: "ollama-local/x", local: null })];
    draw();
    fireEvent.click(await screen.findByTestId("helpers-finished"));
    const toggles = await waitFor(() => { const found = screen.getAllByTestId("helper-toggle"); expect(found).toHaveLength(3); return found; });
    toggles.forEach((t) => fireEvent.click(t));
    const wheres = await waitFor(() => { const found = screen.getAllByTestId("helper-detail"); expect(found).toHaveLength(3); return found; });
    expect(within(wheres[0]!).getByTestId("kid-where").textContent).toBe("Local");
    expect(within(wheres[0]!).getByTestId("kid-where").className).toContain("text-here");
    expect(within(wheres[1]!).getByTestId("kid-where").textContent).toBe("Cloud");
    expect(within(wheres[1]!).getByTestId("kid-model").textContent).toBe("gpt-5");
    expect(within(wheres[2]!).queryByTestId("kid-where"), "a call nobody recorded is never called Local").toBeNull();
  });

  it("opens the one the address names (?helper=), and only that one", async () => {
    nodes = [NODE({ trace_id: "a", title: "First" }), NODE({ trace_id: "b", title: "Second" })];
    draw("/chat/s1?helper=b");
    const toggles = await waitFor(() => { const found = screen.getAllByTestId("helper-toggle"); expect(found).toHaveLength(2); return found; });
    expect(toggles.map((t) => t.getAttribute("aria-expanded"))).toEqual(["false", "true"]);
  });

  it("reads the node the server really sends: a helper on openai says Cloud", async () => {
    nodes = [reach.node as unknown as SubagentNode];
    draw();
    fireEvent.click(await screen.findByTestId("helper-toggle"));
    expect((await screen.findByTestId("kid-where")).textContent).toBe("Cloud");
    expect(screen.getByTestId("kid-model").textContent).toBe("gpt-5");
  });

  it("draws nothing for a spawn the sandbox refused (the read found no helper), and says when the helpers could not be read", async () => {
    nodes = [];
    const first = draw("/chat/s1", 1);
    await waitFor(() => expect(mocks.api).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByTestId("helpers")).toBeNull());
    first.unmount();
    mocks.api.mockImplementation(() => Promise.reject(new Error("down")));
    draw("/chat/s1", 1);
    expect(await screen.findByText("The helpers could not be read.")).toBeTruthy();
  });
});
