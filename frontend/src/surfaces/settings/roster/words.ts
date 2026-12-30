/* The agents roster's small vocabulary: no JSX, so both pages and the tests share it. */
import { cost } from "../../../kernel/lib/format";
import type { IconName } from "../../../kernel/ui/Icon";
import type { MarkState } from "../../../kernel/ui/Mark";
import type { Principal, AnalystControls, AnalystRead, AnalystRun, Finding, Tier } from "./types";

/** A door's glyph per principal, as the page maps them; an unknown name keeps a neutral one. */
const ICON_OF: Record<string, IconName> = {
  session: "chat", curator: "memory", scheduler: "clock", critic: "scale", sentinel: "approvals",
};
export const iconOf = (name: string): IconName => ICON_OF[name] ?? "users";

const COUNT_WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight",
                     "Nine", "Ten", "Eleven", "Twelve"];

/** "Seven agents work for you." — the count is the response's, spelled out while it is small. */
export function headline(count: number): string {
  return `${COUNT_WORDS[count] ?? count} agent${count === 1 ? " works" : "s work"} for you.`;
}

/** What each agent may touch, in the words the prototype uses: `ro` and `rw` are said out, and a value the server could not source stays a dash. */
export const reachWords = (value: string | null): string | null =>
  value === null ? null : value.replace(/\bro\b/g, "read only").replace(/\brw\b/g, "read and write");

/** The network an agent reaches: none is "None". */
export const networkWords = (value: string | null): string | null =>
  value === null ? null : value === "none" ? "None" : value.charAt(0).toUpperCase() + value.slice(1);

/** The model an agent thinks with: the sentinel and the scheduler are code, and say they are not one. */
export const modelWords = (p: Pick<Principal, "thinks" | "lane">): string | null =>
  !p.thinks ? "Not a model" : !p.lane ? null : /\s/.test(p.lane) ? p.lane.charAt(0).toUpperCase() + p.lane.slice(1) : p.lane;

export type { MarkState };

/** A principal's mark and the words beside it. Held is the screen's overlay on the session:
 *  the held count comes from the runs read, not from the roster. */
export function stateOf(p: Principal, held: number | null): [MarkState, string] {
  const session = p.name === "session";
  if (session && (held ?? 0) > 0) return ["waiting", "waiting on your card"];
  if (p.state === "working") return ["thinking", session ? "in a turn" : "on duty"];
  return ["idle", session ? "idle" : "between runs"];
}

/** Clock time for today, day and time for any other day. */
export function stamp(ms: number | null | undefined): string {
  if (!ms) return "—";
  const at = new Date(ms);
  const time = at.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
  return at.toDateString() === new Date().toDateString() ? time
    : `${at.toLocaleDateString(undefined, { month: "short", day: "numeric" })} ${time}`;
}

export function lastRunText(p: Principal): string {
  const run = p.last_run;
  if (!run) return "—";
  if (p.kind === "reviewer" && run.what) return `${stamp(run.ts)} · ${run.status} on ${run.what}`;
  return [stamp(run.ts), run.what, run.status].filter(Boolean).join(" · ");
}

/** Spend as the page words it, by the server's price state (`core/cost/pricestate.py`): "local" only when its calls stayed on this machine, "not priced" when
 *  they left for an endpoint declared free of charge, and a dash for a day it called nothing. Never read off a zero: a declared-free endpoint costs 0 too. */
export function costText(p: Principal): string {
  if (p.cost_today === null) return "—";
  return cost(p.cost_today, p.price_today ?? "priced") ?? "—";
}

/** True when a reach value opens a port: something is named and it is not "none". */
export const reachLit = (v: string | null): boolean => Boolean(v) && v !== "none";

/* The analyst's small vocabulary: no JSX, so the panel, the list and the tests share it. */

/** The Findings split, in the order the card words it: each tier's rule findings, then the model's own. */
const SPLIT: readonly [Tier | "model_only", string][] =
  [["critical", "critical"], ["warning", "warning"], ["note", "note"], ["model_only", "model-only"]];

/** The glyph a finding wears: the model's own a spark, a rule's warning or critical a triangle. */
export const tierIcon = (f: Finding): IconName =>
  f.source === "B" ? "spark" : f.tier === "critical" || f.tier === "warning" ? "alert" : "info";

/** The badge's words and its title: Phase A's findings are a fixed rule's, Phase B's are the model's. The words are the owner's; the phase is for the title. */
export const sourceWords = (f: Finding): [string, string] => f.source === "A"
  ? ["by a rule", "Found by a fixed rule, with no model involved (Phase A)"]
  : ["by the model", "Found by the analyst's model, reading digests of the logs (Phase B)"];

/** What an evidence id names, singular and plural: the rows the analyst read (`core/jobs/analyst.py` spells each id `<what>:<where>`). */
const ROWS: Record<string, [string, string]> = {
  decisions: ["decision", "decisions"], vault: ["vault access", "vault accesses"], job_runs: ["task run", "task runs"], approvals: ["approval", "approvals"],
  memory_writes: ["memory write", "memory writes"], events: ["log entry", "log entries"], schedule: ["scheduled task", "scheduled tasks"], svc: ["service", "services"],
};

/** "2 decisions on Jan 7 · 1 task run": the evidence as a person counts it, not as a log line is addressed. A day is the one the id carries (`decisions:20250107:90`),
 *  worded in UTC as the log files are named; a kind this does not know is counted as it is spelled, never hidden. */
export function evidenceWords(ids: string[], shown = 3): string {
  const groups = new Map<string, number>();
  for (const id of ids) {
    const [kind = "", where = ""] = id.split(":");
    const day = kind === "decisions" && /^\d{8}$/.test(where) ? where : "";
    groups.set(`${kind}|${day}`, (groups.get(`${kind}|${day}`) ?? 0) + 1);
  }
  const lines = [...groups].map(([key, n]) => {
    const [kind = "", day = ""] = key.split("|");
    const [one, many] = ROWS[kind] ?? [`${kind} row`, `${kind} rows`];
    const on = day ? ` on ${new Date(Date.UTC(+day.slice(0, 4), +day.slice(4, 6) - 1, +day.slice(6, 8))).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" })}` : "";
    return `${n} ${n === 1 ? one : many}${on}`;
  });
  return lines.length > shown ? `${lines.slice(0, shown).join(" · ")} · +${lines.length - shown} more` : lines.join(" · ");
}

/** A span as the page words it (`lasting`): "0 s", "4 min 12 s", then "1 h 30 min", "2 d 3 h". */
export const lasting = (ms: number): string => {
  const s = Math.max(0, Math.round(ms / 1000)), m = Math.floor(s / 60), h = Math.floor(m / 60);
  return s < 60 ? `${s} s` : m < 60 ? `${m} min ${s % 60} s` : h < 48 ? `${h} h ${m % 60} min`
    : `${Math.floor(h / 24)} d ${h % 24} h`;
};

/** How long a run took, or a dash while it has not finished. */
export const lasted = (run: AnalystRun | null): string =>
  run && run.finished_ms ? lasting(run.finished_ms - run.started_ms) : "—";

/** Rows read across every log, or null when there is no finished run to count. */
export const rowsTotal = (run: AnalystRun | null): number | null =>
  run ? Object.values(run.rows_read).reduce((a, b) => a + b, 0) : null;

/** "1 critical · 2 warning · 5 note · 1 model-only": only the parts that have a finding. */
export const tierCounts = (read: AnalystRead): string =>
  SPLIT.filter(([k]) => read.counts[k]).map(([k, word]) => `${read.counts[k]} ${word}`).join(" · ");

/** What the run asked: the model (and the box it was asked from, on a run that used one) when Phase B ran,
 *  else the rules alone. */
export const askedWords = (run: AnalystRun): string =>
  run.phase_b !== "ok" ? "rules, no model" : run.box_kind ? `${run.model} in a ${run.box_kind} box` : String(run.model);

/** Why only Phase A ran, or null when the model was asked (or the run predates Phase B). */
export const phaseAOnly = (run: AnalystRun | null): string | null =>
  run?.phase_b?.startsWith("unavailable: ") ? run.phase_b.slice("unavailable: ".length) : null;

/** A log's key as the page words it: `job_runs` is "job runs". */
export const logName = (key: string): string => key.replace(/_/g, " ");

/** The three stages of the design record; the first is the one built. */
export const STAGES = [
  "flags (now)",
  "proposes: a card you tap (pause a run, revoke a grant, disconnect an account)",
  "acts on reversible steps only where A and B agree",
] as const;

/** What the weekly check plants, each under the rule that must catch it (`SEEDS` in `core/jobs/analyst_controls.py`). */
export const SEEDED = [["chain-break", "a chain break"], ["unknown-principal", "an unknown principal"]] as const;

/** The weekly check's figure: "2 of 2" once it has run, a dash before it (or while its read has not arrived). */
export const controlsValue = (c: AnalystControls | null): string => c && c.state !== "none" ? `${c.caught} of ${c.of}` : "—";

/** The line under that figure: what the newest check found, and when. */
export const controlsNote = (c: AnalystControls | null): string =>
  !c ? "—"
    : c.state === "none" ? "weekly check, not run yet"
      : c.state === "passing" ? `every planted fault caught · ${stamp(c.when)}`
        : `missed ${c.missed.map(logName).join(", ")} · ${stamp(c.when)}`;

/** One planted fault's word in the controls list: nothing before a check has run, else whether the rules caught it. */
export const seededWord = (c: AnalystControls | null, rule: string): string =>
  !c ? "—" : c.state === "none" ? "not run yet" : c.missed.includes(rule) ? "missed" : "caught";
