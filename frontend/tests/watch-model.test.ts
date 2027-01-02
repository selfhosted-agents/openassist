/* THE WATCH PAGE'S NODES AND LOG (`watchModel.ts`): what a task and a fork are called, where each stands, which one the page opens on, and
 * the log a task's trace makes: what it was asked, each call with the sentinel's verdict, the page reader's read, what it reported, and a
 * live line while it goes. A figure that is not known (a running task's progress) is not in any of it. */
import { describe, expect, it } from "vitest";

import type { TraceStep } from "../src/contract/wire";
import { traceRows } from "../src/surfaces/chat/traceRows";
import type { Children, Task, TaskRun } from "../src/surfaces/chat/children";
import { chosen, forkLog, nodesOf, runLine, runState, runTitle, stateOf, taskLine, taskLog } from "../src/surfaces/chat/watchModel";

const task = (over: Partial<Task> = {}): Task => ({
  trace_id: "t1", title: "Dry-run prune on node1", status: "running", parent_trace_id: "p", waiting: false, started: 1_000, ended: null,
  model: "m", cost: 0.004, ...over,
});

describe("where a task stands", () => {
  it.each([
    ["queued", "running"], ["running", "running"], ["needs_approval", "waiting"], ["needs_spec", "waiting"], ["ok", "done"],
    ["cancelled", "stopped"], ["error", "failed"], ["denied", "failed"], ["budget_exceeded", "failed"], ["abandoned", "failed"],
  ])("%s is %s", (status, state) => expect(stateOf(status)).toBe(state));

  it("is said in a line with how long it took and what it cost, and a running one claims no progress", () => {
    expect(taskLine(task())).toBe("Running · $0.004");
    expect(taskLine(task({ status: "ok", ended: 101_000, cost: 0.002 }))).toBe("Done · 1m 40s · $0.002");
    expect(taskLine(task({ status: "needs_approval", cost: 0 }))).toBe("Waiting for you");
    expect(taskLine(task({ status: "budget_exceeded", cost: 0 }))).toBe("Stopped at its budget");
    expect(taskLine(task())).not.toMatch(/%|of \$|budget/);
  });
});

describe("the nodes", () => {
  const children: Children = {
    forks: [{ id: "f1", title: "Fork of triage", forked_at_message: 4, updated_ms: 5, snippet: "Notes on vzdump.", live: null }],
    tasks: [task({ trace_id: "a", status: "ok", ended: 2_000 }), task({ trace_id: "b" }), task({ trace_id: "c", title: "", status: "needs_approval" })],
    task_runs: [],
  };

  it("lists the forks, then the tasks in the order they started, each under its own name", () => {
    expect(nodesOf(children).map((n) => [n.kind, n.id, n.state])).toEqual([
      ["fork", "f1", "done"], ["task", "a", "done"], ["task", "b", "running"], ["task", "c", "waiting"]]);
    expect(nodesOf(children)[0].line).toBe("Notes on vzdump.");
    expect(nodesOf(children)[3].title).toBe("a background task");
  });

  it("opens on the one asked for, else the first that is going, else the first", () => {
    const nodes = nodesOf(children);
    expect(chosen(nodes, "c")?.id).toBe("c");
    expect(chosen(nodes, undefined)?.id).toBe("b");
    expect(chosen(nodes, "nope")?.id).toBe("b");
    expect(chosen(nodes.filter((n) => n.state !== "running"), undefined)?.id).toBe("f1");
    expect(chosen([], undefined)).toBeUndefined();
  });

  it("says a fork that is working or waiting", () => {
    const live = (l: "local" | "paused") => nodesOf({ forks: [{ ...children.forks[0], live: l }], tasks: [], task_runs: [] })[0].state;
    expect([live("local"), live("paused")]).toEqual(["running", "waiting"]);
  });
});

describe("a task's log", () => {
  const steps: TraceStep[] = [
    { seq: 0, kind: "prompt", ts: 1_000, text: "Dry-run the prune on node1\nthen report" },
    { seq: 1, kind: "model_call", ts: 1_100, span_id: "m1", parent_id: null, provider: "ollama-local", model: "llama3.2:3b", tier: null, tokens_in: 900, tokens_out: 312,
      cache_read: 0, cost: 0, allowed: 1, latency_ms: 200, status: "ok", local: true, purpose: "reader" },
    { seq: 2, kind: "tool_call", ts: 1_200, span_id: "c1", parent_id: null, tool: "proxmox.list_tasks", input: null, says: "", outcome: "ran", allowed: 1, status: "ok", latency_ms: 20, step: 1,
      input_summary: "vzdump since Jan 22" },
    { outcome: "refused", seq: 3, kind: "tool_call", ts: 1_300, span_id: "c2", parent_id: null, tool: "proxmox.start_vm", input: null, says: "", allowed: 0, status: "ok", latency_ms: 5, step: 2 },
    { seq: 4, kind: "answer", ts: 1_400, text: "Simulated prune for VM 101, 102.\nAll fine.", status: "ok" },
  ];
  const log = (running = false, scope: { name: string } | null = null) =>
    taskLog(steps, traceRows(steps, "quiet").rows, { scope } as never, running);

  it("reads what it was asked, each call with how it was decided, the page reader, and the report", () => {
    expect(log().map((l) => [l.text, l.verdict])).toEqual([
      ["Asked: Dry-run the prune on node1", "the chat's grants"],
      ["page reader · llama3.2:3b · local", "capped answer, 312 tokens"],
      ["proxmox.list_tasks · vzdump since Jan 22", "allowed"],
      ["proxmox.start_vm", "refused"],
      ["Reported: Simulated prune for VM 101, 102.", "done"],
    ]);
    expect(log().find((l) => l.text === "proxmox.start_vm")?.stop).toBe(true);
  });

  it("says a narrowed task was narrowed, and a running one ends in a live line", () => {
    expect(log(false, { name: "reader" })[0].verdict).toBe("narrowed to reader");
    const going = log(true);
    expect(going[going.length - 1]).toMatchObject({ live: true, at: null, verdict: "running" });
    expect(log().some((l) => l.live)).toBe(false);
  });

  it("reports in plain words, never the answer's Markdown or its source marks", () => {
    const report: TraceStep[] = [{ seq: 0, kind: "answer", ts: 1_000, text: "**System Information** [8]\n- **OS**: Linux", status: "ok" }];
    expect(taskLog(report, [], null, false).map((l) => l.text)).toEqual(["Reported: System Information"]);
  });

  it("is only the live line for a task that has recorded nothing yet", () => {
    expect(taskLog([], [], null, true).map((l) => l.text)).toEqual(["Working…"]);
    expect(taskLog([], [], null, false)).toEqual([]);
  });
});

describe("a fork's log", () => {
  const fork = { id: "f1", title: "x", forked_at_message: 4, updated_ms: 5_000, snippet: "Notes.", live: null };
  it("says where it came from and what it last said", () => {
    expect(forkLog(fork, 4, "homelab").map((l) => [l.text, l.verdict])).toEqual([
      ["Forked from turn 4", "its own chat, same space"], ["Notes.", "last said"]]);
    expect(forkLog({ ...fork, snippet: null }, null, null).map((l) => l.text)).toEqual(["Forked from an answer"]);
  });
});

describe("the nights of a standing task the chat made", () => {
  const night = (over: Partial<TaskRun> = {}): TaskRun => ({
    trace_id: "task-leg:n1", task: "nightly_backup_check", status: "ok", started: 1_000, ended: 61_000, cost: 0, waiting: false, parked: { open: 0, total: 0 }, ...over,
  });
  const none: Children = { forks: [], tasks: [], task_runs: [] };

  it("is a node of its own kind, named without the prefix as the prototype's Watch column does, parked while the sentinel's files hold a card for it", () => {
    const [node] = nodesOf({ ...none, task_runs: [night({ parked: { open: 1, total: 1 }, waiting: true })] });
    expect([node.kind, node.id, node.title, node.state]).toEqual(["run", "task-leg:n1", "Nightly backup check", "parked"]);
    expect(runTitle(night())).toBe("Task run: Nightly backup check");
    expect(node.line.endsWith(" · 1 card parked for morning")).toBe(true);
    expect(node.line.length).toBeGreaterThan(" · 1 card parked for morning".length);   // the night's own day leads it
  });

  it("says how it ended once nothing waits, and how many cards it left that were dealt with", () => {
    expect(runLine(night())).toBe("Done · 1m 0s");
    expect(runLine(night({ parked: { open: 0, total: 2 } }))).toBe("Done · 1m 0s · 2 cards parked");
    expect(runLine(night({ parked: { open: 2, total: 2 } }))).toBe("2 cards parked for morning");
    expect(runState(night({ status: "error" }))).toBe("failed");
    expect(runState(night({ status: "running", ended: null }))).toBe("running");
    expect(runState(night({ status: "cancelled" }))).toBe("stopped");
  });

  it("goes after the forks and the tasks, in the order they started, and a chat that made none has none", () => {
    const nodes = nodesOf({ forks: [], tasks: [task({ trace_id: "t" })], task_runs: [night(), night({ trace_id: "task-leg:n2" })] });
    expect(nodes.map((n) => [n.kind, n.id])).toEqual([["task", "t"], ["run", "task-leg:n1"], ["run", "task-leg:n2"]]);
    expect(nodesOf(none)).toEqual([]);
  });

  it("draws a step the sentinel kept for the morning as waiting on the owner, never as a failure", () => {
    const steps: TraceStep[] = [
      { seq: 0, kind: "prompt", ts: 1, text: "Check the backups" },
      { outcome: "parked", seq: 1, kind: "tool_call", ts: 2, span_id: "c", parent_id: null, tool: "proxmox.start_vm", input: null, says: "", allowed: 1, status: "parked", latency_ms: 5, step: 1, input_summary: "VM 201" } as TraceStep];
    const log = taskLog(steps, traceRows(steps, "quiet").rows, null, false);
    const parked = log.find((l) => l.text.startsWith("proxmox.start_vm"))!;
    expect(parked.verdict).toBe("parked · becomes a morning card");
    expect([parked.wait, parked.stop]).toEqual([true, false]);
  });
});
