/* THE WATCH PAGE'S NODES AND LOG, as pure functions over what the server read: the conversation's forks and background tasks
 * (`children.ts`), and a task's trace steps. Nothing here fetches or draws.
 *
 * A NODE IS ONE OF THREE REAL THINGS: a background task a turn started (a run, named by its trace id), a conversation forked from this one
 * (named by its own id), or a night of a standing task this conversation made (`run`, named by its occurrence's trace id, linked by the task's
 * `made_in_session`, which the door stamped and which is only a link). What a run says it parked is the sentinel's files' count, never a row's.
 *
 * A FIGURE THAT IS NOT KNOWN IS NOT DRAWN. A running task has no progress: nothing records how far through its work it is, so the bar is
 * drawn only once a task has ended; and no budget is shown, because the read carries none.
 */
import type { SubagentNode, TraceStep } from "../../contract/wire";
import { formatDuration, usd } from "../../kernel/lib/format";
import { clockOrDate } from "../../kernel/ui/clock";
import { OUTCOMES } from "../../kernel/lib/calls";
import { MORNING, taskTitle } from "../../kernel/lib/morning";
import { clock24 } from "../../kernel/ui/clock";
import { plainText } from "../../kernel/ui/Markdown";
import type { TraceRow } from "../../kernel/lib/traceshape";

import type { Children, Task, TaskRun } from "./children";
import type { Fork } from "./Forks";
import { isLive, isOpen } from "./subagentwords";
import { chatName } from "../../kernel/lib/chatName";

export type NodeState = "running" | "waiting" | "parked" | "done" | "failed" | "stopped";

export type WNode = {
  /** The path segment that names it: a task's trace id or a fork's conversation id. */
  id: string;
  kind: "task" | "fork" | "run";
  title: string;
  /** The line under the name. */
  line: string;
  state: NodeState;
  task?: Task;
  fork?: Fork;
  run?: TaskRun;
};

/** A run's own status, as the page words it: an ended run that is neither done nor stopped by the owner is a failure of one kind or another
 *  (`error`, `denied`, `budget_exceeded`, `abandoned`). */
export function stateOf(status: string): NodeState {
  if (isLive(status)) return "running";
  if (isOpen(status)) return "waiting";
  if (status === "ok") return "done";
  return status === "cancelled" ? "stopped" : "failed";
}

const spent = (cost: number) => {
  const text = usd(cost);
  return text.includes(".") && text.endsWith("0") && cost < 1 ? text.slice(0, -1) : text;
};

/** What a task row says under its name: where it stands, how long it took once over, and what it cost. */
export function taskLine(task: Pick<Task, "status" | "started" | "ended" | "cost">): string {
  const state = stateOf(task.status);
  const words = state === "running" ? "Running" : state === "waiting" ? "Waiting for you" : state === "done" ? "Done"
    : state === "stopped" ? "Stopped" : task.status === "budget_exceeded" ? "Stopped at its budget" : "Failed";
  const took = task.started && task.ended && task.ended > task.started ? formatDuration(task.ended - task.started) : null;
  return [words, took, task.cost ? spent(task.cost) : null].filter(Boolean).join(" · ");
}

const forkLine = (fork: Fork) => fork.snippet || "A conversation of its own";

/** A night of a standing task: parked while a card it left still waits (the files say so), else what became of it. */
export function runState(run: TaskRun): NodeState {
  return run.parked.open > 0 ? "parked" : stateOf(run.status);
}

/** The name a night goes by in the Chats pane and at the head of its detail: "Task run: Nightly backup check", as the prototype says it. The Watch
 *  column leaves the prefix off, as the prototype's does: its icon says what it is, and the room is for the name. */
export const runTitle = (run: TaskRun): string => `Task run: ${taskTitle(run.task)}`;

/** What a night says under its name: how many cards it left for the morning while any wait ("1 card parked for morning"), else how it ended and,
 *  when it parked some that were dealt with since, how many. */
export function runLine(run: TaskRun): string {
  const { open, total } = run.parked;
  if (open) return `${MORNING.parkedCount(open)} for morning`;
  const base = taskLine(run);
  return total ? `${base} · ${MORNING.parkedCount(total)}` : base;
}

/** The nodes, forks first and then tasks in the order they started, as the prototype lists a chat's children. */
export function nodesOf(children: Children): WNode[] {
  const forks: WNode[] = children.forks.map((fork) => ({
    id: fork.id, kind: "fork", title: chatName(fork.title), line: forkLine(fork),
    state: fork.live === "paused" ? "waiting" : fork.live ? "running" : "done", fork,
  }));
  const tasks: WNode[] = children.tasks.map((task) => ({
    id: task.trace_id, kind: "task", title: task.title || "a background task", line: taskLine(task), state: stateOf(task.status), task,
  }));
  const runs: WNode[] = children.task_runs.map((run) => ({
    // The night's own day leads its line: a task that runs every night is the same name five times, and the day is what tells them apart.
    id: run.trace_id, kind: "run", title: taskTitle(run.task), line: `${clockOrDate(run.started)} · ${runLine(run)}`, state: runState(run), run,
  }));
  return [...forks, ...tasks, ...runs];
}

/** The node the page opens on: the one asked for, else the first that is going, else the first. */
export function chosen(nodes: WNode[], asked: string | undefined): WNode | undefined {
  return nodes.find((n) => n.id === asked) ?? nodes.find((n) => n.state === "running") ?? nodes[0];
}

export type LogLine = { key: string; at: number | null; text: string; verdict: string; live?: boolean; stop?: boolean; wait?: boolean };

/** The first line of a prompt or an answer, as one short sentence of plain words (`plainText`): a log row draws no Markdown, so its marks
 *  (`**`, a `[8]`) would read as written. */
const first = (text: string, cap = 100) => {
  const line = plainText(text.split("\n").find((l) => plainText(l)) ?? "");
  return line.length > cap ? `${line.slice(0, cap - 1).trimEnd()}…` : line;
};

/** What a task did, as the page's log: what it was asked, each tool it called with how the sentinel decided it, the page reader's read,
 *  and what it reported; a task still going ends in a live line. `rows` are the trace's own rows, which carry the verdicts. */
export function taskLog(steps: TraceStep[], rows: TraceRow[], node: SubagentNode | null, running: boolean): LogLine[] {
  const verdictOf = new Map(rows.map((r) => [r.step.seq, r] as const));
  const out: LogLine[] = [];
  for (const step of steps) {
    if (step.kind === "prompt") {
      const scope = node?.scope;
      out.push({ key: `s${step.seq}`, at: step.ts, text: `Asked: ${first(step.text)}`,
                 verdict: scope ? `narrowed to ${scope.name}` : "the chat's grants" });
    } else if (step.kind === "tool_call") {
      const row = verdictOf.get(step.seq);
      out.push({ key: `s${step.seq}`, at: step.ts, text: [step.tool || "a tool", step.input_summary].filter(Boolean).join(" · "),
                 verdict: row?.verdict ?? OUTCOMES[step.outcome].verdict, stop: row?.stop === true,
                 wait: row?.needs === true && row.stop !== true });
    } else if (step.kind === "model_call" && step.purpose === "reader") {
      out.push({ key: `s${step.seq}`, at: step.ts, text: `page reader · ${step.model || "a model"}${step.local ? " · local" : ""}`,
                 verdict: `capped answer, ${step.tokens_out} tokens` });
    } else if (step.kind === "answer" && step.text) {
      out.push({ key: `s${step.seq}`, at: step.ts, text: `Reported: ${first(step.text, 90)}`, verdict: step.status === "ok" ? "done" : step.status.replace(/_/g, " "),
                 stop: step.status !== "ok" });
    }
  }
  if (running) out.push({ key: "live", at: null, text: "Working…", verdict: "running", live: true });
  return out;
}

/** The two lines a fork's log has: where it came from, and the last thing it said. */
export function forkLog(fork: Fork, turn: number | null, space: string | null): LogLine[] {
  return [
    { key: "from", at: null, text: turn ? `Forked from turn ${turn}` : "Forked from an answer", verdict: space ? "its own chat, same space" : "its own chat" },
    ...(fork.snippet ? [{ key: "last", at: fork.updated_ms, text: fork.snippet, verdict: fork.live ? "working" : "last said" }] : []),
  ];
}

/** `HH:MM` for a line that has a time, a dash for one that does not. */
export const stamp = (at: number | null): string => (at ? clock24(at) : "");
