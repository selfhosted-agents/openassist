/* The working tray's rows, from the three reads that already exist, and the one place the
 * pill's counts and the panel's counts come from: both call `tallies` on the same rows, so
 * they cannot disagree.
 *
 * WHERE EACH ROW COMES FROM, and nothing here is invented:
 *   turn   a run a conversation started (`GET /runs?state=waiting|running`), grouped by the read
 *          it came from, so the server's word for "waiting" is the only one used — except a
 *          held turn also needs a pending approval (`GET /approvals`, the approvals page's
 *          own source): a park with no card left is closed, not held;
 *   child  a background task a turn started (`GET /runs/{id}/subagents`), or a run that is
 *          one (its tree's root has a parent);
 *   job    a scheduled occurrence still going (`GET /schedule`, its `history`).
 * A field a read does not carry is absent on the row: no box, no step verb.
 *
 * The local types are the same fields `Activity.tsx` and `Tasks.tsx` read, not the wire
 * contract's, so this file moves with what it reads and nothing else.
 */

export type RunRow = {
  trace_id: string; raw_prompt?: string | null; task?: string | null; job?: string | null;
  started_ts?: number | null; conversation_id?: string | null;
  /** The raw run status the read serves (`needs_approval`/`needs_spec` on the waiting
   *  read): whether a parked turn still has a card to tap is decided from it. */
  status?: string | null;
};
export type Node = {
  trace_id: string; parent_trace_id: string | null; title: string | null; status: string;
  started: number | null; pending_card: unknown;
  /** The task's own calls took in outside text. */
  outside?: boolean;
};
export type Tree = { root: Node; subagents: Node[] };
export type Occurrence = {
  id: number; job: string; started_ts?: number | null; status?: string; trace_id?: string | null;
  /** One of the product's own upkeep jobs (`GET /schedule`): it keeps its row, and the mark leaves it alone. */
  builtin?: boolean;
};

export type Kind = "turn" | "child" | "job";
export type Group = "needs" | "working" | "done";
export type Row = {
  id: string; kind: Kind; group: Group; title: string;
  /** The run `POST /runs/{trace}/cancel` stops; absent where the read named none. */
  trace?: string;
  /** The conversation a turn belongs to, or the one a child's turn did. */
  session?: string;
  started?: number | null;
  /** A child that read outside text: its row says so. */
  outside?: boolean;
  /** A job that is the product's own upkeep: it is listed, and the mark does not show it. */
  builtin?: boolean;
};

const PAUSED = ["needs_approval", "needs_spec"];

/** A waiting turn still has something to tap: a held plan's card is the plan in the chat,
 *  a held tool call's is its pending approval — the same list the approvals page reads,
 *  so the pill and the queue cannot disagree. A park with no card left (the approval
 *  expired, was withdrawn, or was decided without resuming the run) is closed here; its
 *  card sits in Activity's approvals history. A row that carries no status keeps the
 *  old answer — the server always sends one, only fixtures omit it. */
function stillHeld(run: RunRow, held: ReadonlySet<string> | undefined): boolean {
  if (run.status == null || run.status === "needs_spec" || held === undefined) return true;
  return held.has(run.trace_id);
}

/** The first line of what was asked: the row's title; the panel truncates it with CSS. */
const firstLine = (text: string | null | undefined) =>
  String(text || "").split("\n").find((l) => l.trim())?.trim() ?? "";

function childGroup(node: Node): Group | null {
  if (node.pending_card || PAUSED.includes(node.status)) return "needs";
  if (node.status === "running" || node.status === "queued") return "working";
  return node.status.startsWith("ok") ? "done" : null;
}

/** Everything open right now. `trees` is keyed by the run each was read for; a missing one
 *  (its read failed) leaves that run as a plain turn. */
export function openRows(
  waiting: RunRow[], running: RunRow[], trees: Map<string, Tree>, occurrences: Occurrence[],
  /** The trace ids with a pending approval (`GET /approvals`, the same source the
   *  approvals page reads): a parked turn with no card left is closed, not held. */
  held?: ReadonlySet<string>,
): Row[] {
  const rows = new Map<string, Row>();
  const jobTraces = new Set(occurrences.map((o) => o.trace_id).filter(Boolean));
  for (const [group, runs] of [["needs", waiting], ["working", running]] as const) {
    for (const run of runs) {
      if (run.job || jobTraces.has(run.trace_id)) continue;
      if (group === "needs" && !stillHeld(run, held)) continue;
      const tree = trees.get(run.trace_id);
      const session = run.conversation_id || undefined;
      if (tree?.root.parent_trace_id) {
        rows.set(`child:${run.trace_id}`, {
          id: `child:${run.trace_id}`, kind: "child", group, trace: run.trace_id,
          title: tree.root.title || firstLine(run.raw_prompt || run.task), started: run.started_ts,
          outside: tree.root.outside,
        });
        continue;
      }
      rows.set(`turn:${run.trace_id}`, {
        id: `turn:${run.trace_id}`, kind: "turn", group, trace: run.trace_id, session,
        title: firstLine(run.raw_prompt || run.task), started: run.started_ts,
      });
      for (const node of tree?.subagents ?? []) {
        const at = childGroup(node);
        if (!at || rows.has(`child:${node.trace_id}`)) continue;
        rows.set(`child:${node.trace_id}`, {
          id: `child:${node.trace_id}`, kind: "child", group: at, trace: node.trace_id,
          session, title: node.title || "", started: node.started, outside: node.outside,
        });
      }
    }
  }
  for (const o of occurrences) {
    /* `queued` is a run the owner just started and the clock has not claimed yet: it is work
       the tray owes a row, or a press on Run now would show nothing for a tick. */
    const group = o.status === "running" || o.status === "queued" ? "working"
      : o.status === "needs_approval" ? "needs" : null;
    if (!group) continue;
    rows.set(`job:${o.id}`, {
      id: `job:${o.id}`, kind: "job", group, title: o.job, started: o.started_ts,
      trace: o.trace_id || undefined, builtin: o.builtin,
    });
  }
  return [...rows.values()].filter((row) => row.group !== "done");
}

/** The rows that were open and have since finished well: the ones the stream reported done
 *  since the page loaded. A run is done when the runs read lists it `ok`, a job when its
 *  occurrence reads `ok` in the schedule's history. */
export function doneRows(gone: Row[], okRuns: ReadonlySet<string>, history: Occurrence[]): Row[] {
  const okJobs = new Set(history.filter((o) => o.status?.startsWith("ok")).map((o) => `job:${o.id}`));
  return gone
    .filter((row) => (row.kind === "job" ? okJobs.has(row.id) : okRuns.has(row.trace ?? "")))
    .map((row) => ({ ...row, group: "done" }));
}

/** Rows in the order the panel draws them: Needs you, Working, Done. */
export const GROUPS: { group: Group; label: string }[] = [
  { group: "needs", label: "Needs you" }, { group: "working", label: "Working" },
  { group: "done", label: "Done" },
];

export type Tally = { running: number; held: number; items: number };

/** The counts the pill and the panel both read. */
export function tallies(rows: Row[]): Tally {
  const held = rows.filter((r) => r.group === "needs").length;
  return { running: rows.filter((r) => r.group === "working").length, held, items: rows.length };
}
